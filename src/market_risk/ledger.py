"""Reconcile cash, positions, trading and P&L without any account writes."""

from pathlib import Path
import numpy as np
import pandas as pd
from .release import digest, dump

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


def reconcile(root, out, tolerance=0.01, fee_bps=None):
    root, out = Path(root), Path(out)
    if not np.isfinite(tolerance) or tolerance <= 0:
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
    err["cash_start"] = (
        c.cash_before_execution
        - c.dividends
        - c.other_cash_flow
        - c.cash.shift(fill_value=(c.cash_before_execution - c.dividends - c.other_cash_flow).iloc[0])
    )
    err["cash_end"] = c.cash - c.cash_before_execution - signed + explicit
    err["nav_continuity"] = p.nav_open - p.nav_close.shift(fill_value=p.nav_open.iloc[0])
    err["net_return"] = p.nav_close - p.nav_open * (1 + p.net_return) - c.other_cash_flow
    err["cost_bridge"] = (p.gross_return - p.net_return) * p.nav_open - explicit - implicit
    if "order_id" in t and t.duplicated(["trade_date", "security_code", "order_id"]).any():
        raise ValueError("duplicate fills, aggregate orders before import")
    if not np.isfinite(err).all().all():
        raise ValueError("invalid reconciliation")
    invalid = h[(h.shares != 0) & ~(h.close_price > 0)]
    broken = (err.abs().max(axis=1) > tolerance) | err.index.isin(invalid.trade_date)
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
    out.mkdir(parents=True, exist_ok=False)
    if fee_bps is not None:
        if not np.isfinite(fee_bps) or fee_bps < 0:
            raise ValueError("invalid fee scenario")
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
    err.assign(failed=broken).to_csv(out / "differences.csv")
    exposure.to_csv(out / "tracking_groups.csv")
    pd.DataFrame(
        {
            "cash": c.cash,
            "equity": equity,
            "dividends": c.dividends,
            "external_flow": c.other_cash_flow,
            "explicit": explicit,
            "implicit": implicit,
            "net_pnl": p.nav_close - p.nav_open - c.other_cash_flow,
        }
    ).to_csv(out / "bridge.csv")
    dump(out / "reconciliation.json", result)
    return result


def expand(positions, components, output):
    """Resolve one level of dated ETF constituents. Unknown mass is never renormalized."""
    w = pd.read_csv(positions, dtype={"symbol": str, "book": str})
    look = pd.read_csv(components, dtype={"fund": str, "symbol": str})
    w["date"] = pd.to_datetime(w.date)
    for k in ("effective", "published"):
        look[k] = pd.to_datetime(look[k])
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
    for v in w.itertuples():

        def emit(symbol, value, kind):
            rows.append([v.date, v.book, symbol, v.weight * value, kind])

        if v.kind != "fund":
            emit(v.symbol, 1.0, v.kind)
            continue
        pool = look[(look.fund == v.symbol) & (look.published < v.date) & (look.effective <= v.date)]
        pool = pool[pool.effective == pool.effective.max()]
        pool = pool[pool.published == pool.published.max()]
        if pool.weight.sum() > 1 + 1e-9:
            raise ValueError("constituents overweight")
        if not pool.empty and (v.date - pool.effective.max()).days > 120:
            pool = pool.iloc[:0]
        for a in pool.itertuples():
            emit(a.symbol, a.weight, "stock")
        if (miss := 1 - pool.weight.sum()) > 1e-10:
            emit(v.symbol, miss, "unknown")
    resolved = pd.DataFrame(rows, columns=["date", "book", "symbol", "weight", "kind"])
    resolved = resolved.groupby(["date", "book", "symbol", "kind"], as_index=False).weight.sum()
    out = Path(output)
    out.parent.mkdir(exist_ok=True, parents=True)
    resolved.to_csv(out, index=False, mode="x")
    return {
        "status": "partial" if (resolved.kind == "unknown").any() else "ok",
        "rows": len(resolved),
        "unknown_max_weight": float(
            resolved[resolved.kind == "unknown"].groupby(["date", "book"]).weight.sum().max()
        )
        if (resolved.kind == "unknown").any()
        else 0,
    }
