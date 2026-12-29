from pathlib import Path
from datetime import timedelta
import json
import numpy as np
import pandas as pd
import pytest
from examples.generate import fixture, generate
from market_risk.model import fit, features, snapshot, STYLES
from market_risk.market import themes, tails, history, regimes
from market_risk.research import estimate
from market_risk.source import financial
from market_risk.books import portfolios, weights, diagnose, carino
from market_risk.release import run, verify, compare


@pytest.fixture(scope="module")
def data():
    return fixture()


@pytest.fixture(scope="module")
def study(data):
    return estimate(data, 130)


def test_ties_and_zero():
    assert np.isnan(tails(np.ones(30), np.arange(30)))
    assert tails(np.arange(30), np.zeros(30)) == 0
    assert tails(np.arange(30), np.arange(30)) == 27


def test_announcement(tmp_path):
    d = pd.date_range("2024-01-01", periods=4)
    path = tmp_path / "a.parquet"
    pd.DataFrame(
        dict(
            pub_date=d[1:3],
            stat_date=d[:2],
            roe=[1.0, 2.0],
            netprofit_yoy=2,
            assets_yoy=3,
            debt_to_assets=4,
            ocf_to_profit=5,
            assets_turn=6,
        )
    ).to_parquet(path)
    f = financial(path, d)
    assert f.roe.iloc[:2].isna().all()
    assert f.roe.iloc[2:].tolist() == [1.0, 2.0]


def test_future_and_lag(data, study):
    cutoff = data.date.max()
    altered = data.copy()
    altered.loc[altered.date == cutoff, "r"] += 0.03
    b = features(altered)
    day = study.recent[-2].day
    pd.testing.assert_frame_equal(snapshot(day, b.loc[day]).B, study.recent[-2].B)
    prev = study.recent[-2]
    after, u, _ = fit(prev, b.loc[cutoff])
    delta = after - study.factors.iloc[-1]
    assert delta.country == pytest.approx(0.03)
    np.testing.assert_allclose(delta.drop("country"), 0, atol=1e-12)
    np.testing.assert_allclose(u, study.residuals.iloc[-1], atol=1e-12)


def test_invalid_data(data):
    with pytest.raises(ValueError):
        features(pd.concat([data, data.head(1)]))
    with pytest.raises(ValueError):
        features(data.assign(weight=-1))
    with pytest.raises(ValueError):
        estimate(data, 200)


def test_constraint(study):
    s = study.recent[-2]
    B = s.B
    sw = B.filter(like="sw_")
    shares = s.x.cap @ sw / s.x.cap.sum()
    r = study.factors.iloc[-1]
    assert abs(shares @ r[shares.index]) < 1e-12
    assert len(STYLES) == 10
    assert abs(B["size"] @ B.non_linear_size) < 1e-10
    np.testing.assert_allclose(B @ r + study.residuals.iloc[-1], study.returns.iloc[-1], atol=1e-12)


def test_covariance_and_contributions(study):
    s = study.recent[-1]
    F, D, count = study.risk
    assert count == 130 and np.linalg.eigvalsh(F).min() >= -1e-12 and D.min() > 0
    full = s.B.to_numpy() @ F.to_numpy() @ s.B.to_numpy().T + np.diag(D)
    w = list(weights(s).values())[0]
    h = w - s.x.benchmark
    info, sec = diagnose(s, w, F, D, {"drop": {"beta": -0.01}}, 1e7)
    assert info["daily_tracking_error"] ** 2 == pytest.approx(h @ full @ h)
    assert sec.active_var_contribution.sum() == pytest.approx(h @ full @ h)
    assert info["stress"]["drop"]["active"] == pytest.approx(-0.01 * info["active_exposure"]["beta"])
    assert diagnose(s, s.x.benchmark, F, D, {}, 1e7)[0]["daily_tracking_error"] == 0
    with pytest.raises(ValueError):
        diagnose(s, w[::-1], F, D, {}, 1e7)
    with pytest.raises(ValueError):
        diagnose(s, w, F, D, {"oops": {"nonsense": 0.01}}, 1e7)


def test_books_and_link(study):
    account, _ = portfolios(study)
    for v in account["books"].values():
        assert len(v["realized"]) == 20
        for d in v["realized"] + [v["linked"]]:
            assert sum(d["effects"].values()) == pytest.approx(d["portfolio"] - d["benchmark"], abs=1e-12)
    assert carino([dict(portfolio=0.1, benchmark=0.1, effects={"a": 0})])["active"] == 0
    assert 0 <= account["overlaps"][0]["overlap"] <= 1


def test_bad_positions(study):
    s = study.recent[-1]
    x = pd.DataFrame([dict(book="a", date=s.day, symbol="missing", weight=1.0)])
    with pytest.raises(ValueError):
        weights(s, x)
    with pytest.raises(ValueError):
        weights(s, x.assign(symbol=s.x.index[0], weight=0.3))
    with pytest.raises(ValueError):
        weights(s, x.assign(date=s.day - timedelta(days=2)))


def test_regime_history(study):
    x = study.daily
    a = regimes(x.iloc[:-10])
    pd.testing.assert_series_equal(a.state, x.state.iloc[:-10])
    assert all(pd.Timestamp(r["date"]) <= x.index[-6] for r in history(x)["similar_sessions"])
    assert len(study.calibration) == 70
    assert study.calibration.date.min() == x.index[60]


def test_dated_theme(study):
    r = study.returns
    x = pd.DataFrame([dict(date=r.index[-2], symbol=r.columns[0], theme="a")])
    assert themes(x, r).iloc[0].ret == pytest.approx(r.iloc[-1, 0])
    with pytest.raises(ValueError):
        themes(pd.concat([x, x]), r)


def test_cli_publish(tmp_path):
    f = tmp_path / "tmp"
    generate(f)
    panel = f / "panel.parquet"
    date = str(pd.read_parquet(panel).date.max().date())
    out = tmp_path / "result"
    result = run(panel, out, date, 70, f / "positions.csv", f / "theme.csv", Path("examples/shocks.json"))
    assert result["status"] == "ok"
    assert verify(out)["run_id"] == result["run_id"]
    assert compare(out, out)["changed"] == []
    assert "sample" in (out / "report.html").read_text()
    model = json.loads((out / "risk_model.json").read_text())
    assert model["factor_categories"].count("style") == 10
    assert len(model["specific_variance"]) == 80
    assert (
        json.loads((out / "portfolio_diagnostics.json").read_text())["books"]["example"]["linked"][
            "sessions"
        ]
        == 20
    )
    with pytest.raises(FileExistsError):
        run(panel, out, date)
    (out / "styles.csv").write_text("tamper")
    with pytest.raises(ValueError):
        verify(out)


def test_degraded_and_late(data, tmp_path):
    panel = tmp_path / "d.parquet"
    out = tmp_path / "early"
    data.to_parquet(panel)
    date = str(data.date.max().date())
    r = run(panel, out, date, 12)
    assert r["status"] == "partial" and not (out / "risk_model.json").exists()
    assert (out / "market_snapshot.json").is_file()
    data.assign(known_at="2030-01-01T00:00:00+08:00").to_parquet(panel)
    with pytest.raises(ValueError, match="late"):
        run(panel, tmp_path / "bad", date, 12)


def test_correlation(study):
    from market_risk.market import indicators

    m = indicators(study)
    assert len(m) == 6
    r = study.returns.tail(20).corr()
    expected = r.values[np.triu_indices_from(r, k=1)].mean()
    assert m["correlation"]["value"] == pytest.approx(expected)


def test_market_independent_when_portfolio_rejected(tmp_path, data):
    f = tmp_path / "d.parquet"
    data.to_parquet(f)
    p = tmp_path / "p.csv"
    date = str(data.date.max().date())
    p.write_text(f"book,date,symbol,weight\nabc,{date},UNKNOWN,1\n")
    a = tmp_path / "partial"
    result = run(f, a, date, 60, p)
    assert result["status"] == "partial"
    assert (a / "risk_model.json").exists() and (a / "market_snapshot.json").exists()
    assert not (a / "portfolio_diagnostics.json").exists()


def test_truncated_run(data, tmp_path):
    last = data.date.max()
    earlier = sorted(data.date.unique())[-2]
    panel = tmp_path / "data.parquet"
    data.to_parquet(panel)
    date = str(pd.Timestamp(earlier).date())
    a = tmp_path / "a"
    b = tmp_path / "b"
    run(panel, a, date, 15, market_only=True)
    changed = data.copy()
    changed.loc[changed.date == last, "r"] = 0.4
    changed.to_parquet(panel)
    run(panel, b, date, 15, market_only=True)
    for item in ["styles.csv", "factor_returns.csv", "residuals.csv", "exposures.csv", "market.csv"]:
        assert (a / item).read_bytes() == (b / item).read_bytes()


def test_tilt_direction(study):
    s = study.recent[-1]
    low, small = weights(s).values()
    assert (low - s.x.benchmark) @ s.B.beta < 0
    assert (small - s.x.benchmark) @ s.B["size"] < 0
    assert (small - s.x.benchmark) @ s.B.momentum > 0


def test_structure_cannot_hide_pressure():
    from market_risk.market import axes

    f = pd.DataFrame(
        dict(
            state=["平静", "抱团上行"],
            benchmark=[-0.0485, -0.018],
            breadth=[0.06, 0.24],
            turnover=[1.0, 1.0],
            coverage=1.0,
            realized_weight=1.0,
            vol20=0.01,
            flow_n=100,
            limit_n=100,
            rotation="混合",
        )
    )
    out = axes(f)
    assert out.state.equals(f.state)
    assert list(out.pressure) == ["显著承压", "承压"]
    assert out.direction.eq("下跌").all()
    assert out.liquidity.eq("未知").all()


def test_calibration_matches_and_no_future():
    from market_risk.validation import diagnostics

    d = pd.date_range("2024-01-01", periods=22)
    x = pd.DataFrame(
        dict(
            benchmark=[0.01, -0.01] * 10 + [-0.05, 0.02],
            realized_weight=[1.0] * 20 + [0.97, 1.0],
            calibration_reason=["warmup"] * 20 + ["incomplete_weight", "included"],
        ),
        index=d,
    )
    pairs = pd.DataFrame(
        [
            dict(date=d[-1], book=k, model="ewma", sigma=0.01, realized=0.02)
            for k in ("benchmark", "small", "low_beta")
        ]
    )
    a, c = diagnostics(x, pairs)
    assert c["extreme_days"] == 1 and c["extreme_included"] == 0
    assert a.missing_weight.iloc[-2] == pytest.approx(0.03)
    assert a.trailing20.iloc[-1] == pytest.approx(x.benchmark.iloc[1:-1].std())
    assert c["common_day_scores"]["small"]["n"] == 1
    assert not diagnostics(x, pairs.iloc[:2])[0].common_day.any()
