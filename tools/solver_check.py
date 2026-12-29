"""Isolated numerical acceptance test, with synthetic alpha. No publishing or trading."""

import json
import sys
from pathlib import Path
import numpy as np
from fpe.core.contracts import DecisionLevel
from fpe.core.policy import StockTargetSolverPolicy, StockTargetPolicy
from fpe.live.providers.risk_factor import load_risk_model
from fpe.live.solver import StockTargetProblemData, solve_stock_target


def probe(path):
    model = load_risk_model(path)
    B = np.asarray(model.exposures)
    cat = np.array(model.factor_categories)
    styles = B[:, cat == "style"]
    sectors = B[:, cat == "industry"].T
    w = np.asarray(model.extensions["benchmark_weights"])
    if len(w) != len(B) or not np.isclose(w.sum(), 1) or not len(sectors) or styles.shape[1] != 10:
        raise ValueError("missing categories or weights")
    n = len(w)
    zero = np.zeros(n)
    one = np.ones(n)
    allowed = one.astype(bool)
    policy = StockTargetPolicy(
        schema_version="stock_target_policy/1.0",
        decision_level=DecisionLevel.STOCK_TARGET,
        decision_horizon_days=1,
        risk_aversion=1.0,
        uncertainty_penalty=1.0,
        turnover_penalty=0.0,
        correlation_inflation=1.0,
        min_cash=0.0,
        default_max_position_weight=0.10,
        horizon_merge_mode="single",
        solver=StockTargetSolverPolicy(backend="CLARABEL", max_iterations=200, eps_abs=1e-8, eps_rel=1e-8),
    )
    data = StockTargetProblemData(
        symbols=model.symbols,
        alpha=0.001 * (1 + styles[:, 0]),
        composite_variance=zero,
        current=w,
        sellable=w,
        caps=one * 0.10,
        buy_allowed=allowed,
        sell_allowed=allowed,
        participation_cap=one,
        exposures=B,
        factor_covariance=np.asarray(model.factor_covariance),
        specific_variance=np.asarray(model.specific_variance),
        linear_cost=zero,
        sell_tax=0.0,
        quad_cost=zero,
        max_total_allocation=1.0,
        max_turnover=0.2,
        sector_matrix=sectors,
        max_sector_dev=0.01,
        style_matrix=styles,
        style_limit=0.05,
        benchmark_weights=w,
    )
    result = solve_stock_target(data, policy)
    x = result.weights
    active = x - w
    sector = float(np.max(np.abs(sectors @ active)))
    style = float(np.max(np.abs(styles.T @ active)))
    if (
        not np.isfinite(x).all()
        or x.min() < -1e-6
        or x.max() > 0.100001
        or x.sum() > 1.000001
        or sector > 0.010001
        or style > 0.050001
        or np.max(np.abs(active)) < 1e-8
    ):
        raise ValueError("solver constraint or perturbation failed")
    return {
        "solver": result.solver_name,
        "status": result.status,
        "style_max": style,
        "style_limit": 0.05,
        "sector_max": sector,
        "sector_limit": 0.01,
        "n": n,
        "covariance_projected": result.covariance_psd_projected,
        "scope": "numerical only, synthetic alpha and benchmark starting book",
    }


if __name__ == "__main__":
    print(json.dumps(probe(Path(sys.argv[1])), indent=2))
