from datetime import datetime, timezone
import hashlib
import json
from types import SimpleNamespace

import pandas as pd
import pytest

from market_risk_client import Store, sha
from tools.revision_check import read_archive, attach_membership, check_tables, reconcile, TZ
from tools.revisions import SOURCES
from tools.fulla import Lake


def sample(n=2):
    days = pd.date_range("2025-06-02", periods=3)
    symbols = pd.Series([f"{i:06d}.SZ" for i in range(n)])
    v = pd.DataFrame({"symbol": symbols.repeat(3).to_numpy(), "date": list(days) * n})
    v = v.assign(
        market_cap=50000.0, pub_date=v.date, pb_ratio=1.0, pe_ttm=11.0, dv_ttm=0.0, turnover_ratio=1.0
    )
    now = datetime.now(timezone.utc)
    s = pd.DataFrame(
        {
            "symbol": symbols,
            "industry_l1": "bank",
            "source": "SW",
            "in_date": days[0],
            "out_date": pd.NaT,
            "fetch_date": pd.Timestamp(now.astimezone(TZ).date()),
        }
    )
    meta = dict(
        schema="fulla-history/1",
        historical_reconstruction=True,
        cap_unit="CNY",
        turnover_unit="percentage_points",
        membership="inclusive",
        minimum_members=n,
        minimum_valuations=n,
        sessions=3,
        first="2025-06-02",
        through="2025-06-04",
        observed_at=now.isoformat(),
        sha256={},
    )
    return days, {"industry": s, "stock_valuation": v}, meta


def test_pinned_archive(tmp_path):
    days, tables, meta = sample(4000)
    sid = "snap_20260101000000_123456abcd"
    root = tmp_path / "history/releases" / sid
    parts = []
    for name, frame in tables.items():
        f = tmp_path / "stage.parquet"
        for col in {"date", "pub_date", "fetch_date", "in_date"} & set(frame):
            frame[col] = frame[col].astype("datetime64[us]")
        frame.to_parquet(f)
        digest = sha(f)
        version = "v_" + digest[:24]
        path = f"canonical/dataset={name}/partition=all/version={version}"
        d = root / path
        d.mkdir(parents=True)
        f.rename(d / "data.parquet")
        meta["sha256"][name] = digest
        p = dict(dataset=name, partition_value="all", version_id=version, path=path)
        parts.append(p)
        (d / "_COMMITTED").write_text(digest)
        (d / "provenance.json").write_text(
            json.dumps(
                dict(
                    **p,
                    checksum=digest,
                    source=SOURCES[name],
                    source_ids=[SOURCES[name]],
                    historical_reconstruction=True,
                    observed_at=meta["observed_at"],
                    contract_version="1.0.0",
                )
            )
        )
    raw = json.dumps(
        dict(
            snapshot_id=sid,
            status="COMMITTED",
            metadata=meta,
            partitions=parts,
            created_at=meta["observed_at"],
        )
    ).encode()
    (root / "manifest.json").write_bytes(raw)
    pointer = dict(id=sid, sha256=hashlib.sha256(raw).hexdigest())
    store = Store(tmp_path)
    (tmp_path / "history/CURRENT.json").write_text(json.dumps(pointer))
    assert read_archive(store)[0] == pointer
    _, m, frames = read_archive(store)
    assert check_tables(m, frames, days).members.tolist() == [4000] * 3
    (d / "data.parquet").write_bytes(b"broken")
    with pytest.raises(ValueError, match="digest"):
        read_archive(store)
    (d / "_COMMITTED").write_text("bad")
    with pytest.raises(ValueError, match="inconsistent history"):
        read_archive(store)


def test_interval_gaps_and_bad_inputs():
    days, t, meta = sample()
    s = t["industry"].iloc[:1].copy()
    s["out_date"] = days[0]
    spans = pd.concat([s, s.assign(industry_l1="new", in_date=days[2], out_date=pd.NaT)])
    panel = attach_membership(t["stock_valuation"].iloc[:3], spans)
    assert panel.industry_l1.fillna("-").tolist() == ["bank", "-", "new"]
    with pytest.raises(ValueError, match="intervals"):
        check_tables(meta, dict(t, industry=pd.concat([t["industry"], s])), days, 2)
    with pytest.raises(ValueError, match="calendar"):
        check_tables(meta, dict(t, stock_valuation=pd.concat([t["stock_valuation"]] * 2)), days, 2)
    with pytest.raises(ValueError, match="coverage"):
        check_tables(meta, t, days, 3)
    with pytest.raises(ValueError, match="calendar"):
        check_tables(meta, t, days[[0, 2]], 2)


def test_reconcile_missing_index_weight_and_undated_original():
    days, t, meta = sample(4000)
    v = t["stock_valuation"]
    base = dict(
        stock_daily=v.assign(adjust="none"),
        stock_valuation=v.assign(pub_date=pd.NaT),
        index_weight=pd.DataFrame(
            {
                "date": days[0],
                "symbol": ["SZ.000000", "SZ.999999"],
                "weight": [85.0, 15.0],
                "index_code": "000852.SH",
            }
        ),
    )
    lake = SimpleNamespace(read=lambda name, *args: base[name])
    audit = reconcile(lake, meta, t, list(days.strftime("%Y-%m-%d")))
    assert audit.base_undated.eq(4000).all() and audit.base_eligible.eq(0).all()
    assert audit.agreed.eq(4000).all() and audit.broad_industry_weight.eq(1).all()
    assert audit.index_industry_weight.eq(0.85).all() and not audit.covered.any()


def test_explicit_base_does_not_follow_current(tmp_path):
    sid = "snap_20251230000000_0123456789"
    folder = tmp_path / "snapshots"
    folder.mkdir()
    (folder / "CURRENT").write_text("not-the-pinned-snapshot")
    (folder / (sid + ".json")).write_text(
        json.dumps(
            dict(status="COMMITTED", snapshot_id=sid, created_at="2025-12-30T00:00:00Z", partitions=[])
        )
    )
    assert Lake(tmp_path, tmp_path, snapshot=sid).id == sid
