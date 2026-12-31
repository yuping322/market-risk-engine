"""Independently verify the delivered objects. Only fixed health codes leave Drive."""

import json
import os
from datetime import date, datetime, timedelta
from pathlib import Path
import tempfile

from market_risk_client import CorruptObject, Store, timestamp, open_joint
from .brief import TZ, save, read_public
from .fulla import Lake, PendingSource
from .revisions import pin


class SourceChanged(ValueError):
    """A readable release belongs to another upstream snapshot."""


JOINT_NOTES = {
    "source_changed": "上游快照已变化。等待同一交易日重算和复核，暂停引用旧版。",
    "release_changed": "检查期间联合版本已更新。请以新版巡检为准。",
    "expired": "联合版本已过期，只能查阅历史资料。",
    "session": "联合版本与应到交易日不一致，请检查当日报告。",
    "missing": "未找到可见版本或所需文件，请核对发布记录。",
    "damaged": "文件摘要不一致，需重建并复核。",
    "invalid": "未能确认双池数据、报告或发布凭证，请暂停引用。",
}


def joint_reason(exc):
    # Never copy exception messages, Drive paths or snapshot IDs to Actions.
    if isinstance(exc, SourceChanged):
        return "source_changed"
    if isinstance(exc, CorruptObject):
        return "damaged"
    if isinstance(exc, FileNotFoundError) or type(exc) is LookupError:
        return "missing"
    return {"stale release": "expired", "wrong joint session": "session"}.get(str(exc), "invalid")


def public_check(root, day, now):
    return read_public(root, now, day)["checked_at"]


def report_check(store, record):
    """Check the human-readable and machine-readable reports in the same immutable release."""
    meta = json.loads(store.fetch(record["path"], record["sha256"]).read_bytes())
    folder = "reports/daily/" + record["day"].replace("-", "/") + "/" + record["id"] + "/"

    def read(name):
        key = folder + name
        return store.fetch(key, meta["files"][key]).read_text()

    summary = json.loads(read("market.json"))
    if (
        any(summary[k] != record[k] for k in ("id", "day", "source"))
        or summary["status"] != "verified"
        or summary["mode"] != "daily"
        or summary["research_only"] is not True
        or set(summary["universes"]) != {"broad", "csi1000"}
        or not read("market.md").startswith("# 市场研究　" + record["day"])
    ):
        raise ValueError("invalid report")
    # An intact risk payload alone cannot establish that the report is still readable.
    for name in ("studio.html", "broad.html", "csi1000.html"):
        key = folder + name
        if key not in meta["files"]:
            raise CorruptObject("missing report attachment")
        store.fetch(key, meta["files"][key])
    base = record["path"].removesuffix("manifest.json")
    for pool, prefix in (("broad", ""), ("csi1000", "csi1000/")):
        for key in (
            folder + pool + ".pdf",
            base + prefix + "research_diagnostics.json",
            base + prefix + "risk_check.json",
        ):
            if key in meta["files"]:
                store.fetch(key, meta["files"][key])
    return meta


def joint_check(store, day, source, next_day, now):
    from .products import gate
    from .service_review import simulated

    clients = open_joint(store.root, expected_day=day, cache=store.cache, as_of=now.isoformat())
    record = clients["broad"].record
    if record["source"] != source:
        raise SourceChanged("source snapshot changed")
    meta = report_check(store, record)
    published = timestamp(record["published_at"]).astimezone(TZ)
    if (
        simulated(record)
        or simulated(meta)
        or meta["repository"] != "yuping322/market-risk-engine"
        or meta["event"] not in ("schedule", "repository_dispatch")
        or not str(meta["workflow_run"]).isdigit()
        or not record["id"].startswith(f"daily-{day}-{meta['workflow_run']}-")
        or not timestamp(day + "T15:00:00+08:00") <= timestamp(meta["known_at"]) <= published <= now
        or timestamp(meta["valid_until"]) != timestamp(next_day + "T15:00:00+08:00")
        or len(set(meta["inputs"].values())) != 2
    ):
        raise ValueError("unconfirmed automated delivery")
    for pool, client in clients.items():
        quality = meta["quality"][pool]
        if (
            quality["pool"] != pool
            or quality["contract"]["source"] != "fulla"
            or not timestamp(day + "T15:00:00+08:00")
            <= timestamp(quality["created"])
            <= timestamp(meta["known_at"])
            or quality["snapshot"] != source
            or quality["through"] != day
            or quality["sha256"] != meta["inputs"][pool]
            or quality["short_industry"]
            or quality["valuation_gaps"]
            or not quality["partitions"]
        ):
            raise ValueError("panel receipt mismatch")
        gate(client.market.latest(), client.risk.latest())
    return dict(
        id=record["id"],
        published_at=published.isoformat(),
        valid_until=meta["valid_until"],
        same_day=published.date().isoformat() == day,
        before_open=published < timestamp(next_day + "T09:30:00+08:00"),
    )


def weight_day(lake, day):
    start = (date.fromisoformat(day) - timedelta(days=60)).isoformat()
    weights = lake.read("index_weight", start, day)
    selected = weights[weights.index_code.str.upper().isin(["000852.SH", "SH.000852"])]
    if selected.empty:
        raise ValueError("no recent weights")
    return selected.date.max().date()


def inspect(lake, store, public, now, *, morning=False):
    errors, warnings = [], []
    info = dict(checked_at=now.isoformat(), errors=errors, warnings=warnings, research_only=True)
    try:
        closed, next_day = lake.calendar(now)
        as_of = now
        close = now.replace(hour=15, minute=0, second=0, microsecond=0)
        today = now.date().isoformat()
        # A queued morning audit may arrive after the joint release has expired.
        # Check its last *historically* valid instant, never extend its lifetime.
        # A newer upstream snapshot must be inspected with its real clock.
        if morning and now >= close and today in (closed[-1], next_day) and lake.created < close:
            as_of = close - timedelta(microseconds=1)
            closed, next_day = lake.calendar(as_of)
            if next_day != today:
                raise ValueError("unexpected expiry session")
            info["retrospective_as_of"] = as_of.isoformat()
        day = closed[-1]
        info.update(day=day, next_session=next_day, snapshot=lake.id, calendar_until=lake.last_session)
        if (date.fromisoformat(lake.last_session) - now.date()).days <= 30:
            warnings.append("calendar_due")
    except Exception:
        errors.append("calendar")
        return info

    def check(key, operation):
        # Continue independent checks, keeping even provider exception text out of the report.
        try:
            info[key] = operation()
        except PendingSource:
            errors.append("upstream_pending" if key == "upstream" else key)
        except Exception as exc:
            if key == "joint":
                info["joint_reason"] = joint_reason(exc)
            errors.append(key)

    check("upstream", lambda: lake.confirm(day, as_of))
    check("public", lambda: public_check(public, day, as_of))
    check("joint", lambda: joint_check(store, day, lake.id, next_day, as_of))
    if "joint" in info and not info["joint"]["before_open"]:
        warnings.append("late_open")

    def expiry():
        last = weight_day(lake, day)
        until = last + timedelta(days=45)
        if until < date.fromisoformat(day):
            errors.append("weights_expired")
        elif (until - now.date()).days <= 10:
            warnings.append("weights_due")
        return dict(day=last.isoformat(), valid_through=until.isoformat())

    def history():
        revision = pin(lake.store)
        meta = revision["metadata"]
        observed = timestamp(meta["observed_at"]).astimezone(TZ)
        # The monthly refresh is due on the sixth. Allow the whole day for queueing.
        month = now.date().replace(day=1)
        if now.day <= 6:
            month = (month - timedelta(days=1)).replace(day=1)
        if observed.date() < month or date.fromisoformat(meta["through"]) < month - timedelta(days=14):
            warnings.append("history_due")
        return dict(id=revision["id"], through=meta["through"], observed_at=observed.isoformat())

    check("weights", expiry)
    check("history", history)
    # A live check can take several minutes. Never certify a superseded
    # snapshot or a different CURRENT than the one whose files we checked.
    if "joint" in info and "upstream" in info and "retrospective_as_of" not in info:
        from .publish import current

        try:
            if current(store)[1].get("current") != info["joint"]["id"]:
                info["joint_reason"] = "release_changed"
            elif lake.store.read("snapshots/CURRENT").decode().strip() != lake.id:
                info["joint_reason"] = "source_changed"
        except Exception:
            info["joint_reason"] = "invalid"
        if "joint_reason" in info:
            errors.append("joint")
            del info["joint"]
    return info


def archive(store, info, run):
    from .publish import transfer

    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "health/daily" / info["checked_at"][:10].replace("-", "/") / run
        save(path / "health.json", info)
        lines = [
            "# 每日交付检查",
            "",
            f"检查时间 {info['checked_at']}，应到交易日 {info.get('day', '未确认')}。",
            f"失败项　{', '.join(info['errors']) or '无'}",
            f"预警项　{', '.join(info['warnings']) or '无'}",
            "",
            "## 数据与报告",
            "",
            f"- 上游发布时间　{info.get('upstream', '未确认')}",
            f"- 公开简报查询时间　{info.get('public', '未确认')}",
            f"- 日历最后交易日　{info.get('calendar_until', '未确认')}",
        ]
        if "retrospective_as_of" in info:
            lines.append(
                f"- 补查有效期内的历史交付，截止 {info['retrospective_as_of']}。当前不可引用该版本。"
            )
        if "joint" in info:
            item = info["joint"]
            lines += [
                f"- 联合版本　{item['id']}",
                f"- 发布时间　{item['published_at']}",
                f"- 有效期至　{item['valid_until']}",
                "- 收盘当日发布　" + ("是" if item["same_day"] else "否"),
                "- 下次开盘前发布　" + ("是" if item["before_open"] else "否"),
            ]
        else:
            lines.append("- 联合版本未通过核验，请暂停下游引用。")
            if "joint_reason" in info:
                lines.append("- " + JOINT_NOTES[info["joint_reason"]])
        if "weights" in info:
            weights = info["weights"]
            lines.append(f"- 中证 1000 权重日期　{weights['day']}，可沿用至 {weights['valid_through']}。")
        if "history" in info:
            history = info["history"]
            lines.append(f"- 历史行业与估值覆盖至 {history['through']}，采集于 {history['observed_at']}。")
        save(path / "health.md", "\n".join(lines))
        transfer(store, Path(temp))


def output(key, value):
    with open(os.environ["GITHUB_OUTPUT"], "a") as file:
        print(f"{key}={value}", file=file)


def delivery_status(info, finished):
    if info["errors"]:
        return "failed"
    if info["warnings"]:
        return "warning"
    # A long-running check may also have crossed the expiry boundary.
    if finished >= timestamp(info["joint"]["valid_until"]):
        info.setdefault("retrospective_as_of", info["checked_at"])
        return "retrospective"
    return "verified"


def preopen_retry(info, now):
    """Only retry missing deliverables after a verified upstream publication."""
    errors = set(info["errors"])
    if (
        (now.hour, now.minute) >= (9, 30)
        or not info.get("upstream")
        or "retrospective_as_of" in info
        or not errors
        or errors - {"public", "joint"}
    ):
        return "none"
    return "daily" if "joint" in errors else "reader_only"


def main():
    now = datetime.now(TZ)
    cache = Path("local/cache")
    if os.environ.get("SESSION_ONLY") == "true":
        lake = Lake(os.environ["LAKE"], cache, include_history=False)
        closed, _ = lake.calendar(now)
        output("day", date.fromisoformat(closed[-1]).isoformat())
        return
    store = Store(os.environ["OUTPUT"], cache)
    root = os.environ["LAKE"].rstrip("/")
    if store.root == root or store.root.startswith(root + "/"):
        raise ValueError("overlapping roots")
    try:
        lake = Lake(root, cache, include_history=False)
        info = inspect(
            lake, store, Path("public"), datetime.now(TZ), morning=os.getenv("MORNING_AUDIT") == "true"
        )
    except Exception:
        info = dict(checked_at=now.isoformat(), errors=["source"], warnings=[], research_only=True)
    finished = datetime.now(TZ)
    status = delivery_status(info, finished)
    if os.getenv("PREOPEN") == "true":
        output("retry", preopen_retry(info, finished))
    info.update(schema="delivery-health/1", status=status, revision=os.environ["GITHUB_SHA"])
    output("status", status)
    output("checks", ",".join(info["errors"] + info["warnings"]) or "ok")
    if "joint_reason" in info:
        output("joint_reason", info["joint_reason"])
        output("joint_note", JOINT_NOTES[info["joint_reason"]])
    if os.environ.get("PREVIEW") == "false":
        archive(store, info, os.environ["GITHUB_RUN_ID"] + "-" + os.environ["GITHUB_RUN_ATTEMPT"])
        if info["errors"]:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
