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
    if not files or set(files) != {p.name for p in root.iterdir() if p.name != "manifest.json"}:
        raise ValueError("manifest contents differ")
    for name, sha in files.items():
        path = root / name
        if path.is_symlink() or not path.is_file() or digest(path) != sha:
            raise ValueError(f"bad digest {name}")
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
    panel, out, asof, days=180, positions=None, theme=None, scenarios=None, capital=1e7, market_only=False
):
    out = Path(out)
    if out.exists():
        raise FileExistsError(out)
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
        "engine": __version__,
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
    data["date"] = pd.to_datetime(data.date)
    if "known_at" in data:
        known = pd.to_datetime(data.known_at, utc=True, errors="raise")
        cut = data.date.dt.tz_localize("Asia/Shanghai") + timedelta(hours=20)
        if ((data.date <= day) & (known.isna() | (known > cut))).any():
            raise ValueError("late observation")
    data = data[data.date <= day]
    if data.date.max() != day:
        raise ValueError("no data on requested session")
    study = estimate(data, days)
    s = study.recent[-1]
    style = styles(study)
    state = history(study.daily)
    cal = study.calibration
    score = {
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
        csv("factor_returns", study.factors, True)
        csv("industry", study.sectors)
        csv("styles", style)
        csv("calibration", cal)
        csv("exposures", s.B.join(s.x[["industry", "imputed", "benchmark"]]), True)
        csv("residuals", study.residuals, True)
        dump(
            tmp / "market_snapshot.json",
            {
                **head,
                "schema_version": "market_observation/0.1",
                "coverage": s.meta,
                "indicators": indicators(study),
                "metrics": study.daily.iloc[-1].to_dict(),
                "style": style.to_dict("records"),
                "regime": state,
                "calibration": score,
            },
        )
        if theme:
            try:
                topics = themes(pd.read_csv(theme), study.returns)
                csv("themes", topics)
            except (KeyError, ValueError) as e:
                errors.append({"theme": str(e)})
        if study.risk and not market_only:
            dump(tmp / "risk_model.json", export_risk(s, *study.risk, head))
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
        elif not market_only:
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
