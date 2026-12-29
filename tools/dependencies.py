"""Public metadata only. No changes to dependencies or publication pointers."""

import hashlib
import os
import json
from pathlib import Path
import re
import urllib.request

ROOT = Path(__file__).resolve().parents[1]


def registry():
    items = json.loads((ROOT / "contracts/dependencies.json").read_text())
    if set(items) != {"quant-core", "quant-data-platform", "factor-portfolio-engine"}:
        raise ValueError("dependency missing")
    if items["quant-core"]["revision"] not in (ROOT / "pyproject.toml").read_text():
        raise ValueError("locked core differs")
    for item in items.values():
        for sha in (item["revision"], *item.get("candidates", {}).values()):
            if not re.fullmatch("[0-9a-f]{40}", sha):
                raise ValueError("full revision required")
    return items


def get(url):
    request = urllib.request.Request(url)
    if url.startswith("https://api.github.com/") and os.getenv("WATCH_GITHUB_TOKEN"):
        request.add_header("Authorization", "Bearer " + os.environ["WATCH_GITHUB_TOKEN"])
    with urllib.request.urlopen(request, timeout=20) as f:
        return json.load(f)


def inspect(name, entry, fetch=get):
    base = f"https://api.github.com/repos/yuping322/{name}"
    head = fetch(base + "/commits/main")["sha"]
    if not re.fullmatch("[0-9a-f]{40}", head):
        raise ValueError("unexpected revision")
    pin = entry["revision"]
    result = dict(reference=pin, head=head, impact="unchanged")
    if pin == head:
        return result
    delta = fetch(base + f"/compare/{pin}...{head}")
    files = delta["files"]
    paths = {p for f in files for p in (f["filename"], f.get("previous_filename")) if p}
    impact = "review"
    if delta["status"] == "ahead" and len(files) < 300 and paths:
        if any(p.startswith(tuple(entry["paths"])) for p in paths):
            impact = "compatibility"
        elif all(p.startswith("docs/") or p.endswith((".md", ".rst")) for p in paths):
            impact = "documentation"
    return dict(result, impact=impact, count=len(files), probe=entry["probe"])


def watch(fetch=get):
    changes = {}
    for name, entry in registry().items():
        try:
            changes[name] = inspect(name, entry, fetch)
        except (OSError, ValueError, KeyError, TypeError):
            changes[name] = {"impact": "unavailable"}
    for line in (ROOT / "tools/cloud-constraints.txt").read_text().splitlines():
        if "==" not in line:
            continue
        name, pin = line.split("==")
        try:
            version = fetch(f"https://pypi.org/pypi/{name}/json")["info"]["version"]
            if not re.fullmatch(r"[0-9a-zA-Z.+-]+", version):
                raise ValueError
            changes[name] = dict(
                reference=pin, head=version, impact="review" if version != pin else "unchanged"
            )
        except (OSError, TypeError, KeyError, ValueError):
            changes[name] = {"impact": "unavailable"}
    return {
        "changes": changes,
        "fingerprint": hashlib.sha256(json.dumps(changes, sort_keys=True).encode()).hexdigest(),
        "automatic_upgrade": False,
    }


if __name__ == "__main__":
    report = watch()
    Path("watch.json").write_text(json.dumps(report, indent=2))
    print("## 依赖检查 · " + report["fingerprint"][:12] + "\n\n项目 | 参照 | 上游 | 处理\n---|---|---|---")
    for name, row in report["changes"].items():
        print(" | ".join([name, row.get("reference", "?")[:12], row.get("head", "?")[:12], row["impact"]]))
    if any(r["impact"] == "unavailable" for r in report["changes"].values()):
        raise SystemExit(1)
