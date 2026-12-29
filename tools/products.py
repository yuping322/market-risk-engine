"""Independent quality gates. Each product uses its own immutable store."""

import json
from pathlib import Path
import tempfile

from market_risk.checks import validate_risk
from market_risk.release import dump, verify
from market_risk_client import CorruptObject, Store, product_root, sha, timestamp, open_product
from .publish import current, publish, revision_info


def gate(obs, risk=None):
    metrics = obs["metrics"]
    if not (
        metrics["coverage"] >= 0.9
        and metrics["realized_weight"] >= 0.95
        and len(obs["indicators"]) == 6
        and metrics["state"] != "预热"
    ):
        raise ValueError("quality gate")
    if risk is not None:
        validate_risk(risk)
        if risk["extensions"]["sample_days"] < 60:
            raise ValueError("risk history")


def promote(store, key, kind, run, snapshot, known, deadline, ident, revision, identity):
    target = Store(product_root(store.root, key, kind), store.cache)
    raw, index = current(target)
    m = verify(run)
    if (
        m.get("shared") is not True
        or set(m["inputs"]) != {"panel"}
        or timestamp(m["as_of"]) > known
        or deadline <= known
    ):
        raise ValueError("private or stale input")
    obs = json.loads((run / "market_snapshot.json").read_bytes())
    name = "risk_model.json" if kind == "risk" else "market_snapshot.json"
    data = json.loads((run / name).read_bytes())
    gate(obs, data if kind == "risk" else None)
    if kind == "risk" and any("risk" in i for i in m["issues"]):
        raise ValueError("unresolved risk issue")
    if index["releases"]:
        prev = index["releases"][-1]
        if prev.get("identity") == identity and prev["day"] == m["asof"] and prev["source"] == snapshot:
            try:
                open_product(store.root, universe=key, kind=kind, cache=store.cache).latest()
            except (CorruptObject, FileNotFoundError):
                pass
            else:
                return prev["id"]
    data.update(known_at=known.isoformat(), valid_until=deadline.isoformat())
    if kind == "market":
        data["clock"] = "computed_at"
    data.get("extensions", data).update(source_snapshot=snapshot, universe=key)
    receipt = run.parent / (key + ".source.json")
    if receipt.exists():
        quality = json.loads(receipt.read_bytes())
        if quality.get("snapshot") != snapshot or quality.get("sha256") != m["inputs"]["panel"]:
            raise ValueError("receipt mismatch")
        info = revision_info(quality)
        if info:
            if timestamp(info["observed_at"]) > known:
                raise ValueError("future revision")
            data.get("extensions", data)["history_revision"] = info
    prefix = "" if key == "broad" else "csi1000/"
    with tempfile.TemporaryDirectory() as directory:
        stage = Path(directory)
        base = stage / "releases" / m["asof"].replace("-", "/") / ident
        file = base / prefix / name
        file.parent.mkdir(parents=True)
        dump(file, data)
        path = base / "manifest.json"
        info = dict(id=ident, day=m["asof"], source=snapshot, revision=revision, identity=identity)
        dump(
            path,
            dict(
                info,
                schema="mre-release/1",
                mode="daily",
                status="verified",
                research_only=True,
                known_at=known.isoformat(),
                valid_until=deadline.isoformat(),
                runs={prefix or "broad": m["run_id"]},
                inputs={key: m["inputs"]["panel"]},
                runtime=m["runtime"],
                product=kind,
                files={file.relative_to(stage).as_posix(): sha(file)},
            ),
        )
        record = dict(info, path=path.relative_to(stage).as_posix(), sha256=sha(path))
        publish(target, stage, record, raw, index)
    open_product(store.root, universe=key, kind=kind, release_id=ident, cache=store.cache).latest()
    return ident
