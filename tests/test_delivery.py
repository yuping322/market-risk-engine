"""Receipt, timing, recovery and delivery checks without real credentials."""

from datetime import datetime, timedelta
import json
from pathlib import Path

import pandas as pd
import pytest

from market_risk_client import Store, timestamp
from tools import brief, delivery, fulla, cloud

NOW = timestamp("2027-01-04T08:37:00+08:00")
DAY = "2026-12-31"


@pytest.fixture
def lake(tmp_path):
    lake = fulla.Lake.__new__(fulla.Lake)
    lake.store = Store(tmp_path / "source")
    lake.id = "snap_20261231120000_123456789a"
    lake.created = timestamp(DAY + "T20:00:00+08:00")
    lake.calendar = lambda now: ([DAY], "2027-01-04")
    lake.last_session = "2027-12-31"
    coverage = {
        k: dict(latest=DAY, rows=5000, state="checked")
        for k in ("stock_daily", "index_daily", "stock_valuation")
    }
    receipt = dict(snapshot=lake.id, through=DAY, coverage=coverage)
    brief.save(
        lake.store.path("manifest.json"),
        dict(
            v2_snapshot_id=lake.id,
            routine=receipt,
            updated_at_utc=(lake.created + timedelta(minutes=1)).isoformat(),
        ),
    )
    brief.save(lake.store.path("snapshots/CURRENT"), lake.id)
    return lake


@pytest.mark.parametrize(
    "problem",
    [
        "current",
        "through",
        "dry_run",
        "skipped",
        "snapshot",
        "future",
        "early",
        "stock_daily",
        "index_daily",
        "stock_valuation",
    ],
)
def test_published_receipt(lake, problem):
    lake.confirm(DAY, NOW)
    path = lake.store.path("manifest.json")
    doc = json.loads(path.read_bytes())
    if problem == "current":
        brief.save(lake.store.path("snapshots/CURRENT"), "other")
    elif problem == "future":
        doc["updated_at_utc"] = (NOW + timedelta(seconds=1)).isoformat()
    elif problem == "early":
        lake.created = timestamp(DAY + "T14:59:00+08:00")
    elif problem in ("dry_run", "skipped"):
        doc["routine"][problem] = True
    elif problem in ("snapshot", "through"):
        doc["routine"][problem] = "2026-12-30"
    else:
        doc["routine"]["coverage"][problem]["latest"] = "2026-12-30"
    brief.save(path, doc)
    with pytest.raises(ValueError) as error:
        lake.confirm(DAY, NOW)
    assert not isinstance(error.value, fulla.PendingSource)


def test_only_preflight_can_wait(lake, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path("config").touch()
    for name, value in dict(
        MODE="daily", LAKE="input", OUTPUT="out", RCLONE_CONFIG="config", EARLY="true", PREVIEW="false"
    ).items():
        monkeypatch.setenv(name, value)
    lake.calendar = lambda now: (["2027-01-04"], "2027-01-05")
    monkeypatch.setattr(fulla, "Lake", lambda *args: lake)
    monkeypatch.setattr(cloud, "datetime", type("Clock", (), {"now": lambda tz: NOW + timedelta(days=1)}))
    info = delivery.inspect(lake, Store("out"), tmp_path, NOW + timedelta(days=1))
    assert "upstream_pending" in info["errors"] and "upstream" not in info["errors"]
    assert cloud.main() == "waiting_upstream"
    monkeypatch.setenv("EARLY", "false")
    with pytest.raises(fulla.PendingSource):
        cloud.main()
    monkeypatch.setenv("EARLY", "true")
    path = lake.store.path("manifest.json")
    doc = json.loads(path.read_text())
    doc["routine"]["coverage"]["stock_daily"]["rows"] = 0
    brief.save(path, doc)
    with pytest.raises(ValueError, match="missing closing data"):
        cloud.main()
    info = delivery.inspect(lake, Store("out"), tmp_path, NOW + timedelta(days=1))
    assert "upstream" in info["errors"] and "upstream_pending" not in info["errors"]
    assert not Path("out").exists()


def test_new_year_holiday_and_stale_bulletin(tmp_path):
    close = datetime.fromisoformat(DAY).date()
    daily = {close - timedelta(days=i): 100 + i for i in range(80)}
    prices = {k: daily for k in brief.CODES}
    day, indices = brief.calculate(prices, NOW, DAY)
    assert day == DAY
    with pytest.raises(ValueError):
        brief.calculate(prices, NOW + timedelta(hours=12), "2027-01-04")
    with pytest.raises(ValueError):
        brief.calculate(prices, NOW + timedelta(hours=12))
    brief.post(
        tmp_path,
        brief.render(day, indices, NOW, "daily"),
        dict(
            day=day,
            format_version=3,
            indices=indices,
            status="index_only",
            research_only=True,
            checked_at=NOW.isoformat(),
            source="Tencent",
            schema="index-brief/1",
        ),
    )
    assert delivery.public_check(tmp_path, day, NOW) == NOW.isoformat()
    with pytest.raises(ValueError):
        delivery.public_check(tmp_path, "2027-01-04", NOW)
    brief.save(tmp_path / "latest/status.json", dict(status="failed"))
    with pytest.raises(ValueError):
        delivery.public_check(tmp_path, day, NOW)


def test_missing_run_expiry_and_private_record(tmp_path, lake, monkeypatch):
    store = Store(tmp_path / "risk")
    lake.last_session = "2027-01-29"
    lake.read = lambda *args: pd.DataFrame(
        dict(index_code=["000852.SH", "000300.SH"], date=pd.to_datetime(["2026-11-30", DAY]))
    )
    monkeypatch.setattr(
        delivery,
        "pin",
        lambda store: dict(
            id="old", metadata=dict(through="2026-11-05", observed_at="2026-11-06T11:00:00+08:00")
        ),
    )
    info = delivery.inspect(lake, store, tmp_path, NOW)
    assert info["errors"] == ["public", "joint"]
    assert info["warnings"] == ["calendar_due", "weights_due", "history_due"]
    assert info["weights"]["valid_through"] == "2027-01-14"
    delivery.archive(store, info, "101-1")
    folder = store.path("health/daily/2027/01/04/101-1")
    assert json.loads((folder / "health.json").read_bytes()) == info
    assert DAY in (folder / "health.md").read_text() and not store.path("CURRENT.json").exists()
    lake.calendar = lambda now: (["2027-01-15"], "2027-01-18")
    assert "weights_expired" in delivery.inspect(lake, store, tmp_path, NOW + timedelta(days=12))["errors"]


def test_preview_does_not_publish_or_leak(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for k, v in dict(
        OUTPUT="private-output",
        LAKE="missing-private-source",
        GITHUB_OUTPUT="result",
        GITHUB_SHA="revision",
        PREVIEW="true",
        SESSION_ONLY="false",
    ).items():
        monkeypatch.setenv(k, v)
    delivery.main()
    assert Path("result").read_text() == "status=failed\nchecks=source\n"
    assert not Path("private-output").exists()


def test_automated_delivery_and_rejection_of_manual(tmp_path):
    from test_service_review import make_store
    from market_risk_client import sha

    make_store(tmp_path, count=1)
    store = Store(tmp_path)
    pointer = store.path("CURRENT.json")
    index = json.loads(pointer.read_bytes())
    item = index["releases"][0]
    path = store.path(item["path"])
    meta = json.loads(path.read_bytes())
    day = item["day"]
    until = "2024-03-19T15:00:00+08:00"
    for key in meta["files"]:
        file = store.path(key)
        doc = json.loads(file.read_bytes())
        brief.save(file, dict(doc, valid_until=until))
        meta["files"][key] = sha(file)
    meta["valid_until"] = until
    for quality in meta["quality"].values():
        quality["valuation_gaps"] = []
    folder = "reports/daily/" + day.replace("-", "/") + "/" + item["id"] + "/"
    for suffix, data in (
        ("market.md", "# 市场研究　" + day),
        ("studio.html", "<html>overview</html>"),
        ("broad.html", "<html>broad</html>"),
        ("csi1000.html", "<html>csi1000</html>"),
        ("broad.pdf", "%PDF-1.4\n%%EOF"),
        (
            "market.json",
            dict(
                day=day,
                status="verified",
                research_only=True,
                id=item["id"],
                source=item["source"],
                mode="daily",
                universes={"broad": {}, "csi1000": {}},
            ),
        ),
    ):
        file = store.path(folder + suffix)
        brief.save(file, data)
        meta["files"][folder + suffix] = sha(file)

    def check():
        brief.save(path, meta)
        item["sha256"] = sha(path)
        brief.save(pointer, index)
        return delivery.joint_check(
            store, day, item["source"], "2024-03-19", timestamp("2024-03-19T08:50:00+08:00")
        )

    assert check()["before_open"]
    with pytest.raises(delivery.SourceChanged):
        delivery.joint_check(
            store, day, "new-backfill", "2024-03-19", timestamp("2024-03-19T08:50:00+08:00")
        )
    pdf = store.path(folder + "broad.pdf")
    content = pdf.read_bytes()
    pdf.write_text("damaged")
    with pytest.raises(ValueError, match="digest"):
        check()
    pdf.write_bytes(content)
    meta["event"] = "workflow_dispatch"
    with pytest.raises(ValueError, match="automated"):
        check()
    meta["event"] = "schedule"
    store.path(folder + "market.md").write_text("broken")
    with pytest.raises(ValueError, match="digest"):
        check()


@pytest.mark.parametrize("hour,minute", [(15, 0), (15, 53), (16, 7)])
def test_delayed_morning_verifies_prior_delivery_without_reviving_expired_release(
    lake, monkeypatch, tmp_path, hour, minute
):
    now = NOW.replace(hour=hour, minute=minute)
    close = NOW.replace(hour=15, minute=0)
    last_valid = close - timedelta(microseconds=1)

    def calendar(at):
        if at.hour >= 16:
            return [DAY, "2027-01-04"], "2027-01-05"
        return [DAY], "2027-01-04"

    def joint(store, day, source, next_day, as_of):
        if as_of >= close:
            raise ValueError("stale release")
        assert day == DAY and source == lake.id and as_of == last_valid
        return dict(before_open=True, valid_until=close.isoformat())

    lake.calendar = calendar
    monkeypatch.setattr(delivery, "joint_check", joint)
    monkeypatch.setattr(delivery, "public_check", lambda root, day, at: at.isoformat())
    monkeypatch.setattr(delivery, "weight_day", lambda source, day: datetime.fromisoformat(DAY).date())
    monkeypatch.setattr(
        delivery,
        "pin",
        lambda store: dict(id="history", metadata=dict(through=DAY, observed_at=lake.created.isoformat())),
    )
    info = delivery.inspect(lake, Store(tmp_path), tmp_path, now, morning=True)
    assert delivery.delivery_status(info, now) == "retrospective"
    assert info["public"] == info["retrospective_as_of"] == last_valid.isoformat()
    assert info["checked_at"] == now.isoformat()
    assert info["day"] == DAY
    manual = delivery.inspect(lake, Store(tmp_path), tmp_path, now)
    assert "joint" in manual["errors"] and delivery.delivery_status(manual, now) == "failed"
    # Do not mask a broken receipt, even in a historical inspection.
    brief.save(lake.store.path("snapshots/CURRENT"), "changed")
    broken = delivery.inspect(lake, Store(tmp_path), tmp_path, now, morning=True)
    assert "upstream" in broken["errors"] and delivery.delivery_status(broken, now) == "failed"


def test_check_finishing_at_expiry_cannot_close_an_incident():
    close = NOW.replace(hour=15, minute=0)
    info = dict(
        joint=dict(valid_until=close.isoformat()), checked_at=NOW.isoformat(), errors=[], warnings=[]
    )
    assert delivery.delivery_status(info, NOW) == "verified"
    assert delivery.delivery_status(info, close) == "retrospective"
    assert info["retrospective_as_of"] == NOW.isoformat()


def test_scheduled_daily_cannot_reissue_expired_release(tmp_path, lake, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path("config").touch()
    for name, value in dict(
        MODE="daily",
        LAKE="input",
        OUTPUT="out",
        RCLONE_CONFIG="config",
        GITHUB_EVENT_NAME="schedule",
        PREVIEW="false",
    ).items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(fulla, "Lake", lambda *args: lake)
    monkeypatch.setattr(
        cloud, "datetime", type("Clock", (datetime,), {"now": lambda tz: NOW.replace(hour=15)})
    )
    assert cloud.main() == "waiting_upstream"
    assert not Path("out").exists()
    brief.save(lake.store.path("snapshots/CURRENT"), "changed")
    with pytest.raises(ValueError, match="unconfirmed"):
        cloud.main()


@pytest.mark.parametrize(
    "errors,expected",
    [
        ([], "none"),
        (["upstream_pending", "joint"], "none"),
        (["public", "weights_expired"], "none"),
        (["history", "joint"], "none"),
        (["public"], "reader_only"),
        (["joint"], "daily"),
        (["public", "joint"], "daily"),
    ],
)
def test_preopen_probe_only_repairs_missing_outputs_before_open(errors, expected):
    info = dict(upstream=DAY + "T20:00:00+08:00", errors=errors)
    assert delivery.preopen_retry(info, NOW) == expected
    assert delivery.preopen_retry(info, NOW.replace(hour=9, minute=30)) == "none"
    assert delivery.preopen_retry(dict(info, retrospective_as_of=DAY), NOW) == "none"
    assert delivery.preopen_retry(dict(info, upstream=None), NOW) == "none"


@pytest.mark.parametrize("change", ["none", "source", "release", "backfill"])
def test_live_inspection_checks_both_pointers_at_finish(tmp_path, lake, monkeypatch, change):
    from tools import publish

    store = Store(tmp_path / "risk")
    monkeypatch.setattr(delivery, "public_check", lambda *args: NOW.isoformat())
    monkeypatch.setattr(delivery, "weight_day", lambda *args: datetime.fromisoformat(DAY).date())
    monkeypatch.setattr(
        delivery,
        "pin",
        lambda _: dict(id="history", metadata=dict(through=DAY, observed_at=lake.created.isoformat())),
    )

    def joint(*args):
        if change == "backfill":
            raise delivery.SourceChanged("private-marker")
        if change == "source":
            brief.save(lake.store.path("snapshots/CURRENT"), "updated")
        return dict(
            id="first",
            published_at=NOW.isoformat(),
            before_open=True,
            same_day=False,
            valid_until=NOW.replace(hour=15).isoformat(),
        )

    monkeypatch.setattr(delivery, "joint_check", joint)
    monkeypatch.setattr(
        publish, "current", lambda _: (None, {"current": "second" if change == "release" else "first"})
    )
    info = delivery.inspect(lake, store, tmp_path, NOW)
    if change == "none":
        assert delivery.delivery_status(info, NOW) == "verified"
        return
    reason = "release_changed" if change == "release" else "source_changed"
    assert info["errors"] == ["joint"] and "joint" not in info and info["joint_reason"] == reason
    assert delivery.delivery_status(info, NOW) == "failed"
    assert delivery.preopen_retry(info, NOW) == "daily"
    delivery.archive(store, info, "12-1")
    report = store.path("health/daily/2027/01/04/12-1/health.md").read_text()
    assert delivery.JOINT_NOTES[reason] in report and "private-marker" not in report


@pytest.mark.parametrize(
    "exc,reason",
    [
        (ValueError("stale release"), "expired"),
        (ValueError("wrong joint session"), "session"),
        (FileNotFoundError("private-path"), "missing"),
        (delivery.CorruptObject("private-hash"), "damaged"),
        (KeyError("private-field"), "invalid"),
        (RuntimeError("private-error"), "invalid"),
    ],
)
def test_only_fixed_joint_reasons_leave_runner(exc, reason):
    assert delivery.joint_reason(exc) == reason
    assert "private" not in delivery.JOINT_NOTES[reason]
