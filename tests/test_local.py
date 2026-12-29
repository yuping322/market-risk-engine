import json
import pandas as pd
import numpy as np
import pytest
from examples.generate import fixture
from market_risk.release import digest
from market_risk.research import estimate
from market_risk.validation import evidence
from market_risk.ops import assemble, daily, status, recover, locked, ingest_ready, backfill
from market_risk.ledger import reconcile, expand
from market_risk.enrich import dividends
from tools.qdata_panel import normalize


def test_two_clocks_and_incremental(tmp_path):
    a, b, out = tmp_path / "history.parquet", tmp_path / "patch.parquet", tmp_path / "out.parquet"
    base = pd.DataFrame(
        {
            "date": ["2026-01-05"],
            "symbol": ["s"],
            "r": [0.1],
            "published_at": ["2026-01-05T17:00:00+08:00"],
            "observed_at": ["2026-01-05T17:30:00+08:00"],
        }
    )
    patch = pd.concat(
        [
            base.assign(r=0.2, observed_at="2026-01-05T18:00:00+08:00"),
            base.assign(r=0.9, observed_at="2026-01-05T21:00:00+08:00"),
        ]
    )
    base.to_parquet(a)
    patch.to_parquet(b)
    assert assemble(a, out, b)["rejected_late"] == 1
    assert pd.read_parquet(out).r.iloc[0] == 0.2
    pd.concat([base, patch]).to_parquet(b)
    assemble(b, tmp_path / "full.parquet")
    pd.testing.assert_frame_equal(pd.read_parquet(out), pd.read_parquet(tmp_path / "full.parquet"))
    base.assign(r=0.3).to_parquet(b)
    with pytest.raises(ValueError, match="contradictory"):
        assemble(a, tmp_path / "reject.parquet", b)
    base.assign(observed_at="2026-01-05T18:00:00").to_parquet(b)
    with pytest.raises(ValueError, match="timezone"):
        assemble(b, tmp_path / "reject.parquet")


def test_day_and_recovery(tmp_path):
    store = tmp_path / "store"
    x = fixture(days=320)
    panel = tmp_path / "x.parquet"
    x.to_parquet(panel)
    day = str(x.date.max().date())
    result = backfill(panel, store, day, 2, 62)
    first, last = result["sessions"]
    assert daily(panel, store, day, 62)["reused"]
    assert status(store, day)["status"] == "ok"
    with pytest.raises(ValueError):
        daily(panel, store, day, 5)
    assert status(store)["key"] == last["key"]
    assert recover(store, first["key"])["key"] == first["key"]
    assert status(store, day)["status"] == "stale"
    with pytest.raises(ValueError):
        recover(store, "../bad")
    with locked(store):
        with pytest.raises(ValueError, match="writer"):
            daily(panel, store, day)
    (store / "history" / last["key"] / "report.html").write_text("damaged")
    with pytest.raises(ValueError, match="digest"):
        recover(store, last["key"])
    assert status(store)["key"] == first["key"]


def test_ready(tmp_path):
    a = fixture(days=315)
    dt = a.date.dt.strftime("%Y-%m-%d")
    a["published_at"] = dt + "T17:00:00+08:00"
    a["observed_at"] = dt + "T17:30:00+08:00"
    a.to_parquet(tmp_path / "raw.parquet")
    panel = tmp_path / "daily.parquet"
    assemble(tmp_path / "raw.parquet", panel)
    expected = dt.max()
    rec = dict(session=expected, panel=panel.name, clock="dual", sha256=digest(panel))
    receipt = tmp_path / (expected + ".ready.json")
    receipt.write_text(json.dumps(rec))
    assert ingest_ready(tmp_path, tmp_path / "s", expected, 62)["current"]
    receipt.write_text(json.dumps({**rec, "sha256": "invalid"}))
    with pytest.raises(ValueError):
        ingest_ready(tmp_path, tmp_path / "s", expected, 62)


def test_fund_weights_and_unknown(tmp_path):
    w, f, p = tmp_path / "w.csv", tmp_path / "f.csv", tmp_path / "expanded.csv"
    w.write_text("date,book,symbol,kind,weight\n2026-01-05,a,F,fund,.6\n2026-01-05,a,A,stock,.4\n")
    f.write_text(
        "fund,effective,published,symbol,weight\nF,2025-12-31,2026-01-04,A,.8\nF,2025-12-31,2026-01-05,B,1\n"
    )
    result = expand(w, f, p)
    assert result["unknown_max_weight"] == pytest.approx(0.12)
    x = pd.read_csv(p)
    assert x.weight.sum() == pytest.approx(1)
    assert set(x.symbol) == {"F", "A"}
    assert x.loc[x.kind == "stock", "weight"].iloc[0] == pytest.approx(0.88)


def test_cash_ledger(tmp_path):
    date = "2026-01-05"

    def save(name, **row):
        pd.DataFrame([dict(trade_date=date, **row)]).to_csv(tmp_path / (name + ".csv"), index=False)

    save(
        "cash_ledger", cash=60, cash_before_execution=111, fees=1, dividends=1, other_cash_flow=10, nav=110
    )
    save("daily_portfolio_pnl", nav_open=100, nav_close=110, gross_return=0.01, net_return=0)
    save("holdings", security_code="A", market_value=50, shares=5, close_price=10)
    save(
        "trade_ledger",
        security_code="A",
        side="buy",
        filled_notional=50,
        execution_price=10,
        filled_shares=5,
        commission=1,
        exchange_fee=0,
        tax=0,
        slippage_cost=0,
        impact_cost=0,
        premium_discount_cost=0,
    )
    assert reconcile(tmp_path, tmp_path / "ok")["status"] == "ok"
    save("holdings", security_code="A", market_value=50, shares=5, close_price=None)
    assert reconcile(tmp_path, tmp_path / "bad")["unpriced"] == 1
    save(
        "cash_ledger", cash=62, cash_before_execution=111, fees=1, dividends=1, other_cash_flow=10, nav=110
    )
    result = reconcile(tmp_path, tmp_path / "fee", fee_bps=4)
    assert result["status"] == "fail" and result["max_abs"]["cash_end"] == 2


def test_ex_date(tmp_path):
    dates = pd.date_range("2024-03-01", periods=3)
    p = tmp_path / "d.parquet"
    pd.DataFrame({"ex_date": dates[:2], "cash_div_tax": [0.1, 0.2]}).to_parquet(p)
    values = dividends(p, dates, pd.Series(10, index=dates))
    assert pd.isna(values.iloc[0])
    np.testing.assert_allclose(values.iloc[1:], [0.01, 0.03])


def test_model_comparison_has_no_future_leak():
    a = fixture(days=335)
    s = estimate(a, 75)
    pairs, summary = s.validation
    assert set(summary.model) == {"ewma", "sample", "newey_west", "volatility", "structural", "eigen"}
    assert pairs.sigma.gt(0).all()
    a.loc[a.date == a.date.max(), "r"] += 0.08
    second = estimate(a, 75).validation[0]
    np.testing.assert_allclose(second.sigma, pairs.sigma, atol=1e-12)
    assert not np.allclose(second.realized, pairs.realized)
    stats = evidence(s)
    assert (stats.dropna().q_bh >= stats.dropna().p).all()


def test_qdata_asof_and_units():
    days = pd.date_range("2025-01-01", periods=4)
    x = pd.DataFrame({"symbol": "A", "date": days})
    tables = {
        "stock_daily": x.assign(change_pct=2.0, amount=200.0, turnover_rate=0.01, adjust="none"),
        "stock_valuation": x.assign(market_cap=1e6, pb_ratio=3.0, pe_ttm=5.0, pub_date=days),
        "industry": pd.DataFrame(
            {"symbol": ["A", "A"], "fetch_date": days[[0, 2]], "industry_l1": ["a", "b"]}
        ),
        "fina_indicator": pd.DataFrame(
            {
                "symbol": ["A"],
                "pub_date": [days[1]],
                "report_date": [days[0]],
                "roe": [10.0],
                "netprofit_yoy": [8.0],
            }
        ),
        "index_daily": pd.DataFrame({"index_code": "I", "date": days, "close": [1.0, 2.0, 3.0, 4.0]}),
    }
    q = normalize(tables, "I", 100)
    assert q.industry.tolist() == ["a", "b", "b"]
    assert np.isnan(q.roe.iloc[0]) and q.roe.iloc[1] == 10
    assert q.r.iloc[0] == 0.02 and q.amount.iloc[0] == 0.2 and q.turnover.iloc[0] == 1.0


def test_dividend_spread_is_invariant_to_order():
    from market_risk.market import fractional_spread

    x = np.r_[np.zeros(10), np.arange(1, 11)]
    y = np.arange(20.0)
    assert fractional_spread(x, y) == pytest.approx(14)
    assert fractional_spread(x[::-1], y[::-1]) == pytest.approx(14)
    assert np.isnan(fractional_spread(x * 0, y))


def test_offline_shared_limits_and_unknown_style():
    from tools.overlap import holdings, stress

    x = pd.DataFrame(dict(date="2026-12-21", book=["a", "b"], symbol="X", weight=[0.5, 0.7]))
    out = holdings(x)
    assert out["overlap"].iloc[0].nav_overlap == 0.5
    assert out["exposure"].query("exposure=='unknown'").invested.eq(1).all()
    f = x.assign(side="buy", filled_shares=70, capacity_shares=100, filled_notional=700)
    s = stress(f)["stress"].query("capacity==1 and scale==1")
    assert list(s.breaches) == [0, 1]
    assert s.iloc[1].shortfall == pytest.approx(40 / 140)
    f.loc[0, "side"] = "sell"
    assert len(stress(f)["capacity_groups"]) == 2
    with pytest.raises(ValueError):
        stress(pd.concat([f, f]))
