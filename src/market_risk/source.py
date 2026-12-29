"""Read-only adapter for local historical Parquet snapshots. No source repository imports."""

from pathlib import Path
import json
from datetime import timedelta
import pandas as pd
from .enrich import dividends, macro


def _daily(path, cols, dates):
    if not path.exists():
        return pd.DataFrame(index=dates, columns=cols, dtype=float)
    x = pd.read_parquet(path)
    x.index = pd.to_datetime(x.trade_date)
    if x.index.has_duplicates:
        raise ValueError(f"duplicate dates in {path}")
    return x.reindex(index=dates, columns=cols).apply(pd.to_numeric, errors="coerce")


def financial(path, dates):
    fields = ["netprofit_yoy", "roe", "assets_yoy", "debt_to_assets", "ocf_to_profit", "assets_turn"]
    if not path.exists():
        return pd.DataFrame(index=dates, columns=fields, dtype=float)
    x = pd.read_parquet(path, columns=["pub_date", "stat_date", *fields]).dropna(
        subset=["pub_date", "stat_date"]
    )
    for name in ["pub_date", "stat_date"]:
        x[name] = pd.to_datetime(x[name].astype(str), format="mixed")
    x = x.drop_duplicates().sort_values(["pub_date", "stat_date"])
    if x.duplicated(["pub_date", "stat_date"]).any():
        raise ValueError("ambiguous financial revisions")
    x = x[x.stat_date <= x.pub_date]
    x = x[x.stat_date == x.stat_date.cummax()]
    x = x.drop_duplicates("pub_date", keep="last").set_index("pub_date")
    # Release time within the day is unavailable. Use only earlier calendar days.
    return (
        x[fields]
        .reindex(dates - timedelta(days=1), method="ffill", tolerance=timedelta(days=190))
        .set_axis(dates)
    )


def prepare(root, output, start, end, universe="csi1000", isolate_dividend_conflicts=False):
    root = Path(root)
    if Path(output).exists() or Path(output).with_suffix(".source.json").exists():
        raise FileExistsError(output)
    if Path(output).suffix != ".parquet":
        raise ValueError("expected parquet destination")
    base = root / "tushare"
    calendar = (
        pd.read_parquet(root / "benchmark/benchmark_hs300.parquet").set_index("trade_date").sort_index()
    )
    dates = calendar.loc[start:end].index
    if dates.empty or dates[-1] != pd.Timestamp(end) or dates.has_duplicates:
        raise ValueError("end must be a covered HS300 session")
    market = calendar.pct_chg.reindex(dates) / 100
    if universe == "csi1000":
        w = pd.read_parquet(base / "index_weight/csi1000_pit.parquet")
        w = w.pivot(index="snapshot_date", columns="stock_code", values="weight").sort_index()
        w = w.reindex(dates, method="ffill", tolerance=timedelta(days=45)) / 100
        symbols = list(w.columns[w.notna().any()])
    else:
        symbols = sorted(
            p.stem.replace("_", ".")
            for p in (root / "stocks").glob("??_[0-9][0-9][0-9][0-9][0-9][0-9].parquet")
        )
    sectors = pd.read_parquet(root / "industry_pit/sw2021_membership_intervals.parquet")
    sw = dict(tuple(sectors.groupby("ts_code")))
    rows = []
    absent = []
    isolated = []
    for sym in symbols:
        name = sym.replace(".", "_") + ".parquet"
        f = root / "stocks" / name
        if not f.exists():
            absent.append(sym)
            continue
        q = _daily(f, ["pct_change", "amount", "close", "high", "low", "open"], dates)
        q["r"] = q.pop("pct_change") / 100
        q["symbol"] = sym
        q["market"] = market
        try:
            q["dividend"] = dividends(base / "dividend" / name, dates, q.close)
        except ValueError as exc:
            if not isolate_dividend_conflicts or str(exc) != "invalid or ambiguous dividend":
                raise
            isolated.append(sym)
            q["dividend"] = float("nan")
        basics = _daily(base / "daily_basic" / name, ["total_mv", "pe_ttm", "pb", "turnover_rate_f"], dates)
        q = q.join(basics.rename(columns={"total_mv": "cap", "turnover_rate_f": "turnover"}))
        # Tushare total_mv is in ten thousand yuan. Canonical cap is yuan.
        q["cap"] *= 10000
        q = q.join(financial(base / "fina_indicator" / name, dates))
        q = q.join(_daily(base / "moneyflow" / name, ["net_mf_amount"], dates))
        q = q.join(_daily(base / "stk_limit" / name, ["up_limit", "down_limit"], dates))
        q["industry"] = pd.Series(index=dates, dtype="string")
        code = sym[3:] + "." + sym[:2].upper()
        if code in sw:
            for row in sw[code].itertuples():
                mask = (dates >= row.effective_from) & (dates <= row.effective_to)
                if q.loc[mask, "industry"].notna().any():
                    raise ValueError("industry overlap " + sym)
                q.loc[mask, "industry"] = row.l1_name
        q["weight"] = (
            w[sym].fillna(0) if universe == "csi1000" else q.cap.where(q.r.notna() & q.cap.gt(0), 0)
        )
        q["symbol"] = q.symbol.astype("string")
        q = q.astype({key: float for key in q if key not in ("industry", "symbol")})
        rows.append(q.rename_axis("date").reset_index())
    panel = pd.concat(rows, ignore_index=True)
    if universe == "all":
        panel["weight"] = panel.weight / panel.groupby("date").weight.transform("sum")
    rate = base / "shibor/all.parquet"
    if rate.exists():
        rates = pd.read_parquet(rate)
        rates.index = pd.to_datetime(rates.trade_date.astype(str))
        # Do not assume availability on observation day.
        panel["shibor_1w"] = panel.date.map(rates["1w"].reindex(dates).shift(1))
    panel = macro(panel, root, dates)
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists() or output.with_suffix(".source.json").exists():
        raise FileExistsError(output)
    panel.to_parquet(output, index=False, compression="zstd")
    meta = {
        "profile": universe,
        "clock": "published_date_only",
        "actual_receipts": False,
        "contract": {
            "version": "1.0",
            "source": "qsearch_tushare",
            "inputs": {"total_mv": "10000_CNY", "turnover_rate_f": "percentage_points"},
            "outputs": {
                "cap": "CNY",
                "turnover": "percentage_points",
                "r": "fraction",
                "amount": "1000_CNY",
                "net_mf_amount": "10000_CNY",
                "dividend": "fraction",
            },
        },
        "requested_symbols": len(symbols),
        "absent_files": absent,
        "isolated_dividends": isolated,
        "sessions": len(dates),
        "from": str(dates[0].date()),
        "through": end,
        "rows": len(panel),
        "basis": "local archived QSearch files, retrospective date reconstruction only",
    }
    output.with_suffix(".source.json").write_text(json.dumps(meta, indent=2))
    return meta
