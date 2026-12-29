"""Immutable research runs, independently verifiable without market data."""

import hashlib
import json
import tempfile
from datetime import timedelta
from pathlib import Path
import numpy as np
import pandas as pd
from . import __version__
from .books import portfolios
from .provenance import runtime
from .checks import validate_risk
from .validation import evidence
from .validation import diagnostics as calibration_audit
from .market import history, themes, indicators
from .model import export_risk
from .report import render
from .research import estimate, styles


def digest(path):
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def clean(v):
    if isinstance(v, dict):
        return {str(k): clean(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [clean(x) for x in v]
    if isinstance(v, pd.Timestamp):
        return v.isoformat()
    if isinstance(v, np.generic):
        v = v.item()
    if isinstance(v, float) and not np.isfinite(v):
        return None
    return v


def dump(path, value):
    path.write_text(
        json.dumps(clean(value), ensure_ascii=False, allow_nan=False, indent=2) + "\n", encoding="utf-8"
    )


def verify(directory):
    root = Path(directory)
    manifest = json.loads((root / "manifest.json").read_text())
    files = manifest["files"]
    if root.is_symlink() or (root / "manifest.json").is_symlink():
        raise ValueError("manifest link rejected")
    if not {"market.csv", "market_snapshot.json", "styles.csv", "exposures.csv"} <= set(files):
        raise ValueError("incomplete release")
    if not files or set(files) != {p.name for p in root.iterdir() if p.name != "manifest.json"}:
        raise ValueError("manifest contents differ")
    for name, sha in files.items():
        path = root / name
        if path.is_symlink() or not path.is_file() or digest(path) != sha:
            raise ValueError(f"bad digest {name}")
    market = json.loads((root / "market_snapshot.json").read_text())
    if any(manifest[k] != market[k] for k in ("run_id", "as_of", "known_at", "valid_until")):
        raise ValueError("manifest metadata mismatch")
    if "risk_model.json" in files:
        risk = json.loads((root / "risk_model.json").read_text())
        if risk["extensions"]["run_id"] != manifest["run_id"]:
            raise ValueError("risk run mismatch")
    return manifest


def compare(old, new):
    a, b = verify(old), verify(new)
    return {
        "dates": [a["as_of"], b["as_of"]],
        "same_inputs": a["inputs"] == b["inputs"],
        "changed": sorted(
            k for k in set(a["files"]) | set(b["files"]) if a["files"].get(k) != b["files"].get(k)
        ),
    }


def run(
    panel,
    out,
    asof,
    days=180,
    positions=None,
    theme=None,
    scenarios=None,
    capital=1e7,
    market_only=False,
    shared=False,
    legacy=False,
):
    if shared and (market_only or positions or theme or scenarios):
        raise ValueError("shared runs exclude private inputs")
    out = Path(out)
    if out.exists():
        raise FileExistsError(out)
    if not np.isfinite(capital) or capital <= 0:
        raise ValueError("invalid capital")
    day = pd.Timestamp(asof)
    if day.tz is not None or day != day.normalize():
        raise ValueError("use an exchange date")
    files = {"panel": panel, "positions": positions, "theme": theme, "scenarios": scenarios}
    inputs = {k: digest(v) for k, v in files.items() if v is not None}
    config = {
        "days": days,
        "asof": asof,
        "capital": capital,
        "market_only": market_only,
        "shared": shared,
        "legacy": legacy,
        "engine": __version__,
        "runtime": runtime(),
        "inputs": inputs,
        "source": {p.name: digest(p) for p in sorted(Path(__file__).parent.glob("*.py"))},
    }
    uid = hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()[:16]
    # These historical clock values are a scenario assumption, not source publication receipts.
    stamp = day.tz_localize("Asia/Shanghai")
    head = {
        "run_id": uid,
        "as_of": (stamp + timedelta(hours=15)).isoformat(),
        "known_at": (stamp + timedelta(hours=20)).isoformat(),
        "valid_until": (stamp + timedelta(hours=24)).isoformat(),
        "clock": "simulated_replay_only",
        "research_only": True,
    }
    data = pd.read_parquet(panel)
    replay = "latest_revision_replay" in data
    if replay and shared:
        raise ValueError("latest revisions are local replay only")
    if "known_at" in data and not data.known_at.astype(str).str.contains(r"(?:Z|[+-]\d\d:?\d\d)$").all():
        raise ValueError("explicit knowledge timezone required")
    data["date"] = pd.to_datetime(data.date)
    if "known_at" in data:
        known = pd.to_datetime(data.known_at, utc=True, errors="raise", format="mixed")
        cut = data.date.dt.tz_localize("Asia/Shanghai") + timedelta(hours=20)
        if ((data.date <= day) & (known.isna() | (known > cut))).any():
            raise ValueError("late observation")
    data = data[data.date <= day]
    if data.date.max() != day:
        raise ValueError("no data on requested session")
    study = estimate(data, days, extended=not legacy)
    s = study.recent[-1]
    style = styles(study)
    tests = evidence(study)
    state = history(study.daily)
    cal = study.calibration
    audit, counts = calibration_audit(study.daily, study.validation[0])
    score = {
        **counts,
        "n": len(cal),
        "rms": np.sqrt(((cal.realized / cal.predicted) ** 2).mean()) if len(cal) else None,
    }
    errors = list(study.issues)
    books = topics = None
    out.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as stage:
        tmp = Path(stage) / "run"
        tmp.mkdir()

        def csv(name, frame, index=False):
            frame.to_csv(tmp / (name + ".csv"), index=index, float_format="%.12g", encoding="utf-8-sig")

        csv("market", study.daily, True)
        if not legacy:
            csv("missing_returns", study.gaps)
            csv("board_audit", study.boards)
            from .trials import research_tables

            trials, sensitivity, cells = research_tables(study.daily)
            csv("walk_forward", trials)
            csv("sensitivity", sensitivity, True)
        csv("factor_returns", study.factors, True)
        csv("industry", study.sectors)
        csv("styles", style)
        csv("calibration", cal)
        csv("calibration_audit", audit, True)
        csv("model_validation", study.validation[1])
        csv("forecast_pairs", study.validation[0])
        csv("style_evidence", tests)
        csv(
            "weekly",
            study.daily[["benchmark", "equal"]]
            .groupby(study.daily.index.to_period("W-FRI"))
            .agg(lambda x: (1 + x).prod(min_count=1) - 1),
            True,
        )
        csv(
            "daily_quality",
            study.daily.filter(
                items=[
                    "n",
                    "model_n",
                    "coverage",
                    "realized_weight",
                    *(
                        []
                        if legacy
                        else [
                            "pool_n",
                            "quoted_n",
                            "classified_n",
                            "prior_n",
                            "quote_coverage",
                            "industry_coverage",
                            "model_coverage",
                            "realization_coverage",
                            "calibration_eligible",
                            "calibration_included",
                            "calibration_reason",
                        ]
                    ),
                    "fit_n",
                    "condition",
                    "residual_rms",
                    "flow_n",
                    "limit_n",
                ]
            ),
            True,
        )
        csv("state_holdout", pd.DataFrame(state["walk_forward"]))
        csv("exposures", s.B.join(s.x[["industry", "imputed", "benchmark"]]), True)
        csv("residuals", study.residuals, True)
        dump(
            tmp / "market_snapshot.json",
            {
                **head,
                "schema_version": "market_observation/0.1",
                "coverage": s.meta,
                "input_clock": "latest_revision_replay"
                if replay
                else "supplied"
                if "known_at" in data
                else "historical_reconstruction",
                "benchmark_candidates": study.validation[1].query("book=='benchmark'").to_dict("records")
                if len(study.validation[1])
                else [],
                "indicators": indicators(study),
                "metrics": study.daily.iloc[-1].to_dict(),
                "style": style.to_dict("records"),
                "regime": state,
                "calibration": score,
            },
        )
        from .diagnostics import diagnostics

        detail = diagnostics(study)
        if not legacy:
            detail["sentiment_style"] = cells
            detail["walk_forward"] = trials.drop(columns="dates").to_dict("records")
        dump(tmp / "research_diagnostics.json", detail)
        if theme:
            try:
                topics = themes(pd.read_csv(theme), study.returns)
                if not legacy:
                    from .pulse import phases

                    topics = phases(topics, study.daily.index, "theme")
                csv("themes", topics)
            except (KeyError, ValueError) as e:
                errors.append({"theme": str(e)})
        if study.risk and not market_only:
            risk = export_risk(s, *study.risk, head)
            try:
                checks = validate_risk(risk)
            except ValueError as exc:
                errors.append({"risk": str(exc)})
            else:
                dump(tmp / "risk_check.json", checks)
                dump(tmp / "risk_model.json", risk)
        if (tmp / "risk_model.json").exists() and not shared:
            try:
                accounts = (
                    pd.read_csv(positions, dtype={"book": str, "symbol": str}, parse_dates=["date"])
                    if positions
                    else None
                )
                shocks = json.loads(Path(scenarios).read_text()) if scenarios else None
                books, sec = portfolios(study, accounts, shocks, capital)
                dump(
                    tmp / "portfolio_diagnostics.json",
                    {**head, "schema_version": "portfolio_diagnostics/0.1", **books},
                )
                csv("securities", sec)
            except (KeyError, ValueError, TypeError) as e:
                errors.append({"portfolio": str(e)})
        elif not market_only and not study.risk:
            errors.append({"risk": "no current valid risk snapshot"})
        try:
            html = render(study, style, state, books, head, score, topics, errors)
            (tmp / "report.html").write_text(html, encoding="utf-8")
        except (ValueError, TypeError, KeyError, AttributeError) as e:
            errors.append({"report": str(e)})
        if any(digest(v) != inputs[k] for k, v in files.items() if v is not None):
            raise ValueError("input changed during run")
        manifest = {
            **config,
            **head,
            "issues": errors,
            "status": "partial" if errors else "ok",
            "files": {p.name: digest(p) for p in sorted(tmp.iterdir())},
        }
        dump(tmp / "manifest.json", manifest)
        verify(tmp)
        if out.exists():
            raise FileExistsError(out)
        tmp.rename(out)
    return manifest
