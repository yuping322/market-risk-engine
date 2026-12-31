"""Build human-facing Drive PDFs separately from the immutable research store."""

from datetime import date, datetime
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

from market_risk_client import Store, validate_index, timestamp
from .reading import ARCHIVE, HOME, render, index_page
from .brief import TZ, read_public


def command(*args):
    return subprocess.run(["rclone", *args], check=True, capture_output=True, timeout=120).stdout


def entries(path):
    result = {}
    for row in json.loads(command("lsjson", path)):
        if row["Name"] in result:
            raise ValueError("ambiguous Drive name")
        result[row["Name"]] = row["ID"]
    return result


def write_pdf(html, destination, previous=None):
    with tempfile.TemporaryDirectory() as tmp:
        page = Path(tmp) / "index.html"
        page.write_text(html, encoding="utf-8")
        pdf = page.with_suffix(".pdf")
        subprocess.run(
            [
                "google-chrome",
                "--headless",
                "--disable-gpu",
                "--disable-background-networking",
                "--no-pdf-header-footer",
                f"--user-data-dir={tmp}/profile",
                f"--print-to-pdf={pdf}",
                page.as_uri(),
            ],
            check=True,
            timeout=90,
            capture_output=True,
        )
        body = pdf.read_bytes()
        if not body.startswith(b"%PDF") or not body.rstrip().endswith(b"%%EOF"):
            raise ValueError("incomplete PDF")
        command("copyto", str(pdf), destination, "--ignore-times")
        if command("cat", destination) != body:
            raise ValueError("reading copy mismatch")
        ident = json.loads(command("lsjson", destination, "--stat"))["ID"]
        if previous and previous != ident:
            raise ValueError("Drive bookmark changed")
        return ident


def sources(store, operations):
    """Only the joint index can label a daily report as formally published."""
    raw = store.read("CURRENT.json", missing=True)
    result = {}
    if raw is not None:
        index = json.loads(raw)
        validate_index(index)
        for item in index["releases"]:
            result.setdefault(item["day"], {})["verified"] = item
    for filename in operations:
        match = re.fullmatch(r"(daily|backfill)-(\d{4}-\d\d-\d\d)-(\d+)-(\d+)\.json", filename)
        if not match:
            continue
        mode, day, run, attempt = match.groups()
        date.fromisoformat(day)
        status = "replay" if mode == "backfill" else "partial"
        group = result.setdefault(day, {})
        if status == "partial" and "verified" in group:
            continue
        group.setdefault(status, []).append((int(run), int(attempt), filename[:-5]))
    return result


def choose(store, day, group):
    chosen = []
    if "verified" in group:
        chosen.append(("verified", group["verified"]))
    for status in ("replay", "partial"):
        for _, _, ident in sorted(group.get(status, []), reverse=True):
            receipt = json.loads(store.read("operations/" + ident + ".json"))
            if (
                receipt["id"] != ident
                or receipt["day"] != day
                or receipt.get("research_only") is not True
                or receipt["status"] != status
                or (
                    status == "partial"
                    and (receipt["mode"] != "daily" or receipt.get("observation_only") is not True)
                )
                or (status == "replay" and receipt["mode"] != "backfill")
            ):
                continue
            chosen.append((status, receipt))
            break
    return chosen


def directory(day, item):
    mode = "backfill" if item["id"].startswith("backfill-") else "daily"
    return f"reports/{mode}/{day.replace('-', '/')}/{item['id']}"


def load_page(store, day, choices):
    status, item = choices[0]
    folder = directory(day, item)
    links = entries(store.path(folder))
    raw = store.read(folder + "/market.json")
    data = json.loads(raw)
    if (
        data["day"] != day
        or data["status"] != status
        or data.get("research_only") is not True
        or data["source"] != item["source"]
        or set(data["universes"]) != {"broad", "csi1000"}
        or not {"market.json", "market.md"} <= links.keys()
    ):
        raise ValueError("mismatched reading material")
    timestamp(data["checked_at"])
    industries = {}
    if status != "partial":
        mode = "daily" if status == "verified" else "backfill"
        key = "releases/" + day.replace("-", "/") + "/" + item["id"] + "/manifest.json"
        manifest = store.read(key)
        if status == "verified" and (
            key != item["path"] or hashlib.sha256(manifest).hexdigest() != item["sha256"]
        ):
            raise ValueError("joint manifest changed")
        meta = json.loads(manifest)
        md = store.read(folder + "/market.md")
        if (
            data["id"] != item["id"]
            or data["mode"] != mode
            or any(data[k] != meta[k] for k in ("id", "day", "mode", "source", "status"))
            or any(
                hashlib.sha256(buf).hexdigest() != meta["files"][folder + "/market." + suffix]
                for suffix, buf in (("json", raw), ("md", md))
            )
        ):
            raise ValueError("unverified reading copy")
        if status == "verified":
            published = timestamp(item["published_at"]).astimezone(TZ)
            expires = timestamp(meta["valid_until"]).astimezone(TZ)
            if published >= expires:
                raise ValueError("invalid reading interval")
            data["publication"] = f"上海时间 {published:%Y-%m-%d %H:%M} 发布，{expires:%Y-%m-%d %H:%M} 到期"
        # Older reports already contain these exact rows in their text edition.
        pool = None
        for line in md.decode().splitlines():
            if line.startswith("## ") and len(line.split()) > 1:
                pool = line.split()[1]
            if pool in data["universes"] and line.startswith(("领先　", "落后　")):
                industries.setdefault(pool, []).append(re.sub("（[^）]*）", "", line.strip()))
    alternate = None
    if len(choices) > 1:
        label, other = choices[1]
        other_files = entries(store.path(directory(day, other)))
        if "market.md" in other_files:
            alternate = label, other_files["market.md"]
    return data, links, dict(industries=industries, alternate=alternate)


def public_copy(folder, expected):
    for name in ("market.md", "market.json", "status.json"):
        file = folder / "latest" / name
        if not file.resolve().is_relative_to(folder.resolve()) or file.is_symlink():
            raise ValueError("unexpected public path")
    # This job checks out only latest/ from the public branch.
    return read_public(folder, datetime.now(TZ), expected, latest_only=True)


def refresh(store, expected, start="", end="", public=None, *, upstream=None):
    if not store.remote or date.fromisoformat(expected).isoformat() != expected:
        raise ValueError("expected trading day required")
    root = entries(store.root)
    inventory = sources(store, entries(store.path("operations")) if "operations" in root else {})
    path = store.root + "/" + ARCHIVE
    if ARCHIVE not in root:
        command("mkdir", path)
        root = entries(store.root)
    existing = entries(path)
    dates = {k[:-4]: v for k, v in existing.items() if re.fullmatch(r"\d{4}-\d\d-\d\d\.pdf", k)}
    latest = None
    for day in sorted(inventory, reverse=True):
        if day > expected:
            raise ValueError("refuse to roll back a newer date")
        if latest and day in dates and not (start <= day <= end):
            continue
        choices = choose(store, day, inventory[day])
        if not choices:
            continue
        data, links, extra = load_page(store, day, choices)
        if latest is None:
            latest = (data, links, extra)
        pdf = day + ".pdf"
        dates[day] = write_pdf(render(data, links, **extra), path + "/" + pdf, existing.get(pdf))
    outcome = "ready"
    if public and (not latest or latest[0]["day"] < expected):
        bulletin = public_copy(public, expected)
        previous = None
        if latest:
            prev = latest[0]
            previous = (prev["day"], prev["status"], dates[prev["day"]])
        pdf = expected + ".pdf"
        dates[expected] = write_pdf(
            index_page(bulletin, previous=previous), path + "/" + pdf, existing.get(pdf)
        )
        html = index_page(bulletin, previous=previous, dates=dates, archive_id=root[ARCHIVE])
    elif latest:
        data, links, extra = latest
        if upstream and data["day"] == expected and data["status"] == "verified":
            if upstream.read("snapshots/CURRENT").decode().strip() != data["source"]:
                extra["awaiting_revision"] = True
                outcome = "awaiting_revision"
        html = render(data, links, expected=expected, dates=dates, archive_id=root[ARCHIVE], **extra)
    else:
        return "empty"
    write_pdf(html, store.root + "/" + HOME, root.get(HOME))
    return outcome


if __name__ == "__main__":
    target = Store(os.environ["OUTPUT"])
    source = os.environ["LAKE"].rstrip("/")
    if (
        not source
        or target.root == source
        or target.root.startswith(source + "/")
        or target.root.endswith(":")
    ):
        raise ValueError("unsafe reading destination")
    public = Path("public") if os.environ.get("PUBLIC_READY") == "true" else None
    outcome = refresh(
        target,
        os.environ["EXPECTED_DAY"],
        os.getenv("START", ""),
        os.getenv("END", ""),
        public,
        upstream=Store(source),
    )
    with open(os.environ["GITHUB_OUTPUT"], "a") as out:
        print(f"reader={outcome}", file=out)
