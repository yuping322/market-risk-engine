import json

import numpy as np
import pandas as pd
import pytest

from market_risk.ops import assemble
from market_risk.receipts import corporate_returns
from tools.fulla import Lake, coverage
from tools.qdata_panel import normalize


def tables(n=5):
    d = pd.bdate_range("2024-01-02", periods=n)
    x = pd.DataFrame({"symbol": "sh.600000", "date": d})
    return {
        "stock_daily": x.assign(change_pct=2.0, amount=2000.0, turnover_rate=0.05, adjust="none"),
        "stock_valuation": x.assign(market_cap=1e8, pb_ratio=1.0, pe_ttm=4.0, pub_date=d, dv_ttm=2.0),
        "industry": x.iloc[:1].rename(columns={"date": "fetch_date"}).assign(industry_l1="BANK"),
        "fina_indicator": x.iloc[:1]
        .rename(columns={"date": "pub_date"})
        .assign(report_date=d[0], roe=1.0, netprofit_yoy=3.0),
        "index_daily": x.assign(index_code="000300.SH", close=4.0),
    }


@pytest.mark.parametrize("source,number", [("fulla", 5.0), ("qdata_tushare", 0.05)])
def test_turnover_contract(source, number):
    t = tables()
    t["stock_daily"]["turnover_rate"] = [0.05, 0.05, np.nan, 0, np.nan]
    t["stock_valuation"]["turnover_ratio"] = [number, number, number, number, np.nan]
    with pytest.raises(ValueError, match="declare"):
        normalize(t, "000300.SH", 100)
    p = normalize(t, "000300.SH", 100, source=source)
    np.testing.assert_allclose(p.turnover, [5.0, 5.0, 0.0, np.nan])
    assert p.turnover_source.tolist() == ["quotes", source, "quotes", "missing"]
    assert p.dividend.eq(0.02).all() and p.amount.eq(2.0).all()
    assert p.symbol.eq("600000.SH").all()
    t["stock_valuation"]["turnover_ratio_unit"] = [
        "fraction",
        "fraction",
        "percentage_points",
        "fraction",
        "fraction",
    ]
    with pytest.raises(ValueError, match="mixed"):
        normalize(t, "000300.SH", 100, source=source)
    del t["industry"]
    with pytest.raises(ValueError, match="missing datasets"):
        normalize(t, "000300.SH", 100)


@pytest.mark.parametrize("n", [433, 508, 509])
def test_windows(n, tmp_path):
    t = tables(n)
    sessions = t["stock_daily"].date.dt.strftime("%Y-%m-%d").tolist()
    lake = Lake.__new__(Lake)
    lake.id, lake.names, lake.created, lake.partitions = "sample", set(t), pd.Timestamp("2026-01-01"), {}
    lake.read = lambda name, *args: t[name]
    lake.panels(sessions, tmp_path, with_index=False)
    m = json.loads((tmp_path / "broad.source.json").read_text())
    assert lake.analysis_days == n - 253
    assert m["short_history"] == (n < 509)
    assert m["missing_long_sessions"] == 509 - n
    assert not lake.short_industry
    t["index_daily"] = t["index_daily"].drop(20)
    with pytest.raises(ValueError, match="coverage"):
        lake.panels(sessions, tmp_path, with_index=False)


def test_isolated_gaps():
    q = normalize(tables(), "000300.SH", 100)
    assert not coverage(q, 3)["short_industry"]
    q.loc[1, "weight"] = 0
    assert coverage(q, 3)["industry_gap_sessions"] == 1
    q.loc[2, "industry"] = pd.NA
    assert coverage(q, 3)["industry_gap_sessions"] == 2


def test_revision_replay_and_incremental(tmp_path):
    a, b, out, latest = [tmp_path / f"{key}.parquet" for key in ("a", "b", "out", "latest")]
    d = pd.bdate_range("2024-12-30", periods=5).strftime("%Y-%m-%d")
    x = pd.DataFrame(
        dict(
            date=d,
            security_id="persistent",
            symbol=["A", "B", "B", "B", "B"],
            r=0.0,
            published_at=d + "T17:00:00+08:00",
            observed_at=d + "T18:00:00+08:00",
        )
    )
    x.to_parquet(a)
    x.iloc[:2].assign(r=0.1, observed_at=[d[0] + "T19:00:00+08:00", d[1] + "T21:00:00+08:00"]).to_parquet(b)
    info = assemble(a, out, b, horizon=2, verify_full=True)
    assert info["changed_sessions"] == [d[0]]
    assert info["affected_sessions"] == list(d[:2])
    daily = pd.read_parquet(out)
    assert daily.symbol.nunique() == 1 and daily.listing_symbol.nunique() == 2
    assert daily.r.tolist() == [0.1, 0.0, 0.0, 0.0, 0.0]
    assemble(a, latest, b, latest=True, verify_full=True)
    replay = pd.read_parquet(latest)
    assert replay.r.tolist() == [0.1, 0.1, 0.0, 0.0, 0.0] and "known_at" not in replay
    assert replay.latest_revision_replay.all()
    assert not assemble(out, tmp_path / "again.parquet", b, verify_full=True)["changed_sessions"]


def test_ex_rights():
    actions = pd.DataFrame(
        dict(previous_raw_close=[10.0], close=[4.5], cash_per_share=[1.0], shares_after_per_before=[2.0])
    )
    assert corporate_returns(actions).iloc[0] == 0
    with pytest.raises(ValueError, match="corporate"):
        corporate_returns(actions.assign(shares_after_per_before=0))


def test_missing_early_weights_leave_contiguous_research_suffix():
    q = normalize(tables(509), "000300.SH", 100)
    q.loc[q.index[:-230], "weight"] = 0
    m = coverage(q, 256)
    assert m["analysis_days"] == 229 and not m["short_industry"] and m["short_history"]
    q.loc[q.index[-181], "weight"] = 0
    assert coverage(q, 256)["short_industry"]


def test_nullable_valuation_turnover():
    t = tables()
    t["stock_valuation"]["turnover_ratio"] = pd.Series([None] * 5, dtype="object")
    q = normalize(t, "000300.SH", 100, source="fulla")
    assert q.turnover.eq(5).all()
    t["stock_daily"].loc[2, "turnover_rate"] = np.nan
    t["stock_valuation"].loc[2, "turnover_ratio"] = "5"
    q = normalize(t, "000300.SH", 100, source="fulla")
    assert q.turnover.eq(5).all()
    assert q.turnover_source.tolist().count("fulla") == 1
