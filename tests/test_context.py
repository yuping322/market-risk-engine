from datetime import datetime, timezone
import json
import pandas as pd
import pytest
from market_risk.context import clock, fingerprint, snapshot, archive, context, series_change
from market_risk.forward import score
from tools.global_close import normalize
from tools.domain_audit import profile
from tools.capture import capture


def obs(day, value=1, **extra):
    stamp = day + "T16:30:00+08:00"
    row = dict(
        series="HSI",
        currency="HKD",
        timezone="Asia/Hong_Kong",
        kind="index",
        unit="points",
        date=day,
        as_of=day + "T16:00:00+08:00",
        published_at=stamp,
        observed_at=stamp,
        value=value,
        source="test",
    )
    return {**row, **extra}


def test_revisions_and_cutoffs(tmp_path):
    a = obs("2025-03-03", 100)
    b = obs("2025-03-04", 101, prior_date=a["date"])
    c = dict(b, value=102, observed_at="2025-03-05T01:00:00+08:00")
    plan = [{"series": "HSI", "max_hours": 48}, {"series": "other", "supported": False}]

    def query(stamp):
        return snapshot([a, c, b], clock(stamp), plan)["series"]["HSI"]

    assert query("2025-03-04T15:00:00+08:00")["observation"] == a
    assert query("2025-03-04T20:00:00+08:00")["delta"]["return"] == pytest.approx(0.01)
    assert query("2025-03-05T08:50:00+08:00")["delta"]["return"] == pytest.approx(0.02)
    assert query("2025-03-07T08:50:00+08:00")["status"] == "stale"
    source = tmp_path / "in"
    source.write_text(json.dumps([a, b, c]))
    db = tmp_path / "db"
    assert archive(source, db)["added"] == 3 and archive(source, db)["added"] == 0
    (tmp_path / "plan").write_text(json.dumps(dict(series=plan, cutoffs=["2025-03-04T20:00:00+08:00"])))
    context(tmp_path / "plan", tmp_path / "out", store=db)
    x = json.loads((tmp_path / "out").read_text())["snapshots"][0]
    assert x["series"]["HSI"]["status"] == "missing" and x["series"]["other"]["status"] == "unsupported"
    with pytest.raises(ValueError, match="unit"):
        snapshot([dict(a, unit="percent")], clock("2025-03-05T00:00:00Z"), plan)


def test_event_consensus_and_revision():
    base = obs(
        "2025-03-03",
        None,
        kind="event",
        unit="event",
        measure="bp",
        event_id="e",
        state="scheduled",
        consensus=12,
    )
    actual = obs("2025-03-04", 11, kind="event", unit="event", measure="bp", event_id="e", state="actual")
    revision = dict(actual, state="revised", source="b", observed_at="2025-03-05T01:00:00Z", value=15)
    records = [revision, actual, base]
    event = snapshot(records, clock("2025-03-05T02:00:00Z"), [])["events"][0]
    assert event["surprise"] == -1 and event["current"]["value"] == 15 and event["first"]["value"] == 11
    assert snapshot(records, clock("2025-03-04T02:00:00Z"), [])["events"][0]["first"] is None


def test_etf_split_margin_venue_roll():
    a = obs("2025-03-03", 100, kind="etf", unit="shares")
    b = dict(a, date="2025-03-04", prior_date=a["date"], value=200, nav=5, split_factor=2, distribution=0.1)
    assert series_change(b, a)["estimated_subscription"] == 0
    assert series_change(dict(b, kind="margin"), dict(a, kind="margin"))["reason"] == "venue_gap"
    assert series_change(dict(b, contract="b"), dict(a, contract="a"))["reason"] == "roll"
    assert (
        series_change(dict(b, kind="yield", value=2.5), dict(a, kind="yield", value=2))["change_bp"] == 50
    )


def test_global_dst_and_gaps():
    dates = ["2025-03-07", "2025-03-10"]
    frame = pd.DataFrame({"日期": dates, "最新价": [110, 111], "代码": ["SPX"] * 2})
    a, b = normalize(frame, "SPX", datetime(2025, 3, 11, tzinfo=timezone.utc), dates)
    assert clock(a["as_of"]).hour == 22 and clock(b["as_of"]).hour == 21
    assert series_change(b, a)["return"] == pytest.approx(111 / 110 - 1)
    assert series_change(dict(b, prior_date=None), a)["reason"] == "calendar_gap"
    x = profile(pd.DataFrame(dict(date=dates[:1], value=[0])), ["date", "value"], dates)
    assert x["status"] == "stale" and x["continuous"] == 0


def test_frozen_grid_and_manual_decisions(tmp_path):
    days = pd.bdate_range("2026-12-31", periods=19)
    days = days[days != pd.Timestamp("2027-01-01")].strftime("%Y-%m-%d").tolist()
    rows = []
    for i, day in enumerate(days[:-1]):
        data = dict(
            status="index_only",
            day=day,
            schema="index-brief/1",
            source="Tencent",
            checked_at=day + "T19:30:00+08:00",
            indices={"sh000852": {"5": -0.05}, "sh000300": {"5": -0.03}},
        )
        stamp = days[i + 1] + ("T09:30:00+08:00" if i == 5 else "T08:50:00+08:00")
        rows.append(dict(mode="schedule", report=data, digest=fingerprint(data), observed_at=stamp))
    manual = [
        dict(
            group="C",
            signal=False,
            observed_at=days[1] + "T09:29:00+08:00",
            day=days[0],
            digest=rows[0]["digest"],
        )
    ]
    result = score(rows, days, clock(days[-1] + "T07:00:00Z"), manual)
    assert [r["day"] for r in result["days"] if r["grid"]] == days[::5]
    assert result["pending"] == 1 and result["comparisons"]["AB"]["B"]["tp"] == 2
    assert result["comparisons"]["ABC"]["C"]["fn"] == 1 and result["segments"]["B"] == 2
    assert not result["days"][5]["timely"]
    assert (
        score([dict(r, mode="workflow_dispatch") for r in rows], days, clock(days[-1] + "T10:00:00Z"))[
            "timely"
        ]
        == 0
    )
    last = tmp_path / "latest"
    last.mkdir()
    for name in ["market", "status"]:
        (last / (name + ".json")).write_text(json.dumps(data))
    assert capture(tmp_path, tmp_path / "out", "workflow_dispatch")["digest"] == fingerprint(data)


def test_archived_paths_and_gates():
    from tools.path_review import stocks, etf

    paths = pd.DataFrame(
        {
            "book": "a",
            "case": "original_baseline",
            "trade_date": ["day1", "day2"],
            "opening_equity_cny": [100, 110],
            "equity_cny": [110, 99],
            "fees_cny": 1,
            "net_return": [0.1, -0.1],
        }
    )
    summary = pd.DataFrame([dict(book="a", case="original_baseline", fees=2, days=2, net=-0.01)])
    assert stocks(paths, summary)["paths"][0]["paired_delta"] == 0
    with pytest.raises(ValueError, match="discrepancy"):
        stocks(paths, summary.assign(fees=4))
    audit = pd.DataFrame(
        {
            "execution_date": ["a", "b"],
            "净收益率%": [1, -1],
            "technical_pass": [False, True],
            "valid_forward_session": [True, True],
        }
    )
    assert etf(audit)["disputed_dates"] == ["a"]


def test_trial_immutable_and_tamper(tmp_path):
    from market_risk.forward import register, forward

    cfg = {
        k: "example"
        for k in (
            "trial",
            "hypothesis",
            "direction",
            "universe",
            "baseline",
            "availability",
            "primary_metric",
            "exit_rule",
            "sample",
        )
    }
    path = tmp_path / "trial"
    path.write_text(json.dumps(cfg))
    register(path, tmp_path / "registry")
    with pytest.raises(FileExistsError):
        register(path, tmp_path / "registry")
    p = tmp_path / "registry/example.json"
    p.write_text(json.dumps({**json.loads(p.read_text()), "direction": "other"}))
    with pytest.raises(ValueError, match="modified"):
        forward(tmp_path, tmp_path / "missing", "2026-01-01T00:00:00Z", tmp_path / "output", registration=p)


def test_status_reuse_and_gaps():
    from tools.attach_observations import join

    base = pd.DataFrame({"date": ["2025-01-02", "2025-01-03"], "symbol": "a", "r": [0.01, None]})
    o = base.drop(columns="r").assign(
        board_status="none",
        trading_status=["trading", "suspended"],
        security_id=["a1", "a2"],
        observed_at=base.date + "T18:00:00+08:00",
        published_at=base.date + "T16:00:00+08:00",
    )
    with pytest.raises(ValueError, match="reused"):
        join(base, o)
    x, counts = join(base, o.iloc[1:])
    assert counts["unknown_board"] == 1 and x.trading_status.iloc[0] == "unknown"
    with pytest.raises(ValueError, match="clock"):
        join(base, o.iloc[:1].assign(observed_at="2025-01-03T18:00:00+08:00"))
