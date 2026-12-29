import json

import numpy as np
import pandas as pd
import pytest

from examples.generate import fixture
from market_risk.diagnostics import diagnostics
from market_risk.outcomes import labels, holdout, event_stats
from market_risk.research import estimate, styles
from market_risk.validation import calibration


@pytest.fixture(scope="module")
def research():
    x = fixture(days=508)
    x["gold"] = x.market
    s = estimate(x, 135)
    return s, diagnostics(s)


def test_direction_and_sources(research):
    s, d = research
    json.dumps(d, allow_nan=False)
    b = d["beta"]
    assert b["spread_5"] == pytest.approx(-s.daily.spread_beta.tail(5).mean())
    assert b["pure_1"] == pytest.approx(-s.factors.beta.iloc[-1])
    assert b["spread_1"] == pytest.approx(b["industry_effect"] + b["selection_effect"])
    assert b["spread_1"] == pytest.approx(
        sum(b["style_effects"].values()) + b["fitted_industry"] + b["residual_effect"]
    )
    assert b["valid_252"] == 252
    assert b["percentile_252"] == pytest.approx(
        (-s.style_history.spread_beta).rolling(5).mean().rank(pct=True).iloc[-1]
    )
    assert len(s.daily) == 135 and len(s.style_history) == 256
    assert styles(s).set_index("style").loc["beta", "valid_252"] == 252
    assert d["styles"]["analyst"]["available"] is False


def test_risk_calibration(research):
    s, d = research
    r = d["stress"]
    assert r["var95"] <= r["es95"]
    assert r["correlation_halfway_sigma"] >= r["daily_sigma"]
    assert r["daily_sigma"] ** 2 == pytest.approx(
        sum(r["factor_variance_contributions"].values()) + r["specific_variance"]
    )
    prev = s.recent[-1]
    a = prev.x.benchmark @ prev.B
    assert a @ pd.Series(r["reverse_stress"]["factor_shocks"]) == pytest.approx(-0.05)
    assert d["calibration"]["coverage"]["benchmark"]["expected"] == 75
    assert d["horizon_risk"]["5"]["evaluated"] == 15
    assert d["environment"]["gold"]["n"] == 135
    assert not d["environment"]["credit_spread"]["available"]
    assert {row["stage"] for row in d["calibration"]["paired"]} == {"earlier", "full", "holdout"}


def test_missing_weight_and_candidate_day():
    x = fixture(days=320)
    x.loc[(x.date == x.date.max()) & (x.symbol == "TEST000"), "r"] = np.nan
    s = estimate(x, 65)
    raw, summary = s.validation
    s.validation = (raw[~((raw.model == "sample") & (raw.date == raw.date.min()))], summary)
    c = calibration(s)
    b = c["coverage"]["benchmark"]
    assert (b["expected"], b["evaluated"], b["excluded"], b["joint_n"]) == (5, 4, 1, 3)
    assert b["max_missing_weight"] == pytest.approx(1 / 80)
    assert all(r["n"] == 3 for r in c["paired"] if r["book"] == "benchmark" and r["stage"] == "full")


def test_short_and_history_gap():
    x = fixture(days=257)
    x.loc[x.date == x.date.unique()[251], "weight"] = 0
    s = estimate(x, 1)
    d = diagnostics(s)
    assert not s.issues and d["history_gaps"]
    assert d["beta"]["percentile_252"] is None
    assert d["windows"]["5"]["current_state"]["insufficient"]
    assert d["stress"]["model_available"] is False
    assert d["calibration"]["coverage"] == {}


@pytest.mark.parametrize("h", [1, 5, 10, 20])
def test_purged_labels_and_holdout(h):
    n = 500
    d = pd.DataFrame(
        {
            "state": ["A", "B"] * (n // 2),
            "rotation": "A",
            "benchmark": -0.01,
            "turnover": 0.2,
            "low_beta": -0.02,
        },
        index=pd.bdate_range("2020-01-01", periods=n),
    )
    f = labels(d, h)
    assert f.returns.iloc[0] == pytest.approx(0.99**h - 1)
    assert f.returns.tail(h).isna().all()
    e = event_stats(d.state, f, h)
    events = sorted(pd.Timestamp(day) for v in e.values() for day in v["dates"])
    assert np.diff(d.index.get_indexer(events)).min() >= h
    assert e["A"]["failures"]
    report = holdout(d, f, h)["state"]
    assert report["n"] > 0 and report["train_last_realization"] < report["tests"][0]["date"]
    d.iloc[-60:, d.columns.get_loc("benchmark")] = 0.15
    revised = holdout(d, labels(d, h), h)["state"]
    assert revised["tests"][0]["conditional"] == report["tests"][0]["conditional"]
    assert revised["mae"] > report["mae"]
