"""Independent checks before an exported matrix can be circulated."""

import numpy as np


def validate_risk(data):
    symbols, names = data["symbols"], data["factor_names"]
    n, k = len(symbols), len(names)
    B, F, D, w = (
        np.asarray(a, dtype=float)
        for a in (
            data["exposures"],
            data["factor_covariance"],
            data["specific_variance"],
            data["extensions"]["benchmark_weights"],
        )
    )
    ext = data["extensions"]
    if (
        data["schema_version"] != "risk_model/2.0"
        or not n
        or not k
        or len(set(symbols)) != n
        or len(set(names)) != k
        or symbols != data["covered_symbols"]
        or len(data["factor_categories"]) != k
        or ext["return_unit"] != "decimal"
        or ext["covariance_horizon"] != "one_day"
        or ext["research_only"] is not True
        or B.shape != (n, k)
        or F.shape != (k, k)
        or D.shape != (n,)
        or w.shape != (n,)
        or not all(np.isfinite(a).all() for a in (B, F, D, w))
        or (D < 0).any()
        or (w < 0).any()
        or not np.isclose(w.sum(), 1, rtol=0, atol=1e-8)
        or not np.allclose(F, F.T, atol=1e-12, rtol=0)
        or np.linalg.eigvalsh(F).min() < -1e-12
    ):
        raise ValueError("risk axes, units or variance invalid")
    results = {}
    for name, v in (("benchmark", w), ("equal_active", 1 / n - w), ("self_active", w - w)):
        exposure = B.T @ v
        factor = exposure * (F @ exposure)
        specific = float((D * v) @ v)
        component = v * (B @ (F @ exposure) + D * v)
        variance = float(factor.sum() + specific)
        if not np.isfinite(variance) or variance < -1e-12 or abs(component.sum() - variance) > 1e-12:
            raise ValueError("risk contribution mismatch")
        results[name] = dict(
            variance=variance,
            specific=specific,
            factors=dict(zip(names, factor.tolist())),
            security_sum=float(component.sum()),
        )
    return results
