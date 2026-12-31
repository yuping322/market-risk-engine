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


def test_repaired_intervals_and_whole_days():
    t = tables(8)
    d = t["index_daily"].date
    t["industry"]["fetch_date"] = d.iloc[6]
    t["history_industry"] = pd.DataFrame(
        dict(symbol="600000.SH", industry_l1=["OLD", "NEW"], in_date=[d[0], d[5]], out_date=[d[3], pd.NaT])
    )
    t["history_range"] = d[2], d[6]
    t["history_valuation"] = t["stock_valuation"].iloc[2:7].assign(market_cap=2e8)
    t["stock_valuation"].loc[0:3, "pub_date"] = pd.NaT
    q = normalize(t, "000300.SH", 100, source="fulla")
    assert q.industry.fillna("-").tolist() == ["-", "OLD", "OLD", "-", "NEW", "BANK", "BANK"]
    assert q.weight.tolist() == [0, 1, 1, 1, 1, 1, 1]
    assert q.cap.iloc[1] == 2e8 and q.cap.iloc[-1] == 1e8
    assert q.attrs["repaired"]["reconstructed_industry_rows"] == 3
    assert len(q.attrs["repaired"]["reconstructed_valuation_days"]) == 5
    t["stock_valuation"] = pd.concat(
        [
            t["stock_valuation"],
            pd.DataFrame(
                dict(symbol=[f"{i:06}.SZ" for i in range(4000)], date=d[4], pub_date=d[4], market_cap=1e7)
            ),
        ]
    )
    assert normalize(t, "000300.SH", 100, source="fulla").cap.iloc[3] == 1e8


@pytest.mark.parametrize("unit,value", [("percentage_points", 5.0), ("ratio", 0.05)])
def test_history_pin_fails_closed(tmp_path, unit, value):
    from market_risk_client import Store, sha
    from tools.revisions import pin, load_history, SOURCES

    store = Store(tmp_path)
    assert pin(store) is None
    sid = "snap_20250101000000_abcdef0123"
    root = tmp_path / "history" / "releases" / sid
    stamp = "2025-01-02T00:00:00+00:00"
    day = "2025-01-01"
    meta = dict(
        schema="fulla-history/1",
        membership="inclusive",
        cap_unit="CNY",
        turnover_unit=unit,
        first=day,
        through=day,
        sessions=1,
        historical_reconstruction=True,
        observed_at=stamp,
        minimum_members=4000,
        minimum_valuations=4000,
        sha256={},
    )
    parts = []
    for name, source in SOURCES.items():
        tmp = tmp_path / "file"
        frame = pd.DataFrame(dict(symbol=[f"{i:06}.SZ" for i in range(4000)]))
        if name == "industry":
            frame = frame.assign(industry_l1="TEST", in_date=pd.Timestamp(day), out_date=pd.NaT)
        else:
            frame = frame.assign(
                date=pd.Timestamp(day), pub_date=pd.Timestamp(day), market_cap=1e6, turnover_ratio=value
            )
        frame.to_parquet(tmp, index=False)
        checksum = sha(tmp)
        version = "v_" + checksum[:24]
        base = f"canonical/dataset={name}/partition=all/version={version}"
        folder = root / base
        folder.mkdir(parents=True)
        tmp.rename(folder / "data.parquet")
        (folder / "_COMMITTED").write_text(checksum)
        part = dict(dataset=name, partition_value="all", version_id=version, path=base)
        parts.append(part)
        meta["sha256"][name] = checksum
        (folder / "provenance.json").write_text(
            json.dumps(
                dict(
                    part,
                    source=source,
                    source_ids=[source],
                    checksum=checksum,
                    observed_at=stamp,
                    historical_reconstruction=True,
                    contract_version="1.0.0",
                )
            )
        )
    file = root / "manifest.json"
    file.write_text(
        json.dumps(
            dict(snapshot_id=sid, status="COMMITTED", partitions=parts, metadata=meta, created_at=stamp)
        )
    )
    (tmp_path / "history" / "CURRENT.json").write_text(json.dumps(dict(id=sid, sha256=sha(file))))
    revision = pin(store)
    loaded = load_history(store, revision, day, day)
    assert len(loaded["history_industry"]) == 4000
    assert loaded["history_valuation"].turnover_ratio.eq(5.0).all()
    assert revision["metadata"]["turnover_unit"] == unit
    manifest = json.loads(file.read_text())
    manifest["metadata"]["turnover_unit"] = "unknown"
    file.write_text(json.dumps(manifest))
    (tmp_path / "history" / "CURRENT.json").write_text(json.dumps(dict(id=sid, sha256=sha(file))))
    with pytest.raises(ValueError, match="incompatible"):
        pin(store)
    (folder / "data.parquet").write_bytes(b"wrong")
    with pytest.raises(ValueError, match="digest"):
        load_history(store, revision, day, day)
    file.write_text("{}")
    with pytest.raises(ValueError, match="digest"):
        pin(store)


def test_main_lake_backdated_rows_are_not_observation_receipts():
    t = tables(8)
    d = t["stock_daily"].date
    t["industry"] = pd.DataFrame(
        dict(
            symbol="600000.SH",
            fetch_date=[d[0], d[2], d[5]],
            industry_l1=["LEGACY", "RETIRED", "ACTIVE"],
            in_date=[pd.NaT, d[2], d[6]],
            out_date=[pd.NaT, d[3], d[6]],
            is_new=[None, "N", "Y"],
        )
    )
    original = normalize(t, "000300.SH", 100, source="fulla")
    assert original.industry.fillna("-").tolist() == ["LEGACY", "-", "-", "-", "-", "ACTIVE", "-"]
    t["history_industry"] = t["industry"].iloc[1:2][["symbol", "industry_l1", "in_date", "out_date"]]
    t["history_range"] = d[0], d[7]
    t["history_valuation"] = t["stock_valuation"]
    q = normalize(t, "000300.SH", 100, source="fulla")
    assert q.industry.fillna("-").tolist() == ["LEGACY", "RETIRED", "RETIRED", "-", "-", "ACTIVE", "-"]
    assert "out_date" not in q and q.attrs["repaired"]["reconstructed_industry_rows"] == 2


def test_fulla_mixed_writer_versions_scale_fallback_only():
    from tools.fulla import FIELDS

    assert "_unit_version" in FIELDS["stock_valuation"].split()
    t = tables()
    t["stock_daily"]["turnover_rate"] = [0.05, np.nan, np.nan, 0.0, np.nan]
    v = t["stock_valuation"]
    tag = "shares-cny-ratio-v1"
    v["_unit_version"] = [None, None, tag, tag, tag]
    v["turnover_ratio"] = [5, 5, 0.05, 0.07, np.nan]
    for _ in range(2):
        result = normalize(t, "000300.SH", 100, source="fulla")
        np.testing.assert_allclose(result.turnover, [np.nan, 5, 0, np.nan])
        assert result.turnover_source.tolist() == ["missing", "fulla", "quotes", "missing"]
    assert v.turnover_ratio.iloc[2] == 0.05
    v.loc[2, "_unit_version"] = "future-unit"
    with pytest.raises(ValueError, match="unit"):
        normalize(t, "000300.SH", 100, source="fulla")
    v.loc[2, "_unit_version"] = tag
    v["turnover_ratio_unit"] = "percentage_points"
    with pytest.raises(ValueError, match="unit"):
        normalize(t, "000300.SH", 100, source="fulla")


def test_fulla_unverified_turnover_is_not_a_legacy_partition():
    t = tables()
    t["stock_daily"]["turnover_rate"] = np.nan
    v = t["stock_valuation"]
    v["turnover_ratio"] = 5.0
    # The old schema has a specified unit. A null row tag in the new
    # schema instead means that the backfill could not verify its unit.
    assert normalize(t, "000300.SH", 100, source="fulla").turnover.eq(5.0).all()
    v["_unit_version"] = pd.NA
    result = normalize(t, "000300.SH", 100, source="fulla")
    assert result.turnover.isna().all()
    assert result.cap.eq(1e8).all()
