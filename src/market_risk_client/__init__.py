"""Read-only, version-pinned research client. No engine dependency."""

from datetime import datetime, timezone, date
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile


def timestamp(value):
    t = datetime.fromisoformat(value)
    if t.tzinfo is None:
        raise ValueError("timezone required")
    return t


def sha(path):
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def safe(key):
    if not re.fullmatch(r"[A-Za-z0-9_.=/\-]+", key) or any(
        i in ("", ".", "..") or i.startswith("-") for i in key.split("/")
    ):
        raise ValueError("invalid key")
    return key


class CorruptObject(ValueError):
    """An immutable object did not match its verified digest."""


class Store:
    def __init__(self, root, cache=None):
        self.root = str(root).rstrip("/")
        self.remote = ":" in self.root
        self.cache = Path(cache or Path.home() / ".cache" / "market-risk")
        if self.remote and not re.fullmatch(r"[\w-]+:[\w./-]+", self.root):
            raise ValueError("bad remote")

    def path(self, key):
        safe(key)
        if self.remote:
            return self.root + "/" + key
        base = Path(self.root).resolve()
        path = (base / key).resolve()
        if not path.is_relative_to(base):
            raise ValueError("path escapes store")
        return path

    def read(self, key, missing=False):
        p = self.path(key)
        if not self.remote:
            if missing and not p.exists():
                return None
            return p.read_bytes()
        if missing:
            listing = subprocess.run(
                ["rclone", "lsf", self.root, "--files-only", "--max-depth", "1"],
                capture_output=True,
                text=True,
            )
            if listing.returncode == 3:
                return None
            listing.check_returncode()
            count = listing.stdout.splitlines().count(key)
            if count == 0:
                return None
            if count != 1:
                raise ValueError("duplicate pointer")
        result = subprocess.run(["rclone", "cat", p], capture_output=True)
        result.check_returncode()
        return result.stdout

    def fetch(self, key, checksum):
        if not re.fullmatch("[0-9a-f]{64}", checksum):
            raise ValueError("bad checksum")
        p = self.path(key)
        if self.remote:
            self.cache.mkdir(parents=True, exist_ok=True)
            cached = self.cache / (checksum + Path(key).suffix)
            if not cached.exists():
                with tempfile.TemporaryDirectory(dir=self.cache) as folder:
                    tmp = Path(folder) / "data"
                    try:
                        subprocess.run(["rclone", "copyto", p, str(tmp)], check=True)
                    except subprocess.CalledProcessError as exc:
                        if exc.returncode in (3, 4):
                            raise FileNotFoundError("missing remote object") from exc
                        raise
                    if sha(tmp) != checksum:
                        raise CorruptObject("download digest mismatch")
                    os.replace(tmp, cached)
            p = cached
        if sha(p) != checksum:
            raise CorruptObject("digest mismatch")
        return p


class Dataset:
    def __init__(self, client, name):
        self.client = client
        self.name = name

    def latest(self):
        return self.client.load(self.client.record, self.name)

    def history(self, start, end):
        lo, hi = date.fromisoformat(start), date.fromisoformat(end)
        if lo > hi:
            raise ValueError("reversed dates")
        selected = {}
        for item in self.client.records:
            if lo <= date.fromisoformat(item["day"]) <= hi:
                selected[item["day"]] = item
        return [self.client.load(selected[day], self.name, historical=True) for day in sorted(selected)]


def validate_index(index):
    records = index.get("releases")
    if index.get("schema") != "mre-index/1" or not isinstance(records, list) or not records:
        raise ValueError("invalid release index")
    seen = set()
    previous = None
    for item in records:
        day = date.fromisoformat(item["day"])
        stamp = timestamp(item["published_at"])
        key = item["id"]
        if (
            not re.fullmatch(r"[A-Za-z0-9_-]+", key)
            or key in seen
            or item["path"] != f"releases/{day:%Y/%m/%d}/{key}/manifest.json"
            or not re.fullmatch("[0-9a-f]{64}", item["sha256"])
            or (previous and (previous[0] > day or previous[1] >= stamp))
        ):
            raise ValueError("invalid or unordered release index")
        seen.add(key)
        previous = day, stamp
    if index.get("current") != records[-1]["id"]:
        raise ValueError("invalid current release")


class Client:
    def __init__(self, root, *, as_of=None, release_id=None, cache=None, universe="broad"):
        self.store = Store(root, cache)
        if universe not in ("broad", "csi1000"):
            raise ValueError("unknown universe")
        self.fixed = timestamp(as_of) if as_of else None
        now = datetime.now(timezone.utc)
        if self.fixed and self.fixed > now:
            raise ValueError("future cutoff")
        index = json.loads(self.store.read("CURRENT.json"))
        validate_index(index)
        self.records = []
        for item in index["releases"]:
            if timestamp(item["published_at"]) <= (self.fixed or now):
                self.records.append(item)
                if release_id == item["id"]:
                    break
        if not self.records or (release_id and self.records[-1]["id"] != release_id):
            raise LookupError("no visible release")
        self.record = self.records[-1]
        self._bind(universe)

    def _bind(self, universe):
        self.prefix = "" if universe == "broad" else "csi1000/"
        for name in ("market", "risk", "styles", "industries", "research"):
            setattr(self, name, Dataset(self, name))

    def load(self, record, name, historical=False):
        path = self.store.fetch(record["path"], record["sha256"])
        meta = json.loads(path.read_bytes())
        if (
            meta["schema"] != "mre-release/1"
            or meta["id"] != record["id"]
            or meta["day"] != record["day"]
            or meta["status"] != "verified"
            or meta["research_only"] is not True
            or meta["mode"] != "daily"
            or meta["revision"] != record["revision"]
            or meta["source"] != record["source"]
            or timestamp(record["published_at"]) >= timestamp(meta["valid_until"])
            or timestamp(meta["known_at"]) > timestamp(record["published_at"])
        ):
            raise ValueError("invalid release")
        if not historical and (self.fixed or datetime.now(timezone.utc)) >= timestamp(meta["valid_until"]):
            raise ValueError("stale release")
        kind = {
            "risk": "risk_model.json",
            "research": "research_diagnostics.json",
            "market": "market_snapshot.json",
            "styles": "market_snapshot.json",
            "industries": "industry_rotation.parquet",
        }[name]
        key = record["path"].rsplit("/", 1)[0] + "/" + self.prefix + kind
        if key not in meta["files"]:
            raise LookupError("dataset unavailable for this release")
        file = self.store.fetch(key, meta["files"][key])
        if name == "industries":
            import pandas as pd

            frame = pd.read_parquet(file)
            if frame.empty or not frame.date.eq(meta["day"]).all():
                raise ValueError("invalid industry dates")
            return frame
        data = json.loads(file.read_bytes())
        if (
            data["schema_version"]
            != {"risk": "risk_model/2.0", "research": "research_diagnostics/1.0"}.get(
                name, "market_observation/0.1"
            )
            or data["as_of"][:10] != meta["day"]
            or data["known_at"] != meta["known_at"]
            or data["valid_until"] != meta["valid_until"]
            or data.get("extensions", data)["run_id"] != meta["runs"][self.prefix or "broad"]
            or data.get("extensions", data)["research_only"] is not True
            or data.get("extensions", data)["universe"] != (self.prefix.rstrip("/") or "broad")
            or data.get("extensions", data)["source_snapshot"] != meta["source"]
        ):
            raise ValueError("invalid contract")
        return data["style"] if name == "styles" else data


def open_client(root="gdrive:Shared_Quant_Market_Risk", **kwargs):
    return Client(root, **kwargs)


def open_joint(
    root="gdrive:Shared_Quant_Market_Risk", *, expected_day, as_of=None, release_id=None, cache=None
):
    """Resolve one index once and verify the four required datasets before returning either pool."""
    from copy import copy

    broad = open_client(root, as_of=as_of, release_id=release_id, cache=cache)
    if broad.record["day"] != date.fromisoformat(expected_day).isoformat():
        raise ValueError("wrong joint session")
    small = copy(broad)
    small._bind("csi1000")
    clients = {"broad": broad, "csi1000": small}
    for client in clients.values():
        client.market.latest()
        client.risk.latest()
    return clients


def product_root(root, universe, kind):
    if universe not in ("broad", "csi1000") or kind not in ("market", "risk"):
        raise ValueError("unknown product")
    return str(root).rstrip("/") + f"/products/{universe}/{kind}"


def open_product(root, *, universe, kind, as_of=None, release_id=None, cache=None):
    """Select one independent stream. Only open_client guarantees a joint release."""
    client = Client(
        product_root(root, universe, kind),
        universe=universe,
        as_of=as_of,
        release_id=release_id,
        cache=cache,
    )
    return Dataset(client, kind)
