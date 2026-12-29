import json
import pandas as pd
import numpy as np
import pytest
from market_risk.pulse import distribution, BINS, Ladder, price_limits, flow_windows, phases
from market_risk.trials import compare_signals
from market_risk.market import themes
from market_risk.watch import journal
from market_risk.strategy import joint


def test_distribution():
    r = pd.Series([-0.05, -0.03, -0.01, 0, 0.01, 0.03, 0.05, None])
    z = distribution(r)
    assert [z["bin_" + k] for k in BINS] == [1] * 7
    assert z["advancers"] == z["decliners"] == 3


def test_price_ladder_and_exit():
    df = pd.DataFrame(
        {
            "close": [9, 10, 9, 10],
            "high": [10, 10, 9, None],
            "up_limit": [10] * 4,
            "weight": [0.25] * 4,
            "r": [0.1, 0.2, 0.3, 0.4],
        },
        index=list("abcd"),
    )
    ok, touched, sealed = price_limits(df)
    assert (ok.sum(), touched.sum(), sealed.sum()) == (3, 2, 1)
    assert sealed[touched].mean() == 0.5
    track = Ladder()
    m = {}
    track.update("d1", df, m)
    assert m["censored_streaks"] == 1
    df.loc["a", "close"] = 10
    df.loc["c", ["high", "close"]] = 10
    track.update("d2", df, m)
    assert m["ladder1"] == 2 and m["eligible1"] == 0
    df.loc["c", "weight"] = 0
    df["board_status"] = ["broken", "sealed", "sealed", None]
    track.update("d3", df, m)
    assert (m["scored1"], m["eligible1"], m["promotion1"]) == (1, 2, 1)
    assert m["board_next_exit"] == 1 and m["board_conflicts"] == 1
    df.loc["a", "high"] = np.nan
    track.update("d4", df, m)
    assert np.isnan(m["promotion2"]) and m["eligible2"] == 1


def test_matched_flow_and_break():
    f = pd.DataFrame(
        dict(
            matched_n=[1] * 6,
            n=[1] * 6,
            flow_positive=[1] * 6,
            matched_return=[0.02] * 6,
            flow_cny=[10, 20, -30, 0, 10, 10],
            matched_cny=[100, 1000, 300, 200, 100, 100],
        )
    )
    x = flow_windows(f)
    assert x.flow_intensity5.iloc[4] == pytest.approx(10 / 1700)
    assert x.price_flow.iloc[2:4].tolist() == ["涨价净流出", "中性"]
    days = pd.date_range("2025-01-01", periods=7)
    f = f.assign(date=days.delete(2), industry="x", breadth=0.9, ret=0.02)
    assert phases(f, days, "industry").flow_intensity5.isna().all()


def test_theme_membership():
    t = pd.DataFrame(dict(date=["2026-01-05"] * 2, theme=["a", "b"], symbol=["x", "x"]))
    r = pd.DataFrame(dict(x=[0.01, 0.02]), index=pd.date_range("2026-01-05", periods=2))
    x = themes(t, r)
    assert (
        x.ret.tolist() == [0.02, 0.02]
        and x.unique_day_members.eq(1).all()
        and x.gross_day_members.eq(2).all()
    )
    assert x.ex_leader.isna().all()
    with pytest.raises(ValueError, match="late"):
        themes(t.assign(known_at="2026-01-06T08:00:00+08:00"), r)


def test_walk_forward_purge_and_gaps():
    idx = pd.date_range("2023-01-01", periods=180)
    f = pd.DataFrame({"benchmark": np.sin(np.arange(180)) * 0.01}, index=idx)
    x = pd.Series(np.arange(180, dtype=float), index=idx)
    x.iloc[60] = np.nan
    results = compare_signals(f, {"x": x, "failed": x * np.nan})
    assert list(results[results.feature == "x"].expected) == [119, 23, 11, 5]
    assert results.scored.iloc[0] == 118 and results.insufficient.iloc[1:].all()
    assert results[results.feature == "failed"].scored.eq(0).all()
    assert results.q_bh.dropna().ge(results.p.dropna()).all()


def test_incident_journal(tmp_path):
    def send(state, fail=False):
        return journal(tmp_path / "events.sqlite", "2026-01-01", {"feed": state}, fail)

    assert send("failed", True)["pending"] == 1
    assert len(send("failed")["delivered"]) == 1
    assert not send("failed")["delivered"] and not send("未知")["delivered"]
    assert len(send("ok")["delivered"]) == 1
    assert not send("ok")["delivered"]


def test_joint_capacity_fx(tmp_path):
    q = {
        "symbol": "abc",
        "shares": 50,
        "price": 10,
        "currency": "HKD",
        "fx": {
            "pair": "HKD/CNY",
            "observed_at": "2026-01-01T08:00:00Z",
            "expires": "2026-01-02T08:00:00Z",
            "return": 0.02,
        },
    }
    model = dict(
        as_of="2026-01-01T10:00:00Z",
        base="CNY",
        positions=[dict(q, book="a"), dict(q, book="b")],
        instruments={
            "abc": {
                "shocks": [{"id": "market", "return": -0.1}],
                "sessions": [
                    {"capacity_shares": 20, "status": "limit_down" if i == 0 else "open"} for i in range(10)
                ],
            }
        },
    )
    (tmp_path / "x").write_text(json.dumps(model))
    joint(tmp_path / "x", tmp_path / "out")
    a = json.loads((tmp_path / "out").read_text())["positions"][0]
    assert a["remaining_shares"]["1"] == 50 and a["remaining_shares"]["3"] == 30
    assert a["base_return"] == pytest.approx(-0.082)
    model["instruments"]["abc"]["shocks"] *= 2
    (tmp_path / "x").write_text(json.dumps(model))
    with pytest.raises(ValueError, match="duplicate"):
        joint(tmp_path / "x", tmp_path / "other")


def test_currency_equivalent_and_missing():
    from tools.flow_review import compare

    a = pd.DataFrame(
        {
            "date": "2025-01-02",
            "symbol": ["x", "y", "z"],
            "definition": "net_inflow",
            "source": "a",
            "amount": 100,
            "amount_unit": "1000_CNY",
            "net": [1, 0, None],
            "net_unit": "10000_CNY",
        }
    )
    b = a.assign(source="b", amount=100000, amount_unit="CNY", net=[10000, 0, None], net_unit="CNY")
    assert compare(a, b).status.tolist() == ["matched", "matched", "unavailable"]
    assert compare(a, b.iloc[1:]).status.iloc[0] == "source_gap"
    assert compare(a, b.assign(net=1)).status.iloc[0] == "difference"
    with pytest.raises(ValueError):
        compare(a, b.assign(amount_unit="unknown"))


def test_restricted_route(tmp_path):
    from tools.local_channel import route
    from datetime import datetime

    store = tmp_path / "events.sqlite"
    journal(store, "2026-02-01", {"index": "sensitive detail", "broad.risk": "下跌扩散", "book": "ignored"})

    def send(hour, timeout=False):
        return route(
            store,
            "operations",
            datetime.fromisoformat("2026-02-01T" + hour + ":00+08:00"),
            ("22:00", "07:00"),
            timeout,
        )

    assert send("06:59")["mode"] == "quiet"
    assert send("07:00", True)["mode"] == "timeout"
    assert send("07:01")["events"] == [
        {"id": 1, "date": "2026-02-01", "key": "index", "state": "unavailable"}
    ]
    assert not send("07:02")["events"]
