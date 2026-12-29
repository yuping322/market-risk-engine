"""Immutable Drive releases. Only the last step may change CURRENT."""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import pandas as pd
from market_risk.release import verify, dump
from market_risk_client import sha, timestamp, validate_index
from .brief import save, post
from .bulletin import alerts, report
from .reading import digest as reading_digest


def current(store):
    raw = store.read("CURRENT.json", missing=True)
    index = json.loads(raw) if raw is not None else {"schema": "mre-index/1", "releases": []}
    if raw is not None:
        validate_index(index)
    return raw, index


def transfer(store, stage):
    if store.remote:
        subprocess.run(
            ["rclone", "copy", str(stage), store.root, "--immutable", "--checksum", "--transfers", "6"],
            check=True,
        )
        subprocess.run(["rclone", "check", str(stage), store.root, "--download", "--one-way"], check=True)
    else:
        for p in stage.rglob("*"):
            if not p.is_file():
                continue
            dest = store.path(p.relative_to(stage).as_posix())
            dest.parent.mkdir(parents=True, exist_ok=True)
            if not dest.exists():
                with dest.open("xb") as out, p.open("rb") as src:
                    shutil.copyfileobj(src, out)
            if sha(p) != sha(dest):
                raise ValueError("immutable object mismatch")


def advance(store, raw, index, record):
    if index["releases"]:
        old = index["releases"][-1]
        if old["day"] > record["day"] or timestamp(old["published_at"]) >= timestamp(
            record["published_at"]
        ):
            raise ValueError("rollback rejected")
    if store.read("CURRENT.json", missing=True) != raw:
        raise ValueError("concurrent writer")
    index = {**index, "current": record["id"], "releases": [*index["releases"], record]}
    validate_index(index)
    dest = store.path("CURRENT.json")
    with tempfile.TemporaryDirectory(dir=None if store.remote else dest.parent) as d:
        p = Path(d) / "CURRENT.json"
        dump(p, index)
        payload = p.read_bytes()
        if store.remote:
            subprocess.run(["rclone", "copyto", str(p), dest, "--ignore-times"], check=True)
        else:
            os.replace(p, dest)
        if store.read("CURRENT.json") != payload:
            raise ValueError("pointer readback failed")


def revision_info(quality):
    revision = quality.get("history_revision")
    if not revision:
        return {}
    return {
        "historical_reconstruction": True,
        "revision_id": revision["id"],
        "revision_sha256": revision["manifest_sha256"],
        "observed_at": revision["metadata"]["observed_at"],
        "valuation_days": len(quality["reconstructed_valuation_days"]),
        "industry_rows": quality["reconstructed_industry_rows"],
    }


def bundle(runs, stage, mode, snapshot, known, deadline, release_id, revision, render_pdf=False):
    if set(runs) != {"broad", "csi1000"}:
        raise ValueError("both universes required")
    if stage.exists():
        raise FileExistsError(stage)
    from .products import gate
    from market_risk.studio import studio

    day = None
    warnings = []
    runtime = {}
    quality = {}
    docs = []
    summary = {}
    ids = {}
    input_hashes = {}
    for key, source in runs.items():
        m = verify(source)
        if (
            not m.get("shared")
            or m["status"] != "ok"
            or set(m["inputs"]) != {"panel"}
            or key not in ("broad", "csi1000")
            or "risk_model.json" not in m["files"]
        ):
            raise ValueError("unverified or personal run")
        if day and day != m["asof"]:
            raise ValueError("misaligned runs")
        day = m["asof"]
        dated = day.replace("-", "/")
        prefix = "" if key == "broad" else "csi1000/"
        ids[prefix or "broad"] = m["run_id"]
        input_hashes[key] = m["inputs"]["panel"]
        folder = stage / "releases" / dated / release_id
        dest = folder / prefix
        dest.mkdir(parents=True, exist_ok=True)
        obs = json.loads((source / "market_snapshot.json").read_bytes())
        risk = json.loads((source / "risk_model.json").read_bytes())
        gate(obs, risk)
        runtime[key] = m["runtime"]
        receipt = source.parent / (key + ".source.json")
        if receipt.exists():
            quality[key] = json.loads(receipt.read_text())
            if (
                quality[key].get("sha256") != m["inputs"]["panel"]
                or quality[key].get("snapshot") != snapshot
            ):
                raise ValueError("receipt mismatch")
        if mode != "backfill":
            if timestamp(m["as_of"]) > known or deadline <= known:
                raise ValueError("invalid publication window")
            for item in (obs, risk):
                item.update(known_at=known.isoformat(), valid_until=deadline.isoformat())
            obs["clock"] = "computed_at"
        info = revision_info(quality.get(key, {}))
        if info:
            if timestamp(info["observed_at"]) > known:
                raise ValueError("future revision")
            obs["history_revision"] = info
            risk["extensions"]["history_revision"] = info
            if mode == "backfill":
                for item in (obs, risk):
                    item.update(known_at=known.isoformat(), valid_until=known.isoformat())
                obs["clock"] = "historical_revision_replay"
                risk["extensions"]["replay_only"] = True
            revision_meta = quality[key]["history_revision"]["metadata"]
            docs.append(
                f"历史重建（{key}）　补充估值 {info['valuation_days']} 日，行业 {info['industry_rows']} 条。实际获取于 {info['observed_at']}，不能视为当时已知。\n"
            )
            if "sessions" in revision_meta:
                docs.append(
                    f"修订覆盖 {revision_meta['first']} 至 {revision_meta['through']} 共 {revision_meta['sessions']} 日。"
                    f"每日行业成员至少 {revision_meta['minimum_members']} 只，估值至少 {revision_meta['minimum_valuations']} 只，隔离 {revision_meta.get('quarantined_membership_rows', 0)} 条行业源记录。\n"
                    f"面板 {quality[key]['raw_sessions']} 日，连续行业覆盖 {quality[key]['analysis_days']} 日，"
                    f"估值缺口 {len(quality[key]['valuation_gaps'])} 日。风险估计 {risk['extensions']['sample_days']} 日，"
                    f"{len(risk['symbols'])} 只证券，{len(risk['factor_names'])} 个因子，"
                    f"末日权重覆盖 {obs['metrics']['coverage']:.2%}，实现收益权重 {obs['metrics']['realized_weight']:.2%}。\n"
                )
        obs.update(universe=key, source_snapshot=snapshot)
        risk["extensions"].update(source_snapshot=snapshot, universe=key)
        for artifact in ("research_diagnostics.json", "risk_check.json"):
            if artifact in m["files"]:
                if artifact == "research_diagnostics.json":
                    diagnostic = json.loads((source / artifact).read_bytes())
                    diagnostic.update(
                        {
                            k: obs[k]
                            for k in (
                                "as_of",
                                "known_at",
                                "valid_until",
                                "run_id",
                                "universe",
                                "source_snapshot",
                                "clock",
                            )
                        }
                    )
                    dump(dest / artifact, diagnostic)
                else:
                    shutil.copyfile(source / artifact, dest / artifact)
        dump(dest / "market_snapshot.json", obs)
        dump(dest / "risk_model.json", risk)
        dump(dest / "regime.json", obs["regime"])
        dump(dest / "risk_alerts.json", alerts(obs))
        dump(
            dest / "quality.json",
            {"coverage": obs["coverage"], "calibration": obs["calibration"], "issues": m["issues"]},
        )

        def table(name):
            return pd.read_csv(source / (name + ".csv"))

        table("exposures").to_parquet(dest / "exposures.parquet", index=False)
        table("styles").to_parquet(dest / "style_returns.parquet", index=False)
        history = {
            "market": "market_state",
            "factor_returns": "factor_returns",
            "industry": "industry",
            "residuals": "specific_returns",
        }
        for name, label in history.items():
            frame = table(name)
            if mode == "backfill":
                replay = dest / "replay" / (label + ".parquet")
                replay.parent.mkdir(exist_ok=True)
                frame.to_parquet(replay, index=False, compression="zstd")
            today = frame[frame.date == day]
            if today.empty:
                raise ValueError("incomplete partition")
            if name == "industry":
                today.to_parquet(dest / "industry_rotation.parquet", index=False)
            path = stage / "history" / label / key / dated / (release_id + ".parquet")
            path.parent.mkdir(parents=True, exist_ok=True)
            today.to_parquet(path, index=False)
        for name in (
            "model_validation",
            "forecast_pairs",
            "style_evidence",
            "calibration",
            "calibration_audit",
            "weekly",
            "daily_quality",
            *(
                n
                for n in ("missing_returns", "board_audit", "walk_forward", "sensitivity")
                if (source / (n + ".csv")).is_file()
            ),
        ):
            path = stage / "calibration" / dated / release_id / key / (name + ".parquet")
            path.parent.mkdir(parents=True, exist_ok=True)
            table(name).to_parquet(path, index=False)
        docs.append(report(obs, source, mode))
        summary[key] = {
            k: obs[k] for k in ("metrics", "indicators", "style", "calibration", "run_id", "valid_until")
        }
        html = stage / "reports" / mode / dated / release_id / (key + ".html")
        html.parent.mkdir(parents=True, exist_ok=True)
        contents = (source / "report.html").read_text()
        if mode != "backfill":
            contents = contents.replace("历史回放　/", "收盘研究　/")
        html.write_text(contents)
        if render_pdf:
            try:
                subprocess.run(
                    [
                        "google-chrome",
                        "--headless",
                        "--disable-gpu",
                        "--no-pdf-header-footer",
                        "--print-to-pdf=" + str(html.with_suffix(".pdf").resolve()),
                        html.resolve().as_uri(),
                    ],
                    check=True,
                    timeout=90,
                )
                pdf = html.with_suffix(".pdf").read_bytes()
                if not pdf.startswith(b"%PDF") or not pdf.rstrip().endswith(b"%%EOF"):
                    raise ValueError("PDF rendering failed")
            except (OSError, ValueError, subprocess.SubprocessError):
                html.with_suffix(".pdf").unlink(missing_ok=True)
                warnings.append(key + "/pdf_unavailable")
    studio([f"全市场={runs['broad']}", f"中证 1000={runs['csi1000']}"], html.parent / "studio.html")
    docs.insert(0, reading_digest(summary, mode))
    md = f"# 市场研究　{day}\n\n快照 `{snapshot}`　版本 `{release_id}`　研究用途\n\n" + "\n".join(docs)
    save(html.parent / "market.md", md)
    data = {
        "schema": "market-summary/1",
        "day": day,
        "source": snapshot,
        "checked_at": known.isoformat(),
        "status": "verified" if mode != "backfill" else "replay",
        "id": release_id,
        "research_only": True,
        "universes": summary,
        "history_revisions": {k: revision_info(v) for k, v in quality.items() if "history_revision" in v},
        "warnings": warnings,
        "mode": mode,
    }
    dump(html.parent / "market.json", data)
    ops = stage / "operations" / (release_id + ".json")
    ops.parent.mkdir(exist_ok=True)
    dump(ops, {k: v for k, v in data.items() if k != "universes"})
    meta = {
        "schema": "mre-release/1",
        "event": os.environ.get("GITHUB_EVENT_NAME"),
        "workflow_run": os.environ.get("GITHUB_RUN_ID"),
        "repository": os.environ.get("GITHUB_REPOSITORY"),
        "id": release_id,
        "day": day,
        "source": snapshot,
        "known_at": known.isoformat(),
        "valid_until": deadline.isoformat() if deadline else None,
        "status": data["status"],
        "research_only": True,
        "runs": ids,
        "inputs": input_hashes,
        "runtime": runtime,
        "quality": quality,
        "warnings": warnings,
        "revision": revision,
        "mode": mode,
        "files": {p.relative_to(stage).as_posix(): sha(p) for p in stage.rglob("*") if p.is_file()},
    }
    manifest = folder / "manifest.json"
    dump(manifest, meta)
    return (
        {
            "id": release_id,
            "path": manifest.relative_to(stage).as_posix(),
            "day": day,
            "source": snapshot,
            "revision": revision,
            "sha256": sha(manifest),
        },
        md,
        data,
    )


def publish(store, stage, record, raw, index, *, before_advance=None):
    manifest = stage / record["path"]
    if sha(manifest) != record["sha256"]:
        raise ValueError("changed manifest")
    meta = json.loads(manifest.read_bytes())
    if any(record[k] != meta[k] for k in ("id", "source", "day", "revision")):
        raise ValueError("publication metadata mismatch")
    if meta["status"] != "verified" or meta["mode"] != "daily":
        raise ValueError("only daily runs can advance CURRENT")
    if set(meta["files"]) != {
        p.relative_to(stage).as_posix() for p in stage.rglob("*") if p.is_file() and p != manifest
    }:
        raise ValueError("extra or missing files")
    for name, digest in meta["files"].items():
        if sha(stage / name) != digest:
            raise ValueError("changed file")
    transfer(store, stage)
    if before_advance is not None:
        before_advance()
    now = datetime.now(timezone.utc)
    if not timestamp(meta["known_at"]) <= now < timestamp(meta["valid_until"]):
        raise ValueError("expired before publication")
    advance(store, raw, index, {**record, "published_at": now.isoformat()})


def repair(store, item, root):
    meta = json.loads(store.fetch(item["path"], item["sha256"]).read_bytes())
    base = "reports/daily/" + item["day"].replace("-", "/") + "/" + item["id"] + "/market."

    def read(suffix):
        name = base + suffix
        return store.fetch(name, meta["files"][name]).read_text()

    md = read("md")
    post(root, md, json.loads(read("json")))
    print(md)
