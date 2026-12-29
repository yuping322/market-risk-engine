import json

import numpy as np
import pandas as pd
import pytest

from market_risk.universes import build_universe


@pytest.fixture
def inputs(tmp_path):
    days = pd.bdate_range("2026-01-05", periods=4)
    panel = pd.DataFrame(
        {
            "date": days.repeat(3),
            "symbol": ["a", "b", "c"] * 4,
            "r": [0, 0, 0, 0.10, 0, 0.02, 0.05, 0.01, -0.1, 0.02, 0, 0.01],
            "weight": 1 / 3,
        }
    )
    weights = pd.DataFrame(
        {"date": days[[0, 0, 2, 2]], "symbol": ["a", "b", "b", "c"], "weight": [0.5, 0.5, 0.3, 0.7]}
    )
    bench = pd.DataFrame({"date": days, "market": [0, 0.049, 0.02, 0.007]})
    for frame in [weights, bench]:
        frame["known_at"] = frame.date.dt.strftime("%Y-%m-%dT18:00:00+08:00")
        frame["index_code"] = "000300.SH"
    panel.to_parquet(tmp_path / "full.parquet")
    weights.to_csv(tmp_path / "weights.csv", index=False)
    bench.to_csv(tmp_path / "index.csv", index=False)
    return dict(
        panel=tmp_path / "full.parquet",
        weights=tmp_path / "weights.csv",
        benchmark=tmp_path / "index.csv",
        output=tmp_path / "selected.parquet",
        index="000300.SH",
    )


def test_tracking_and_rebalance(inputs):
    result = build_universe(**inputs)
    assert result["status"] == "ok"
    rows = json.loads(inputs["output"].with_suffix(".tracking.json").read_text())["sessions_detail"]
    assert rows[0]["tracking_gap"] is None
    assert rows[1]["tracking_gap"] == pytest.approx(0.001)
    assert rows[1]["drift"] == pytest.approx(0.55 / 1.05 - 0.5)
    assert rows[2]["reconstructed"] == pytest.approx((0.55 * 0.05 + 0.5 * 0.01) / 1.05)
    assert rows[2]["added"] == rows[2]["removed"] == 1
    assert rows[3]["tracking_gap"] == pytest.approx(0)
    out = pd.read_parquet(inputs["output"])
    assert len(out) == 12
    np.testing.assert_allclose(out.groupby("date").weight.sum(), 1)
    np.testing.assert_allclose(out[out.symbol == "a"].weight, [0.5, 0.55 / 1.05, 0, 0])
    assert out.known_at.dt.tz_convert("Asia/Shanghai").dt.hour.eq(20).all()
    with pytest.raises(FileExistsError):
        build_universe(**inputs)


def test_observed_only(inputs):
    panel = pd.read_parquet(inputs["panel"])
    panel["known_at"] = panel.date.dt.strftime("%Y-%m-%dT17:00:00+08:00")
    panel.loc[6, "r"] = np.nan
    panel.to_parquet(inputs["panel"])
    s = build_universe(**inputs)
    assert s["status"] == "partial" and s["evaluated"] == 2
    assert s["minimum_coverage"] == pytest.approx(0.5 / 1.05)
    assert not s["simulated_panel_clock"]
    assert pd.read_parquet(inputs["output"]).known_at.dt.tz_convert("Asia/Shanghai").dt.hour.eq(18).all()


@pytest.mark.parametrize(
    "key,field,value",
    [
        ("weights", "weight", 50),
        ("weights", "weight", 0.4),
        ("weights", "symbol", "b"),
        ("weights", "symbol", "unknown"),
        ("weights", "known_at", "2026-01-05T21:00:00+08:00"),
        ("benchmark", "market", 1.2),
        ("benchmark", "market_unit", "percentage_points"),
        ("benchmark", "known_at", "2026-01-05T14:00:00+08:00"),
        ("benchmark", "known_at", "2026-01-05T16:00:00"),
        ("benchmark", "date", "2026-01-06"),
        ("benchmark", "index_code", "000905.SH"),
    ],
)
def test_reject(inputs, key, field, value):
    x = pd.read_csv(inputs[key])
    x.loc[0, field] = value
    x.to_csv(inputs[key], index=False)
    with pytest.raises(ValueError):
        build_universe(**inputs)
    assert not inputs["output"].exists()


def test_missing_without_snapshot(inputs):
    x = pd.read_parquet(inputs["panel"])
    x.loc[3, "r"] = np.nan
    x.to_parquet(inputs["panel"])
    with pytest.raises(ValueError, match="drift"):
        build_universe(**inputs)


@pytest.mark.parametrize("case", ["expired", "future", "replay"])
def test_expired_or_unavailable_inputs(inputs, case):
    panel = pd.read_parquet(inputs["panel"])
    if case == "expired":
        day = pd.Timestamp("2026-03-30")
        panel.loc[panel.date == panel.date.max(), "date"] = day
        index = pd.read_csv(inputs["benchmark"])
        index.loc[3, "date"] = "2026-03-30"
        index.loc[3, "known_at"] = "2026-03-30T20:00:00+08:00"
        index.to_csv(inputs["benchmark"], index=False)
    elif case == "future":
        panel["known_at"] = panel.date.dt.strftime("%Y-%m-%dT17:00:00+08:00")
        panel["observed_at"] = panel.date.dt.strftime("%Y-%m-%dT21:00:00+08:00")
    else:
        panel["latest_revision_replay"] = True
    panel.to_parquet(inputs["panel"])
    with pytest.raises(ValueError):
        build_universe(**inputs)
