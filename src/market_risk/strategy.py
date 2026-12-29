"""Separate simulation accounts, timing and joint liquidity diagnostics."""

from pathlib import Path
import json
import numpy as np
import pandas as pd
from .context import clock, number, load_rows
from .release import verify, clean, digest
from .validation import block_test


def write(output, value):
    body = json.dumps(clean(value), ensure_ascii=False, allow_nan=False, indent=2)
    with Path(output).open("x") as f:
        f.write(body)
    return {"output": str(output), "research_only": True}


def matrix(run, source, output, ledger=None):
    manifest = verify(run)
    data = pd.read_csv(Path(run) / "market.csv").set_index("date")
    following = dict(zip(data.index, data.index[1:]))
    bridge = None
    if ledger:
        receipt = json.loads((Path(ledger) / "reconciliation.json").read_text())
        if receipt.get("bridge_sha256") != digest(Path(ledger) / "bridge.csv"):
            raise ValueError("unverified bridge")
        bridge = pd.read_csv(Path(ledger) / "bridge.csv").set_index("trade_date")
        if (
            receipt["status"] != "ok"
            or receipt["fail_days"]
            or bridge.failed.any()
            or bridge.index.has_duplicates
        ):
            raise ValueError("unreconciled ledger")
    rows = []
    for r in load_rows(source):
        day = r["date"]
        signal = r["environment_date"]
        if following.get(signal) != day:
            raise ValueError("require preceding market session")
        status = r["status"]
        if status not in ("filled", "cash", "rejected", "delayed", "missing"):
            raise ValueError("invalid execution status")
        available = clock(r["signal_at"])
        start = clock(r["start"])
        end = clock(r["end"])
        from zoneinfo import ZoneInfo

        zone = ZoneInfo("Asia/Shanghai")
        local = start.astimezone(zone)
        if (
            not available <= start < end
            or local.date().isoformat() != day
            or local.hour * 60 + local.minute < 570
            or end.astimezone(zone).date() != local.date()
        ):
            raise ValueError("signal or holding clock mismatch")
        if available < clock(signal + "T20:00:00+08:00"):
            raise ValueError("future environment")
        portfolio = base = None
        if status in ("filled", "cash"):
            portfolio = number(r["gross"])
            base = number(r["baseline"])
            if bridge is not None:
                if start != clock(day + "T09:30:00+08:00") or end != clock(day + "T15:00:00+08:00"):
                    raise ValueError("unmatched ledger hours")
                if day not in bridge.index or not r.get("cash_open") or not r.get("close_valuation"):
                    raise ValueError("unmatched ledger window")
                if not np.isclose(
                    bridge.at[day, "equity"]
                    - bridge.at[day, "valuation_and_trading"]
                    + bridge.at[day, "trade_flow"],
                    0,
                    atol=0.01,
                ):
                    raise ValueError("prior holdings require intraday ledger")
                portfolio = bridge.at[day, "net_pnl"] / bridge.at[day, "nav_open"]
                base = number(r["net_baseline"])
            if min(portfolio, base) <= -1:
                raise ValueError("invalid return")
        edge = portfolio - base if portfolio is not None else None
        residual = (
            edge - sum(number(v) for v in r.get("effects", {}).values()) if edge is not None else None
        )
        state = data.loc[signal]
        rows.append(
            dict(
                strategy=r["strategy"],
                version=r["version"],
                date=day,
                status=status,
                pressure=state.pressure,
                rotation=state.rotation,
                environment=state.get("risk_alert", "未知"),
                portfolio=portfolio,
                baseline=base,
                edge=edge,
                unexplained=residual,
            )
        )
    x = pd.DataFrame(rows)
    keys = ["strategy", "version"]
    if x.empty or x.duplicated(keys + ["date"]).any():
        raise ValueError("empty or duplicate strategy date")
    if ledger and len(x[keys].drop_duplicates()) != 1:
        raise ValueError("one ledger per account version")
    cells = []
    for group, g in x.sort_values("date").groupby(keys + ["pressure", "rotation", "environment"]):
        v = g.edge.dropna().to_numpy(dtype=float)
        n, mean, low, high, _ = block_test(v, np.random.default_rng(31))
        cells.append(
            dict(
                zip(keys + ["pressure", "rotation", "environment"], group),
                expected=len(g),
                n=n,
                statuses=g.status.value_counts().to_dict(),
                insufficient=n < 30,
                edge=mean,
                lower95=low,
                upper95=high,
                worst=g.loc[g.edge.notna()].sort_values("edge").head(3).date.tolist(),
            )
        )
    return write(
        output,
        dict(
            run=manifest["run_id"],
            basis="reconciled_net" if ledger else "gross",
            replay_only=True,
            cells=cells,
            observations=rows,
        ),
    )


def joint(source, output):
    """Input sells are shares. Daily symbol capacity is shared across independent accounts."""
    model = json.loads(Path(source).read_text())
    seen = set()
    by_symbol = {}
    for r in model["positions"]:
        book, s = r["book"], r["symbol"]
        if (book, s) in seen:
            raise ValueError("duplicate position")
        seen.add((book, s))
        if number(r["shares"]) <= 0 or number(r["price"]) <= 0:
            raise ValueError("nonpositive holding")
        by_symbol.setdefault(s, []).append(r)
    if not seen:
        raise ValueError("no positions")
    results = []
    for symbol, rows in by_symbol.items():
        spec = model["instruments"][symbol]
        impact = spec["shocks"]
        if len({x["id"] for x in impact}) != len(impact):
            raise ValueError("duplicate shock")
        shock = sum(number(v["return"]) for v in impact)
        if shock <= -1:
            raise ValueError("invalid shock")
        limits = spec["sessions"]
        if len(limits) != 10:
            raise ValueError("require ten capacity sessions")
        remain = sum(r["shares"] for r in rows)
        total = remain
        left = {}
        for i, session in enumerate(limits, 1):
            capacity = number(session["capacity_shares"])
            if capacity < 0 or session["status"] not in ("suspended", "limit_down", "open", "unknown"):
                raise ValueError("invalid liquidity")
            if session["status"] == "open":
                remain = max(0, remain - capacity)
            if i in (1, 3, 5, 10):
                left[i] = remain / total
        for r in rows:
            fx = None
            if r["currency"] == model["base"]:
                fx = 0
            elif r.get("fx"):
                rate = r["fx"]
                if rate["pair"] != r["currency"] + "/" + model["base"]:
                    raise ValueError("wrong FX direction")
                at = clock(model["as_of"])
                if clock(rate["observed_at"]) <= at < clock(rate["expires"]):
                    fx = number(rate["return"])
                    if fx <= -1:
                        raise ValueError("invalid FX return")
            results.append(
                dict(
                    book=r["book"],
                    symbol=symbol,
                    local_return=shock,
                    fx_return=fx,
                    cross=shock * fx if fx is not None else None,
                    base_return=shock + fx + shock * fx if fx is not None else None,
                    local_pnl=r["price"] * r["shares"] * shock,
                    remaining_shares={i: v * r["shares"] for i, v in left.items()},
                    uncertain_capacity=any(t["status"] == "unknown" for t in limits),
                )
            )
    return write(
        output,
        dict(
            research_only=True,
            assumption="pro_rata_no_replenishment",
            fx_complete=all(r["fx_return"] is not None for r in results),
            positions=results,
        ),
    )
