"""Public index adapter. A download is a new receipt, never a historical release."""

import argparse
from datetime import datetime, timezone, time
import json
from pathlib import Path
from zoneinfo import ZoneInfo
import pandas as pd

TENCENT = {
    "HSI": "hkHSI",
    "HSTECH": "hkHSTECH",
    "HSCEI": "hkHSCEI",
    "SPX": "us.INX",
    "DJIA": "us.DJI",
    "IXIC": "us.IXIC",
    "NDX": "us.NDX",
    "VIX": "us.VIX",
}

MARKETS = {
    "HSTECH": ("恒生科技", "Asia/Hong_Kong", "HKD"),
    "HSCEI": ("恒生国企", "Asia/Hong_Kong", "HKD"),
    "IXIC": ("纳斯达克综合", "America/New_York", "USD"),
    "NDX": ("纳斯达克100", "America/New_York", "USD"),
    "VIX": ("VIX", "America/New_York", "USD"),
    "HSI": ("恒生指数", "Asia/Hong_Kong", "HKD"),
    "SPX": ("标普500", "America/New_York", "USD"),
    "DJIA": ("道琼斯", "America/New_York", "USD"),
    "N225": ("日经225", "Asia/Tokyo", "JPY"),
    "KOSPI200": ("韩国KOSPI200", "Asia/Seoul", "KRW"),
    "TWII": ("台湾加权", "Asia/Taipei", "TWD"),
    "AS51": ("澳大利亚标普200", "Australia/Sydney", "AUD"),
}


def normalize(frame, key, received, sessions=None, provider="AKShare/Eastmoney"):
    name, zone, currency = MARKETS[key]
    local = ZoneInfo(zone)
    values = frame[["日期", "最新价", "代码"]].copy()
    if set(values["代码"]) != {key}:
        raise ValueError("unexpected provider symbol")
    values["日期"] = pd.to_datetime(values["日期"]).dt.date
    if values["日期"].isna().any() or values["日期"].duplicated().any():
        raise ValueError("ambiguous dates")
    if sessions and sessions != sorted(set(sessions)):
        raise ValueError("invalid sessions")
    previous = dict(zip(sessions[1:], sessions)) if sessions else {}
    records = []
    for day, value, _ in values.sort_values("日期").itertuples(index=False, name=None):
        # Conservative availability guard after local close, not an exchange timestamp.
        end = datetime.combine(day, time(17), local)
        if end > received:
            continue
        if not 0 < float(value) < float("inf"):
            raise ValueError("bad index level")
        records.append(
            dict(
                kind="volatility" if key == "VIX" else "index",
                series=key,
                unit="points",
                currency=currency,
                timezone=zone,
                date=str(day),
                value=float(value),
                source=provider,
                label=name,
                as_of=end.isoformat(),
                prior_date=previous.get(str(day)),
                published_at=received.isoformat(),
                observed_at=received.isoformat(),
                clock_basis="local_17h_guard_publication_unknown_first_receipt",
            )
        )
    if not records:
        raise ValueError("no completed sessions")
    return records


def calendars_for(markets, start, end):
    import exchange_calendars as xc

    venues = {
        "Asia/Hong_Kong": "XHKG",
        "America/New_York": "XNYS",
        "Asia/Tokyo": "XTKS",
        "Asia/Seoul": "XKRX",
        "Asia/Taipei": "XTAI",
        "Australia/Sydney": "XASX",
    }
    return {
        k: xc.get_calendar(venues[MARKETS[k][1]])
        .sessions_in_range(start, end)
        .strftime("%Y-%m-%d")
        .tolist()
        for k in markets
    }


def main():
    from tools.brief import fetch

    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--markets", nargs="+", choices=MARKETS, default=list(TENCENT))
    p.add_argument("--provider", choices=["auto", "eastmoney"], default="auto")
    p.add_argument("--calendars")
    p.add_argument("--exchange-calendars", action="store_true")
    p.add_argument("--out", required=True)
    args = p.parse_args()
    calendars = json.loads(Path(args.calendars).read_text()) if args.calendars else {}
    if args.exchange_calendars:
        from datetime import timedelta

        today = datetime.now(timezone.utc).date()
        calendars = calendars_for(args.markets, str(today - timedelta(days=400)), str(today))
    output = Path(args.out)
    output.mkdir(parents=True, exist_ok=False)
    if calendars:
        (output / "calendars.json").write_text(json.dumps(calendars))
    receipts = []
    errors = {}
    for key in args.markets:
        try:
            if key in TENCENT and args.provider == "auto":
                quotes = fetch(TENCENT[key])
                if not quotes:
                    raise ValueError("missing Tencent history")
                frame = pd.DataFrame({"日期": list(quotes), "代码": key, "最新价": list(quotes.values())})
                provider = "Tencent/" + TENCENT[key]
            else:
                import akshare as ak

                frame = ak.index_global_hist_em(symbol=MARKETS[key][0])
                provider = "AKShare/Eastmoney/" + ak.__version__
            received = datetime.now(timezone.utc)
            frame.to_csv(output / (key + ".csv"), index=False)
            receipts.extend(normalize(frame, key, received, calendars.get(key), provider))
        except Exception as exc:
            errors[key] = type(exc).__name__
    (output / "quotes.json").write_text(json.dumps(receipts, ensure_ascii=False, allow_nan=False))
    status = {"rows": len(receipts), "errors": errors, "provider": args.provider}
    (output / "status.json").write_text(json.dumps(status))
    print(status)
    return 2 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
