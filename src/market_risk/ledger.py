"""Reconcile cash, positions, trading and P&L without any account writes."""

from pathlib import Path
from itertools import combinations
import numpy as np
import pandas as pd
from .release import digest, dump
from .net_pnl import optional, security_bridge, linked_periods, factor_bridge

FEES = ["commission", "exchange_fee", "tax", "slippage_cost", "impact_cost", "premium_discount_cost"]


def read_table(root, name, fields):
    path = root / (name + ".parquet")
    if not path.is_file():
        path = root / (name + ".csv")
    x = (
        pd.read_parquet(path)
        if path.suffix == ".parquet"
        else pd.read_csv(path, dtype={"security_code": str})
    )
    if missing := set(["trade_date", *fields]) - set(x):
        raise ValueError(f"{name} missing {sorted(missing)}")
    x["trade_date"] = pd.to_datetime(x.trade_date, errors="raise")
    if x[["trade_date", *[k for k in fields if k != "close_price"]]].isna().any().any():
        raise ValueError(name + " null fields")
    for key in fields:
        if key not in ("security_code", "side"):
            x[key] = pd.to_numeric(x[key], errors="raise")
            if not np.isfinite(x[key].dropna()).all():
                raise ValueError(name + " invalid number")
    return x.sort_values("trade_date"), digest(path)


def reconcile(root, out, tolerance=0.01, fee_bps=None, start=None, end=None, panel=None):
    root, out = Path(root), Path(out)
    if not np.isfinite(tolerance) or not 0 < tolerance <= 0.01:
        raise ValueError("invalid tolerance")
    hashes = {}

    def table(name, fields):
        df, hashes[name] = read_table(root, name, fields)
        return df

    c = table(
        "cash_ledger", ["cash", "cash_before_execution", "fees", "dividends", "other_cash_flow", "nav"]
    ).set_index("trade_date")
    p = table("daily_portfolio_pnl", ["nav_open", "nav_close", "gross_return", "net_return"]).set_index(
        "trade_date"
    )
    h = table("holdings", ["security_code", "market_value", "shares", "close_price"])
    t = table(
        "trade_ledger",
        ["security_code", "side", "filled_notional", "execution_price", "filled_shares", *FEES],
    )
    if (
        c.empty
        or c.index.has_duplicates
        or not c.index.equals(p.index)
        or h.duplicated(["trade_date", "security_code"]).any()
    ):
        raise ValueError("ledger axes")
    if (
        not t.side.isin(["buy", "sell"]).all()
        or (t[["filled_shares", "filled_notional", *FEES]] < 0).any().any()
    ):
        raise ValueError("unsigned trade quantities and expenses required")
    if not t.trade_date.isin(p.index).all() or not h.trade_date.isin(p.index).all():
        raise ValueError("outside NAV calendar")

    if (p[["nav_open", "nav_close"]] <= 0).any().any() or (h[["market_value", "shares"]] < 0).any().any():
        raise ValueError("require positive NAV and long positions")
    interest = optional(c, "cash_interest")
    financing = optional(c, "financing_cost")
    absolute = "benchmark_return" not in p
    benchmark = optional(p, "benchmark_return")
    if (financing < 0).any() or (benchmark <= -1).any():
        raise ValueError("invalid financing or benchmark")
    if (
        (start is not None and pd.Timestamp(start) not in c.index)
        or (end is not None and pd.Timestamp(end) not in c.index)
        or c.loc[start:end].empty
    ):
        raise ValueError("require exact attribution dates")

    def daily(frame, column):
        return column.groupby(frame.trade_date).sum().reindex(c.index, fill_value=0.0)

    err = pd.DataFrame(index=c.index)
    equity = daily(h, h.market_value)
    explicit = daily(t, t[FEES[:3]].sum(axis=1))
    implicit = daily(t, t[FEES[3:]].sum(axis=1))
    signed = daily(t, t.filled_notional.where(t.side == "sell", -t.filled_notional))
    err["nav_holdings"] = p.nav_close - c.cash - equity
    err["cash_nav"] = p.nav_close - c.nav
    err["position_prices"] = daily(h, (h.market_value - h.shares * h.close_price).abs())
    err["trade_prices"] = daily(t, (t.filled_notional - t.execution_price * t.filled_shares).abs())
    err["fees"] = c.fees - explicit - implicit
    initial = c.cash_before_execution - c.dividends - c.other_cash_flow - interest + financing
    err["cash_start"] = initial - c.cash.shift(fill_value=initial.iloc[0])
    err["cash_end"] = c.cash - c.cash_before_execution - signed + explicit
    err["nav_continuity"] = p.nav_open - p.nav_close.shift(fill_value=p.nav_open.iloc[0])
    err["net_return"] = p.nav_close - p.nav_open * (1 + p.net_return) - c.other_cash_flow
    err["cost_bridge"] = (p.gross_return - p.net_return) * p.nav_open - explicit - implicit
    securities = security_bridge(h, t, p.index)
    share_gap = securities.share_gap.abs().groupby(level=0).sum().reindex(c.index, fill_value=0)
    # A ledger may begin with an invested account. No independent opening positions on day one.
    opening_equity = p.nav_open.iloc[0] - initial.iloc[0]
    if abs(opening_equity) > tolerance:
        share_gap.iloc[0] = np.nan
        securities.loc[
            securities.index.get_level_values(0) == c.index[0],
            ["marked_pnl", "share_gap", "opening_shares", "opening_market_value"],
        ] = np.nan
    marked = equity - equity.shift(fill_value=opening_equity) + signed
    effects = pd.DataFrame(
        {
            "valuation_and_trading_before_cost": marked + implicit,
            "dividends": c.dividends,
            "interest": interest,
            "financing": -financing,
        }
    )
    for key in FEES:
        effects[key] = -daily(t, t[key])
    net = p.nav_close - p.nav_open - c.other_cash_flow
    effects["unexplained"] = net - effects.sum(axis=1)
    err["unexplained"] = effects.unexplained
    if "order_id" in t and t.duplicated(["trade_date", "security_code", "order_id"]).any():
        raise ValueError("duplicate fills, aggregate orders before import")
    if not np.isfinite(err).all().all():
        raise ValueError("invalid reconciliation")
    invalid = h[(h.shares != 0) & ~(h.close_price > 0)]
    broken = (
        (err.abs().max(axis=1) > tolerance)
        | err.index.isin(invalid.trade_date)
        | (share_gap > 1e-8)
        | (net <= -p.nav_open)
    )
    groups = (
        h["tracking_index_id"].fillna("unknown")
        if "tracking_index_id" in h
        else pd.Series("unknown", index=h.index)
    )
    exposure = (
        h.groupby(["trade_date", groups.rename("group")])
        .market_value.sum()
        .unstack(fill_value=0.0)
        .reindex(p.index, fill_value=0.0)
        .div(p.nav_close, axis=0)
    )
    exposure["cash_weight"] = c.cash / p.nav_close
    result = {
        "status": "fail" if broken.any() else "ok",
        "net_attribution": "blocked" if broken.any() else "available",
        "benchmark": "statement" if "benchmark_return" in p else "unavailable",
        "opening_positions_verified": bool(abs(opening_equity) <= tolerance),
        "share_mismatch_days": int((share_gap > 1e-8).sum()),
        "sessions": len(c),
        "trades": len(t),
        "holding_rows": len(h),
        "first": str(c.index.min().date()),
        "last": str(c.index.max().date()),
        "tolerance": tolerance,
        "max_abs": err.abs().max().to_dict(),
        "unpriced": len(invalid),
        "fail_days": int(broken.sum()),
        "input_hashes": hashes,
        "scope": "statement consistency; groups are index labels, not constituent holdings",
    }
    if fee_bps is not None and (not np.isfinite(fee_bps) or fee_bps < 0):
        raise ValueError("invalid fee scenario")
    if not result["opening_positions_verified"]:
        result["status"] = "fail"
        result["net_attribution"] = "blocked"
        result["opening_exception"] = "initial account must start from cash"
        broken.iloc[0] = True
        result["fail_days"] = int(broken.sum())
    linked = (
        None
        if broken.any()
        else linked_periods(effects, p.nav_open, benchmark, start, end, absolute=absolute)
    )
    factor = None
    if panel is not None:
        hashes["panel"] = digest(panel)
        result["net_factors"] = "blocked"
        if linked and not absolute:
            try:
                decomposition = factor_bridge(panel, securities, effects, p.nav_open, benchmark, start, end)
                target = (net - benchmark * p.nav_open).loc[decomposition.index]
                if not np.allclose(decomposition.sum(axis=1), target, atol=tolerance, rtol=0):
                    raise ValueError("factor net bridge mismatch")
                factor = linked_periods(decomposition, p.nav_open, benchmark, start, end, active=True)
                result["net_factors"] = "available"
            except (ValueError, KeyError, np.linalg.LinAlgError) as exc:
                result["status"] = "partial"
                result["factor_exception"] = str(exc)
    out.mkdir(parents=True, exist_ok=False)
    if fee_bps is not None:
        alt = t.filled_notional * fee_bps / 10000 + t.tax
        diff = explicit - daily(t, alt)
        gap = err.cash_end - diff
        result["diagnostic_only"] = {
            "fee_bps": fee_bps,
            "original_cash_exceptions": int((err.cash_end.abs() > tolerance).sum()),
            "remaining_cash_exceptions": int((gap.abs() > tolerance).sum()),
            "max_residual": float(gap.abs().max()),
        }
        pd.DataFrame(
            {
                "reported": explicit,
                "scenario": daily(t, alt),
                "difference": diff,
                "cash_gap": err.cash_end,
                "residual": gap,
            }
        ).to_csv(out / "fee_diagnostic.csv")
        trades = t.copy()
        trades["explicit_difference"] = trades.commission + trades.exchange_fee + trades.tax - alt
        trades.loc[trades.explicit_difference.abs() > tolerance].to_csv(
            out / "fee_exceptions.csv", index=False
        )
    invalid.to_csv(out / "unpriced.csv", index=False)
    securities.to_csv(out / "security_bridge.csv")
    err.assign(share_gap=share_gap, failed=broken).to_csv(out / "differences.csv")
    exposure.to_csv(out / "tracking_groups.csv")
    pd.DataFrame(
        {
            "cash": c.cash,
            "equity": equity,
            "dividends": c.dividends,
            "external_flow": c.other_cash_flow,
            "explicit": explicit,
            "implicit": implicit,
            "net_pnl": net,
            "nav_open": p.nav_open,
            "nav_close": p.nav_close,
            "trade_flow": signed,
            "valuation_and_trading": marked,
            "benchmark_return": np.nan if absolute else benchmark,
            **{k: effects[k] for k in effects if k != "dividends"},
            "failed": broken,
        }
    ).to_csv(out / "bridge.csv")
    result["bridge_sha256"] = digest(out / "bridge.csv")
    if factor is not None:
        decomposition.to_csv(out / "net_factor_effects_cny.csv")
        dump(
            out / "net_factors.json",
            dict(research_only=True, benchmark=result["benchmark"], input_hashes=hashes, **factor),
        )
    if linked is not None:
        dump(
            out / "net_attribution.json",
            dict(research_only=True, benchmark=result["benchmark"], input_hashes=hashes, **linked),
        )
    dump(out / "reconciliation.json", result)
    return result


def expand(positions, components, output, audit=None):
    """Resolve nested dated ETF constituents and retain unresolved mass."""
    w = pd.read_csv(positions, dtype={"symbol": str, "book": str})
    look = pd.read_csv(components, dtype={"fund": str, "symbol": str})
    if w.empty:
        raise ValueError("empty positions")
    if "kind" not in look:
        look["kind"] = "stock"
    if "source" not in look:
        look["source"] = "disclosure"
    if (
        not look.kind.isin(["stock", "cash", "fund"]).all()
        or not look.source.isin(["disclosure", "index_proxy"]).all()
    ):
        raise ValueError("unknown constituent type or source")
    w["date"] = pd.to_datetime(w.date)
    for k in ("effective", "published"):
        look[k] = pd.to_datetime(look[k])
    if "observed" in look:
        look["observed"] = pd.to_datetime(look.observed)
    else:
        look["observed"] = look.published
    if (
        w.duplicated(["date", "book", "symbol"]).any()
        or look.duplicated(["fund", "effective", "published", "symbol"]).any()
    ):
        raise ValueError("duplicate weight")
    for frame in (w, look):
        if frame.isna().any().any() or not np.isfinite(frame.weight).all() or (frame.weight < 0).any():
            raise ValueError("invalid inputs")
    if not np.allclose(w.groupby(["date", "book"]).weight.sum(), 1, rtol=0, atol=1e-8):
        raise ValueError("book total")
    if not w.kind.isin(["fund", "stock", "cash"]).all():
        raise ValueError("unknown position type")
    rows = []
    funds = dict(tuple(look.groupby("fund")))

    def visit(date, book, symbol, kind, weight, path=(), evidence=(), proxy=False, reason=""):
        if not weight:
            return
        if kind == "fund":
            pool = funds.get(symbol, look.iloc[:0])
            pool = pool[(pool.published < date) & (pool.observed < date) & (pool.effective <= date)]
            pool = pool[pool.effective == pool.effective.max()]
            pool = pool[pool.published == pool.published.max()]
            if symbol in path:
                raise ValueError("cyclic fund holding")
            if len(path) >= 12:
                raise ValueError("fund nesting exceeds limit")
            if pool.weight.sum() > 1 + 1e-9:
                raise ValueError("constituents overweight")
            if pool.empty:
                reason = "undisclosed"
            elif (date - pool.effective.max()).days > 120:
                reason = "stale"
            else:
                trail = (
                    *evidence,
                    f"{symbol}@{pool.effective.max().date()}/{pool.published.max().date()}/{pool.observed.max().date()}",
                )
                for a in pool.itertuples():
                    visit(
                        date,
                        book,
                        a.symbol,
                        a.kind,
                        weight * a.weight,
                        (*path, symbol),
                        trail,
                        proxy or a.source == "index_proxy",
                    )
                weight *= 1 - pool.weight.sum()
                if weight <= 1e-12:
                    return
                reason = "partial"
                evidence = trail
            kind = "unknown"
        rows.append(
            (
                date,
                book,
                symbol,
                weight,
                kind,
                ">".join((*path, symbol)),
                len(path),
                ";".join(evidence),
                proxy,
                reason,
            )
        )

    for v in w.itertuples():
        visit(v.date, v.book, v.symbol, v.kind, v.weight)
    trace = pd.DataFrame(
        rows,
        columns=[
            "date",
            "book",
            "symbol",
            "weight",
            "kind",
            "path",
            "depth",
            "effective_published_observed",
            "proxy",
            "reason",
        ],
    )
    resolved = trace.groupby(["date", "book", "symbol", "kind"], as_index=False).weight.sum()
    if not np.allclose(resolved.groupby(["date", "book"]).weight.sum(), 1, rtol=0, atol=1e-8):
        raise ValueError("unbalanced look-through")
    out = Path(output)
    if out.exists() or out.is_symlink():
        raise FileExistsError(output)
    if audit is not None:
        folder = Path(audit)
        folder.mkdir(parents=True, exist_ok=False)
        trace.to_csv(folder / "paths.csv", index=False)
        _overlaps(w, resolved).to_csv(folder / "overlaps.csv", index=False)
    out.parent.mkdir(exist_ok=True, parents=True)
    resolved.to_csv(out, index=False, mode="x")
    unknown = resolved[resolved.kind == "unknown"]
    return {
        "status": "partial" if not unknown.empty or trace.proxy.any() else "ok",
        "rows": len(resolved),
        "unknown_max_weight": float(unknown.groupby(["date", "book"]).weight.sum().max())
        if not unknown.empty
        else 0,
        "proxy_max_weight": float(
            trace.weight.where(trace.proxy, 0).groupby([trace.date, trace.book]).sum().max()
        ),
        "max_depth": int(trace.depth.max()),
    }


def _overlaps(original, resolved):
    def positions(frame, kind):
        return frame[frame.kind == kind].set_index("symbol").weight

    def overlap(a, b):
        return pd.concat([a, b], axis=1).fillna(0).min(axis=1).sum()

    rows = []
    for date, group in resolved.groupby("date"):
        raw = original[original.date == date]
        for (a, x), (b, y) in combinations(group.groupby("book"), 2):
            direct = overlap(positions(raw[raw.book == a], "stock"), positions(raw[raw.book == b], "stock"))
            total = overlap(positions(x, "stock"), positions(y, "stock"))
            rows.append(
                (
                    date,
                    a,
                    b,
                    direct,
                    total,
                    max(total - direct, 0),
                    positions(x, "unknown").sum(),
                    positions(y, "unknown").sum(),
                )
            )
    return pd.DataFrame(
        rows,
        columns=[
            "date",
            "book_a",
            "book_b",
            "direct_overlap",
            "resolved_overlap",
            "hidden_overlap",
            "unknown_a",
            "unknown_b",
        ],
    )
