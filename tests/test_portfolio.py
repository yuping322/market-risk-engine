"""Synthetic statements and nested baskets only."""

import json
import numpy as np
import pandas as pd
import pytest

from market_risk.book_stress import capacity, history_tail, reverse_stress
from market_risk.ledger import FEES, expand, reconcile
from examples.generate import fixture


def test_capacity_and_reverse():
    x = pd.DataFrame(
        dict(
            adv20=[1.0, 0, 1.0, 1.0],
            close=[2.0, 4.0, 2.0, 3.0],
            down_limit=[1.0, 2.0, 2.0, 2.0],
            suspended=[False, False, False, True],
        )
    )
    w = pd.Series([0.7, 0.1, 0.1, 0.1])
    days, reason, grid = capacity(x, w, 1000.0)
    assert days[0] == pytest.approx(7)
    assert days[1:].isna().all()
    assert reason.tolist() == ["", "no_adv", "limit_down", "suspended"]
    assert grid[0]["blocked_weight"] == pytest.approx(0.3)
    assert grid[0]["max_exit_days"] is None
    assert grid[0]["remaining_5d"] > grid[3]["remaining_5d"] > grid[6]["remaining_5d"]
    exposure = pd.Series([1.0, -1.0])
    F = pd.DataFrame([[4.0, 1.0], [1.0, 1.0]])
    result = reverse_stress(exposure, F, 0.1)
    assert sum(result["effects"].values()) == pytest.approx(-0.1)
    assert result["distance_sigma"] == pytest.approx(0.1 / np.sqrt(3.0))
    assert reverse_stress(exposure * 0, F)["shock"] is None
    factors = pd.DataFrame(
        {0: np.linspace(-0.10, 0.01, 60), 1: 0.0}, index=pd.date_range("2024-01-01", periods=60)
    )
    assert history_tail(exposure, factors)["expected_shortfall_95"] == pytest.approx(-factors[0][:3].mean())
    factors.iloc[0, 0] = np.nan
    assert history_tail(exposure, factors)["var_95"] is None


def test_hidden_and_nested(tmp_path):
    p, c, o, a = [tmp_path / k for k in ("p", "c", "o", "a")]
    p.write_text("date,book,symbol,kind,weight\n2026-01-05,A,F,fund,1\n2026-01-05,B,X,stock,1\n")
    raw = "fund,symbol,kind,effective,published,observed,weight,source\nF,G,fund,2026-01-01,2026-01-02,2026-01-03,1,disclosure\nG,X,stock,2026-01-01,2026-01-02,2026-01-03,.7,index_proxy\nG,Y,stock,2026-01-03,2026-01-03,2026-01-05,1,disclosure\n"
    c.write_text(raw)
    result = expand(p, c, o, a)
    assert result["unknown_max_weight"] == pytest.approx(0.3)
    assert result["proxy_max_weight"] == pytest.approx(0.7)
    assert result["max_depth"] == 2
    assert pd.read_csv(a / "overlaps.csv").hidden_overlap[0] == pytest.approx(0.7)
    c.write_text(raw.replace("G,X,stock", "G,F,fund"))
    with pytest.raises(ValueError, match="cyclic"):
        expand(p, c, tmp_path / "new")


def test_net_long_periods(tmp_path):
    dates = pd.bdate_range("2025-12-10", periods=42)
    price = np.arange(42) + 10.0
    nav = 49 + 5 * price
    opening = np.r_[100, nav[:-1]]
    daily = nav / opening - 1

    def save(name, **fields):
        pd.DataFrame(dict(trade_date=dates, **fields)).to_csv(tmp_path / (name + ".csv"), index=False)

    save(
        "cash_ledger",
        cash=49,
        cash_before_execution=np.r_[100, np.full(41, 49)],
        fees=np.r_[1.5, np.zeros(41)],
        dividends=0,
        other_cash_flow=0,
        nav=nav,
        cash_interest=1,
        financing_cost=1,
    )
    save(
        "daily_portfolio_pnl",
        nav_open=opening,
        nav_close=nav,
        gross_return=daily + np.r_[0.015, np.zeros(41)],
        net_return=daily,
        benchmark_return=0.001,
    )
    save("holdings", security_code="X", shares=5, market_value=5 * price, close_price=price)
    pd.DataFrame(
        [
            dict(
                trade_date=dates[0],
                security_code="X",
                side="buy",
                filled_shares=5,
                filled_notional=50,
                execution_price=10,
                **dict(zip(FEES, [1, 0, 0, 0.5, 0, 0])),
            )
        ]
    ).to_csv(tmp_path / "trade_ledger.csv", index=False)
    panel = tmp_path / "panel.parquet"
    raw = fixture(days=294)
    raw["date"] = pd.bdate_range(end=dates[-1], periods=294).repeat(1).tolist() * 80
    raw["symbol"] = raw.symbol.replace("TEST000", "X")
    raw.to_parquet(panel, index=False)
    out = tmp_path / "out"
    assert reconcile(tmp_path, out, panel=panel)["status"] == "ok"
    factors = json.loads((out / "net_factors.json").read_text())["interval"]
    assert factors["sessions"] == 42 and "beta" in factors["effects"]
    assert factors["portfolio"] == pytest.approx(nav[-1] / 100 - 1)
    result = json.loads((out / "net_attribution.json").read_text())
    assert len(result["Q"]) == len(result["Y"]) == 2
    assert result["interval"]["portfolio"] == pytest.approx(nav[-1] / 100 - 1)
    assert sum(result["interval"]["effects"].values()) == pytest.approx(result["interval"]["active"])
    assert result["interval"]["effects"]["slippage_cost"] < 0
    reconcile(tmp_path, tmp_path / "interval", start=str(dates[1].date()), end=str(dates[4].date()))
    assert json.loads((tmp_path / "interval/net_attribution.json").read_text())["interval"]["sessions"] == 4
    stmt = tmp_path / "daily_portfolio_pnl.csv"
    pd.read_csv(stmt).drop(columns="benchmark_return").to_csv(stmt, index=False)
    result = reconcile(tmp_path, tmp_path / "absolute", panel=panel)
    assert result["benchmark"] == "unavailable" and result["net_factors"] == "blocked"
    absolute = json.loads((tmp_path / "absolute/net_attribution.json").read_text())["interval"]
    assert "active" not in absolute and "benchmark" not in absolute
    assert sum(absolute["effects"].values()) == pytest.approx(nav[-1] / 100 - 1)
    assert pd.read_csv(tmp_path / "absolute/bridge.csv").benchmark_return.isna().all()
    save("holdings", security_code="X", shares=10, market_value=5 * price, close_price=price / 2)
    fail = reconcile(tmp_path, tmp_path / "fail")
    assert fail["status"] == "fail" and fail["share_mismatch_days"] == 1
    assert not (tmp_path / "fail/net_attribution.json").exists()
