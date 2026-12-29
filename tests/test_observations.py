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
    assert len(keys) == 9
    assert not any("2019" in k or "other" in k for k in keys)
    lake.doc["partitions"][0]["path"] = "../other"
    with pytest.raises(ValueError, match="path"):
        lake.prefetch("2025-01-01", "2024-01-01", "2026-01-01", True)
    assert cloud.category(ValueError("sensitive")) == "other"
