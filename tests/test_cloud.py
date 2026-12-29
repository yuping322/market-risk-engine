from datetime import date, datetime, timedelta, timezone
import json
import shutil
import pytest
from examples.generate import fixture
from market_risk.release import run
from market_risk_client import Store, open_client, safe
from tools.brief import calculate
from tools.cloud import targets
from tools.publish import advance, bundle, current, publish, repair


@pytest.fixture(scope="module")
def shared(tmp_path_factory):
    root = tmp_path_factory.mktemp("cloud")
    frame = fixture()
    frame.to_parquet(root / "panel.parquet")
    manifest = run(root / "panel.parquet", root / "run", str(frame.date.max().date()), 130, shared=True)
    assert manifest["status"] == "ok"
    assert not (root / "run" / "portfolio_diagnostics.json").exists()
    return root / "run"


def packaged(tmp_path, shared, mode="daily"):
    now = datetime.now(timezone.utc)
    stage = tmp_path / "stage"
    store = Store(tmp_path / "drive")
    item, md, data = bundle(
        {"broad": shared, "csi1000": shared},
        stage,
        mode,
        "fixture",
        now,
        now + timedelta(hours=6),
        "test-1",
        "abc",
    )
    assert "TEST001" not in md + json.dumps(data)
    assert "portfolio" not in str(list(stage.rglob("*.json")))
    return stage, store, item


def test_publish_and_clients(tmp_path, shared):
    stage, store, item = packaged(tmp_path, shared)
    cutoff = datetime.now(timezone.utc).isoformat()
    publish(store, stage, item, *current(store))
    with pytest.raises(LookupError):
        open_client(store.root, as_of=cutoff)
    c = open_client(store.root, release_id="test-1")
    day = c.market.latest()["as_of"][:10]
    assert len(c.market.history(day, day)) == 1
    assert c.styles.latest()
    assert c.research.latest()["schema_version"] == "research_diagnostics/1.0"
    assert len(c.industries.latest()) == 4
    r = open_client(store.root, universe="csi1000").risk.latest()
    assert r["extensions"]["research_only"] and r["schema_version"] == "risk_model/2.0"
    from market_risk.watch import watch

    checks = watch(store.root, day, tmp_path / "local.db")
    assert checks["status"] == "ok"
    assert checks["checks"]["broad"]["axis"] == checks["checks"]["csi1000"]["axis"]
    assert len(c.research.latest()["walk_forward"]) > 0
    assert (shared / "board_audit.csv").exists()
    repair(store, c.record, tmp_path / "github")
    assert (tmp_path / "github/latest/market.md").exists()
    store.path(item["path"]).write_text("{}")
    with pytest.raises(ValueError, match="digest"):
        c.risk.latest()


def test_no_advance_on_error(tmp_path, shared, monkeypatch):
    stage, store, item = packaged(tmp_path, shared)

    def fail(*args):
        raise IOError("upload interrupted")

    monkeypatch.setattr("tools.publish.transfer", fail)
    with pytest.raises(IOError):
        publish(store, stage, item, *current(store))
    assert current(store)[0] is None
    (stage / "leak.csv").write_text("private")
    with pytest.raises(ValueError, match="extra"):
        publish(store, stage, item, *current(store))
    assert current(store)[0] is None


def test_stale_and_writer_conflict(tmp_path, shared, monkeypatch):
    stage, store, item = packaged(tmp_path, shared)
    raw, index = current(store)
    publish(store, stage, item, raw, index)
    with pytest.raises(ValueError, match="concurrent"):
        advance(store, raw, index, item)
    raw, index = current(store)
    with pytest.raises(ValueError, match="rollback"):
        advance(store, raw, index, {**item, "day": "2000-01-01"})
    c = open_client(store.root)

    class Later(datetime):
        @classmethod
        def now(cls, tz):
            return datetime.now(tz) + timedelta(days=1)

    monkeypatch.setattr("market_risk_client.datetime", Later)
    with pytest.raises(ValueError, match="stale"):
        c.market.latest()


@pytest.mark.parametrize("mode", ["weekly", "monthly", "backfill"])
def test_non_daily_isolated(tmp_path, shared, mode):
    stage, store, item = packaged(tmp_path, shared, mode)
    with pytest.raises(ValueError, match="only daily"):
        publish(store, stage, item, *current(store))
    assert current(store)[0] is None


def test_no_personal_upload(tmp_path, shared):
    with pytest.raises(ValueError, match="private inputs"):
        run("dummy", tmp_path / "run", "2024-06-28", positions="private", shared=True)
    shutil.copytree(shared, tmp_path / "copy")
    path = tmp_path / "copy/manifest.json"
    obj = json.loads(path.read_text())
    obj["shared"] = False
    path.write_text(json.dumps(obj))
    with pytest.raises(ValueError, match="personal"):
        packaged(tmp_path, tmp_path / "copy")


def test_closed_days_and_backfill():
    closed = ["2026-09-30", "2026-10-09", "2026-10-12"]
    assert targets("monthly", closed[:-1], None, None, False) == closed[1:2]
    assert targets("monthly", closed, None, None, False) == []
    assert targets("backfill", closed, *closed[1:], True) == closed[1:]
    with pytest.raises(ValueError):
        targets("backfill", closed, "2026-10-01", closed[-1], True)
    for key in ("../s", "/tmp", "a/../../b", "-foo", "a//c"):
        with pytest.raises(ValueError):
            safe(key)


def test_no_intraday_or_stale_data():
    now = datetime(2026, 1, 28, 11)
    dates = {now.date() - timedelta(days=i): 100 + i for i in range(90)}
    prices = {x: dates for x in ("sh000300", "sh000852", "sh000905")}
    day, _ = calculate(prices, now)
    assert date.fromisoformat(day) == now.date() - timedelta(days=1)
    with pytest.raises(ValueError):
        calculate(prices, now + timedelta(days=50))


def test_consumer_views(tmp_path, shared):
    from market_risk_client.consumers import VIEWS, research_view

    stage, store, item = packaged(tmp_path, shared)
    publish(store, stage, item, *current(store))
    c = open_client(store.root)
    for name, wanted in VIEWS.items():
        view = research_view(c, name)
        assert view["research_only"] and tuple(view["data"]) == wanted
        assert view["release_id"] == c.record["id"]


def test_committed_calendar_and_tamper(tmp_path):
    from tools.fulla import Lake
    from market_risk_client import sha
    import pandas as pd

    data = tmp_path / "data.parquet"
    pd.DataFrame(
        {"date": ["2026-09-30", "2026-10-01", "2026-10-09"], "is_trading_day": [True, False, True]}
    ).to_parquet(data, index=False)
    digest = sha(data)
    vid = "v_" + digest[:24]
    key = "canonical/dataset=trading_calendar/partition=all/version=" + vid
    folder = tmp_path / key
    folder.mkdir(parents=True)
    data.rename(folder / data.name)
    part = {"dataset": "trading_calendar", "partition_value": "all", "path": key, "version_id": vid}
    (folder / "provenance.json").write_text(json.dumps({**part, "checksum": digest}))
    (folder / "_COMMITTED").write_text(digest)
    sid = "snap_20260930150000_0123456789"
    snapshot = tmp_path / "snapshots"
    snapshot.mkdir()
    (snapshot / "CURRENT").write_text(sid)
    (snapshot / (sid + ".json")).write_text(
        json.dumps(
            {
                "status": "COMMITTED",
                "snapshot_id": sid,
                "created_at": "2026-09-30T15:00:00+08:00",
                "partitions": [part],
            }
        )
    )
    lake = Lake(tmp_path, tmp_path / "cache")
    (snapshot / "CURRENT").write_text("../other")
    assert lake.calendar(datetime.fromisoformat("2026-10-09T07:17:00+08:00")) == (
        ["2026-09-30"],
        "2026-10-09",
    )
    with pytest.raises(ValueError):
        Lake(tmp_path, tmp_path / "cache")
    (folder / "_COMMITTED").write_text("corrupt")
    with pytest.raises(ValueError, match="inconsistent"):
        lake.read("trading_calendar")


def test_partial_observations_are_not_risk(shared):
    from tools.coverage import limited

    md, data = limited(
        {"broad": (shared.parent / "panel.parquet", "")},
        "fixture",
        datetime.now(timezone.utc),
        "2024-06-28",
    )
    assert data["status"] == "partial" and "CURRENT" in md
    assert len(data["universes"]["broad"]["spreads"]) == 9
    assert "risk_model" not in data


def test_no_report_downgrade(tmp_path):
    from tools.brief import post

    data = {
        "day": "2026-12-28",
        "status": "verified",
        "source": "demo",
        "checked_at": "2026-12-28T20:00:00+08:00",
        "research_only": True,
    }
    post(tmp_path, "example", data)
    with pytest.raises(ValueError, match="newer"):
        post(tmp_path, "partial", dict(data, status="partial"))
    assert (tmp_path / "latest/market.md").read_text() == "example\n"


def test_public_bulletin_never_uses_drive(tmp_path, monkeypatch, capsys):
    import tools.brief as bulletin

    now = datetime.now(bulletin.TZ)
    close = now.date() if now.hour >= 16 else now.date() - timedelta(days=1)
    while close.weekday() >= 5:
        close -= timedelta(days=1)
    axis = {close - timedelta(days=i): 100 + i for i in range(80)}
    monkeypatch.setattr(bulletin, "fetch", lambda code, **kwargs: axis)
    monkeypatch.setenv("RCLONE_CONFIG", str(tmp_path / "private.conf"))
    (tmp_path / "private.conf").write_text("private-marker")
    root = tmp_path / "reports"
    for mode in ["daily", "weekly", "monthly"]:
        bulletin.brief(root, mode)
    files = {p.name: p.read_text() for p in (root / "latest").iterdir()}
    assert json.loads(files["market.json"])["status"] == "index_only"
    assert {"weekly.md", "monthly.md"} <= files.keys()
    assert "private-marker" not in str(files) + capsys.readouterr().out
    bulletin.brief(root)
    assert (root / "latest/market.md").read_text() == files["market.md"]


def test_drive_job_never_creates_public_files(tmp_path, monkeypatch, shared, capsys):
    from tools import cloud, fulla, publish as writer
    from market_risk import release

    class LocalLake:
        def confirm(self, day, now):
            assert day == "2024-06-28"

        def __init__(self, root, cache):
            self.store = Store(root, cache)
            self.id = "private-snapshot"
            self.short_industry = False

        def calendar(self, now):
            return ["2024-06-28"], str(now.date() + timedelta(days=2))

        def panels(self, sessions, folder):
            return {key: (shared.parent / "panel.parquet", "") for key in ("broad", "csi1000")}

    def replay(panel, out, day, shared=True):
        assert shared and day == "2024-06-28"
        shutil.copytree(panel.parent / "run", out)

    monkeypatch.chdir(tmp_path)
    (tmp_path / "config").touch()
    for k, v in {
        "MODE": "daily",
        "LAKE": "source",
        "OUTPUT": "drive",
        "RCLONE_CONFIG": "config",
        "GITHUB_RUN_ID": "222",
        "GITHUB_RUN_ATTEMPT": "1",
        "GITHUB_SHA": "demo",
        "PREVIEW": "true",
    }.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(fulla, "Lake", LocalLake)
    monkeypatch.setattr(release, "run", replay)
    monkeypatch.setattr(writer, "bundle", lambda *a, **kw: bundle(*a, render_pdf=False))
    cloud.main()
    assert not (tmp_path / "drive").exists()
    monkeypatch.setenv("PREVIEW", "false")
    cloud.main()
    cloud.main()
    assert not (tmp_path / "reports").exists()
    assert not (tmp_path / "local/summary").exists()
    assert "private-snapshot" not in capsys.readouterr().out
    c = open_client(tmp_path / "drive")
    assert len(c.records) == 1 and c.market.latest()["source_snapshot"] == "private-snapshot"
    # A damaged current file must be replaced by a newly generated release, never patched.
    old = c.store.path(c.record["path"]).parent / "csi1000/risk_model.json"
    old.write_text("broken")
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "2")
    assert cloud.main() == "verified_current"
    new = open_client("drive", universe="csi1000")
    assert len(new.records) == 2 and new.risk.latest()
    assert old.read_text() == "broken"
    assert cloud.main() == "verified_existing"
    desk = new.store.path("reports/daily/2024/06/28/" + new.record["id"] + "/studio.html")
    desk.write_text("damaged")
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "3")
    assert cloud.main() == "verified_current"
    assert len(open_client("drive").records) == 3
    assert desk.read_text() == "damaged"
    assert cloud.main() == "verified_existing"


def test_index_rejects_corrupt_order_and_cross_release(tmp_path, shared):
    from market_risk_client import validate_index

    stage, store, item = packaged(tmp_path, shared)
    publish(store, stage, item, *current(store))
    _, index = current(store)
    stamp = index["releases"][0]
    with pytest.raises(ValueError):
        validate_index(dict(index, releases=[stamp, stamp]))
    with pytest.raises(ValueError):
        validate_index(dict(index, releases=[dict(stamp, path="other/manifest.json")]))
    with pytest.raises(ValueError):
        validate_index(dict(index, releases=[]))
    index["releases"][0]["source"] = "changed"
    store.path("CURRENT.json").write_text(json.dumps(index))
    with pytest.raises(ValueError, match="invalid release"):
        open_client(store.root).risk.latest()


def test_incomplete_pool_cannot_publish(tmp_path, shared):
    now = datetime.now(timezone.utc)
    with pytest.raises(ValueError, match="both universes"):
        bundle(
            {"broad": shared},
            tmp_path / "out",
            "daily",
            "fixture",
            now,
            now + timedelta(hours=5),
            "single",
            "rev",
        )


def test_reconstructed_replay_archive(tmp_path, shared):
    runs = {}
    for key in ("broad", "csi1000"):
        runs[key] = tmp_path / key
        shutil.copytree(shared, runs[key])
        from market_risk.release import verify

        receipt = dict(
            sha256=verify(runs[key])["inputs"]["panel"],
            snapshot="test",
            history_revision=dict(
                id="test", manifest_sha256="a" * 64, metadata={"observed_at": "2025-01-01T00:00:00+00:00"}
            ),
            reconstructed_industry_rows=22,
            reconstructed_valuation_days=["2024-12-30"],
        )
        (tmp_path / (key + ".source.json")).write_text(json.dumps(receipt))
    now = datetime.now(timezone.utc)
    stage = tmp_path / "stage"
    item, md, data = bundle(runs, stage, "backfill", "test", now, None, "test-2", "abc")
    folder = (stage / item["path"]).parent
    risk = json.loads((folder / "risk_model.json").read_text())
    assert risk["extensions"]["replay_only"] and risk["known_at"] == risk["valid_until"] == now.isoformat()
    assert data["status"] == "replay" and "历史重建" in md
    import pandas as pd

    assert pd.read_parquet(folder / "replay" / "market_state.parquet").date.nunique() == 130


def test_joint_views_are_pinned_and_fail_together(tmp_path, shared, monkeypatch):
    from market_risk_client.consumers import joint_research_view

    stage, store, item = packaged(tmp_path, shared)
    publish(store, stage, item, *current(store))
    read = Store.read
    calls = []

    def once(self, key, *args, **kwargs):
        if key == "CURRENT.json":
            calls.append(key)
        return read(self, key, *args, **kwargs)

    monkeypatch.setattr(Store, "read", once)
    views = joint_research_view("factor-portfolio-engine", root=store.root, expected_day=item["day"])
    assert calls == ["CURRENT.json"]
    assert {v["release_id"] for v in views.values()} == {item["id"]}
    assert {v["data"]["risk"]["extensions"]["universe"] for v in views.values()} == {"broad", "csi1000"}
    with pytest.raises(ValueError, match="session"):
        joint_research_view("qsearch", root=store.root, expected_day="2027-01-04")
    (store.path(item["path"]).parent / "market_snapshot.json").write_text("bad")
    with pytest.raises(ValueError, match="digest"):
        joint_research_view("factor-portfolio-engine", root=store.root, expected_day=item["day"])


def test_receipt_changed_while_uploading(tmp_path, shared):
    stage, store, item = packaged(tmp_path, shared)

    def reject():
        raise ValueError("receipt changed")

    with pytest.raises(ValueError, match="receipt changed"):
        publish(store, stage, item, *current(store), before_advance=reject)
    assert current(store)[0] is None


def test_environment_overlay_and_matrix(tmp_path, shared):
    import pandas as pd
    from market_risk.context import fingerprint
    from market_risk.overlay import overlay
    from market_risk.strategy import matrix

    dates = pd.read_csv(shared / "market.csv").date
    start, end = dates.iloc[-2:]
    source = tmp_path / "source.json"
    r = dict(
        strategy="x",
        version="1",
        date=end,
        environment_date=start,
        status="filled",
        signal_at=end + "T08:30:00+08:00",
        start=end + "T09:30:00+08:00",
        end=end + "T15:00:00+08:00",
        gross=0.01,
        baseline=0.005,
    )
    source.write_text(json.dumps([r]))
    matrix(shared, source, tmp_path / "matrix")
    obj = json.loads((tmp_path / "matrix").read_text())
    assert obj["observations"][0]["edge"] == 0.005 and obj["cells"][0]["insufficient"]
    source.write_text(json.dumps([dict(r, start=start + "T15:00:00+08:00")]))
    with pytest.raises(ValueError, match="clock"):
        matrix(shared, source, tmp_path / "future")
    at = start + "T15:00:00+08:00"
    quote = dict(observed_at=at, published_at=at)
    item = dict(status="ok", observation=quote, digest=fingerprint(quote), delta={"return": 0.01})
    source.write_text(
        json.dumps(dict(mode="replay", snapshots=[dict(cutoff=at, series={"HSI": item}, events=[])]))
    )
    overlay(shared, source, tmp_path / "overlay", source)
    data = json.loads((tmp_path / "overlay").read_text())
    assert len(data["trials"]) == 4 and data["narrative"]["mode"] == "template"


def test_formal_reading_matches_manifest(tmp_path, shared, monkeypatch):
    from tools import reader, reading

    stage, store, item = packaged(tmp_path, shared)
    publish(store, stage, item, *current(store))
    day = item["day"]
    choices = reader.choose(store, day, reader.sources(store, [])[day])
    monkeypatch.setattr(reader, "entries", lambda p: {f.name: "example" for f in p.iterdir()})
    data, links, extra = reader.load_page(store, day, choices)
    rendered = reading.render(data, links, **extra)
    assert "正式日报" in rendered and "交互研究台" in rendered
    assert "领先" in rendered and "结构拆解" in rendered
    store.path(reader.directory(day, item) + "/market.md").write_text("changed")
    with pytest.raises(ValueError, match="unverified"):
        reader.load_page(store, day, choices)
