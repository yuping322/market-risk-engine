import json
from datetime import timedelta
from pathlib import Path

import pytest
from examples.generate import fixture
from market_risk_client import Store
from tools import cloud, fulla


def test_observation_only(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    data = fixture()
    data["industry"] = None
    data.to_parquet("panel.parquet")

    class Lake:
        def confirm(self, day, now):
            assert day == "2024-06-28"

        def __init__(self, root, cache):
            self.store = Store(root, cache)
            self.id = "test"
            self.short_industry = True

        def calendar(self, now):
            return ["2024-06-28"], str(now.date() + timedelta(days=1))

        def panels(self, sessions, folder):
            return {u: ("panel.parquet", "") for u in ("broad", "csi1000")}

    monkeypatch.setattr(fulla, "Lake", Lake)
    Path("cfg").touch()
    for k, v in dict(
        MODE="daily",
        LAKE="source",
        OUTPUT="mirror",
        RCLONE_CONFIG="cfg",
        GITHUB_RUN_ID="123",
        GITHUB_RUN_ATTEMPT="1",
        GITHUB_SHA="demo",
        PREVIEW="true",
    ).items():
        monkeypatch.setenv(k, v)
    assert cloud.main() == "preview_observation_only"
    assert not Path("mirror").exists()
    monkeypatch.setenv("PREVIEW", "false")
    assert cloud.main() == "verified_observation_only"
    result = json.loads(next(Path("mirror").rglob("market.json")).read_text())
    assert result["status"] == "partial"
    assert set(result["universes"]) == {"broad", "csi1000"}
    for item in result["universes"].values():
        assert item["direction"] in {"下跌", "持平", "上涨"}
        assert item["pressure"] in {"显著承压", "承压", "未触发"}
        assert item["realized_weight"] == pytest.approx(1.0)
        assert item["vol20"] > 0
        assert "state" not in item and "risk_model" not in item
        assert item["low_minus_high_beta"]["1"] == -item["spreads"]["beta"]["1"]
    assert not list(Path("mirror").rglob("CURRENT.json"))
    assert not list(Path("mirror").rglob("risk_model.json"))
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "2")
    data[data.date < data.date.max()].to_parquet("panel.parquet")
    with pytest.raises(ValueError):
        cloud.main()
    assert len(list(Path("mirror").rglob("market.json"))) == 1


def test_batched_paths(tmp_path, monkeypatch):
    lake = fulla.Lake.__new__(fulla.Lake)
    lake.store = Store("gdrive:sample", tmp_path)
    version = "v_" + "1" * 24

    def partition(dataset, year):
        return dict(
            dataset=dataset,
            partition_value=year,
            version_id=version,
            path=f"canonical/dataset={dataset}/partition={year}/version={version}",
        )

    lake.doc = dict(
        partitions=[
            partition("stock_daily", "2025"),
            partition("stock_daily", "2019"),
            partition("index_weight", "2024"),
            partition("industry", "all"),
            partition("other", "all"),
        ]
    )
    keys = []

    def copy(cmd, **kwargs):
        keys.extend(Path(cmd[cmd.index("--files-from-raw") + 1]).read_text().splitlines())

    monkeypatch.setattr(fulla.subprocess, "run", copy)
    lake.prefetch("2025-01-01", "2024-01-01", "2026-01-01", True)
    assert len(keys) == 12
    assert not any("2019" in k or "other" in k for k in keys)
    lake.doc["partitions"][0]["path"] = "../other"
    with pytest.raises(ValueError, match="path"):
        lake.prefetch("2025-01-01", "2024-01-01", "2026-01-01", True)
    assert cloud.category(ValueError("sensitive")) == "other"


def test_old_fulla_writer_sources(tmp_path):
    import pandas as pd
    from market_risk_client import sha

    fields = pd.DataFrame(dict(field=["symbol", "date"], state="UNKNOWN_LEGACY", source_id="fulla.parquet"))
    for bad in [
        fields.iloc[:1],
        fields.assign(source_id=["fulla.parquet", "x"]),
        fields.assign(source_id=None),
        fields.assign(field="date"),
        fields.assign(state="other"),
    ]:
        with pytest.raises(ValueError):
            fulla.legacy_fields(bad.to_parquet(index=False), ["symbol", "date"])
    quotes = tmp_path / "quotes.parquet"
    pd.DataFrame({"symbol": ["TEST"], "date": ["2025-01-02"]}).to_parquet(quotes, index=False)
    checksum = sha(quotes)
    version = "v_" + checksum[:24]
    base = "canonical/dataset=stock_daily/partition=2025/version=" + version
    folder = tmp_path / base
    folder.mkdir(parents=True)
    quotes.rename(folder / "data.parquet")
    (folder / "_COMMITTED").write_text(checksum)
    part = dict(dataset="stock_daily", partition_value="2025", version_id=version, path=base)
    prov = dict(
        part,
        source="fulla.parquet",
        contract_version="1.0.0",
        checksum=checksum,
        provenance_state="UNKNOWN_LEGACY",
    )
    meta = folder / "provenance.json"
    meta.write_text(json.dumps(prov))
    lake = fulla.Lake.__new__(fulla.Lake)
    lake.store = Store(tmp_path)
    lake.partitions = {}
    lake.doc = dict(metadata=dict(source="FullA"), partitions=[part])
    with pytest.raises(FileNotFoundError):
        lake.read("stock_daily")
    fields.to_parquet(folder / "field_state.parquet", index=False)
    assert len(lake.read("stock_daily")) == 1
    assert "field_state_sha256" in lake.partitions["stock_daily/2025"]
    for ids in [None, [], ["fulla.parquet", "other"]]:
        meta.write_text(json.dumps(dict(prov, source_ids=ids)))
        with pytest.raises(ValueError, match="mixed"):
            lake.read("stock_daily")


def test_observation_separates_missing_cap_from_index():
    import pandas as pd
    import numpy as np
    from tools.coverage import observation_inputs

    axis = pd.bdate_range("2024-01-01", periods=273)
    f = pd.DataFrame(
        dict(date=np.repeat(axis, 4000), weight=1 / 4000, r=0.01, cap=10.0, pb=2.0, pe_ttm=3.0)
    )
    q, basis = observation_inputs(f, "broad", dict(valuation_gaps=[str(axis[0].date())]))
    assert basis == "市值加权" and q.weight.iloc[0] == 0 and q.weight.iloc[-1] == 1 / 4000
    f.loc[f.index[-1], "weight"] = 0.001
    for key in ("broad", "csi1000"):
        q, basis = observation_inputs(f, key, dict(valuation_gaps=[str(axis[-1].date())]))
        assert q.cap.iloc[-4000:].isna().all() and q.pb.iloc[-4000:].isna().all()
        if key == "broad":
            assert "等权" in basis and q.weight.nunique() == 1
        else:
            assert "成分" in basis and q.weight.iloc[-1] == 0.001
    with pytest.raises(ValueError, match="price window"):
        observation_inputs(f.iloc[:-1], "broad", dict(valuation_gaps=[str(axis[-1].date())]))
