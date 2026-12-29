"""Pair a frozen close replay with timed context. Later cutoffs stay descriptive."""

from itertools import combinations
from pathlib import Path
import json
from zoneinfo import ZoneInfo
import pandas as pd
from .context import clock, fingerprint
from .release import verify
from .strategy import write
from .trials import compare_signals


def narrative(run_id, day, metrics, proposal=None):
    facts = {
        "基准收益": metrics["benchmark"],
        "上涨比例": metrics["breadth"],
        "兑现权重": metrics["realized_weight"],
    }
    lines = {k: f"{k} {v:.2%}" if pd.notna(v) else f"{k} 缺失" for k, v in facts.items()}
    order = list(facts)
    valid = (
        isinstance(proposal, dict)
        and proposal.get("run_id") == run_id
        and proposal.get("day") == day
        and proposal.get("facts") == facts
        and isinstance(proposal.get("order"), list)
        and all(isinstance(k, str) for k in proposal["order"])
        and sorted(proposal["order"]) == sorted(order)
    )
    if valid:
        order = proposal["order"]
    return {
        "text": "，".join(lines[k] for k in order) + "。",
        "run_id": run_id,
        "day": day,
        "source": "market.csv",
        "mode": "verified_order" if valid else "template",
    }


def overlay(run, context, output, proposal=None):
    meta = verify(run)
    market = pd.read_csv(Path(run) / "market.csv", parse_dates=["date"]).set_index("date")
    data = json.loads(Path(context).read_text())
    if data["mode"] not in ("receipt", "replay"):
        raise ValueError("unknown context mode")
    view = []
    features = {}
    observed = set()
    for snap in data["snapshots"]:
        at = clock(snap["cutoff"])
        local = at.astimezone(ZoneInfo("Asia/Shanghai"))
        date = pd.Timestamp(local.date())
        if date not in market.index:
            continue
        phase = local.strftime("%H:%M:%S")
        if (date, phase) in observed:
            raise ValueError("conflicting context snapshots")
        observed.add((date, phase))
        aligned = {}
        for key, item in snap["series"].items():
            if item["status"] != "ok":
                continue
            r = item["observation"]
            if (
                fingerprint(r) != item["digest"]
                or clock(r["observed_at"]) > at
                or clock(r["published_at"]) > at
            ):
                raise ValueError("future or modified observation")
            for metric, v in item["delta"].items():
                if metric not in ("change", "return", "change_bp", "estimated_subscription") or v is None:
                    continue
                label = key + "/" + metric
                aligned[label] = v
                # One Shanghai close per day. No overnight or post-close features.
                if phase == "15:00:00" and not local.microsecond:
                    features.setdefault(label, pd.Series(index=market.index, dtype=float)).at[date] = v
        events = []
        for event in snap["events"]:
            e = event["current"]
            if clock(e["observed_at"]) > at:
                raise ValueError("future event")
            if e["date"] == str(date.date()):
                events.append(
                    {
                        "id": e["event_id"],
                        "state": e["state"],
                        "observed_at": e["observed_at"],
                        "after_close": clock(e["observed_at"])
                        > clock(str(date.date()) + "T15:00:00+08:00"),
                        "association_only": True,
                    }
                )
        view.append(
            {
                "cutoff": snap["cutoff"],
                "available": aligned,
                "events": events,
                "market": market.at[date, "benchmark"] if phase >= "15:00:00" else None,
            }
        )
    if not view:
        raise ValueError("no common sessions")
    pairs = []
    for left, right in combinations(sorted(k for k in features if k.endswith("/return")), 2):
        paired = pd.concat([features[left], features[right]], axis=1).dropna()
        diff = paired.iloc[:, 0] - paired.iloc[:, 1]
        corr = paired.corr().iloc[0, 1] if len(paired) >= 30 else None
        pairs.append(
            dict(
                left=left,
                right=right,
                n=len(paired),
                mean_spread=diff.mean(),
                correlation=corr,
                insufficient=len(paired) < 30,
            )
        )
    last = market.iloc[-1]
    proposal_data = None
    if proposal:
        try:
            proposal_data = json.loads(Path(proposal).read_text())
        except (OSError, ValueError):
            pass
    return write(
        output,
        dict(
            run=meta["run_id"],
            mode=data["mode"],
            research_only=True,
            snapshots=view,
            paired=pairs,
            narrative=narrative(meta["run_id"], str(last.name.date()), last, proposal_data),
            trials=compare_signals(market, features).to_dict("records"),
        ),
    )
