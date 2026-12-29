"""Public close-only bulletin. Deliberately independent of the FullA model."""

from datetime import datetime, timedelta, date
from zoneinfo import ZoneInfo
from pathlib import Path
import os
import json
import statistics
import math
from urllib.request import urlopen
from concurrent.futures import ThreadPoolExecutor

TZ = ZoneInfo("Asia/Shanghai")
CODES = {
    "sh000300": "沪深 300",
    "sh000905": "中证 500",
    "sh000852": "中证 1000",
    "sh000016": "上证 50",
    "sz399006": "创业板指",
    "sh000001": "上证综指",
}


def save(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not isinstance(value, str):
        value = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)
    path.write_text(value.rstrip() + "\n", encoding="utf-8")


def post(root, md, data, period="daily"):
    root = Path(root)
    day = date.fromisoformat(data["day"])
    suffix = {
        "daily": day.strftime("%Y/%m/%d"),
        "weekly": day.strftime("%G-W%V"),
        "monthly": day.strftime("%Y-%m"),
    }[period]
    prior = root / "latest/market.json"
    if period == "daily" and prior.exists():
        previous = json.loads(prior.read_text())
        if previous["day"] > data["day"] or (
            previous["day"] == data["day"]
            and previous["status"] == "verified"
            and data["status"] != "verified"
        ):
            raise ValueError("cannot replace newer report")
    save(root / period / (suffix + ".md"), md)
    if period != "daily":
        save(root / "latest" / (period + ".md"), md)
        return
    save(root / "latest/market.md", md)
    save(root / "latest/market.json", data)
    save(
        root / "latest/status.json",
        {k: data[k] for k in ("day", "status", "source", "checked_at", "research_only")},
    )
    save(
        root / "README.md",
        "[日报归档](daily) · [周报](weekly) · [月报](monthly) · [运行状态](latest/status.json) · [机器摘要](latest/market.json)\n\n"
        + md,
    )


def fetch(code):
    urls = [
        "https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get",
        "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get",
    ]
    for url in urls:
        try:
            with urlopen(url + "?param=" + code + ",day,,,100,qfq", timeout=16) as response:
                data = json.load(response)["data"][code]
            rows = data.get("day") or data["qfqday"]
            prices = {date.fromisoformat(x[0]): float(x[2]) for x in rows}
            if len(prices) == len(rows) and all(p > 0 and math.isfinite(p) for p in prices.values()):
                return prices
        except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError):
            continue
    return {}


def calculate(prices, now, expected=None):
    cutoff = now.date() if now.hour >= 16 else now.date() - timedelta(days=1)
    axis = sorted(d for d in prices["sh000300"] if d <= cutoff)
    if not expected:
        # If the exchange calendar is unavailable, never accept a previous weekday
        # on the assumption that a missing close is a holiday.
        while cutoff.weekday() >= 5:
            cutoff -= timedelta(days=1)
        expected = cutoff.isoformat()
    if not axis or axis[-1].isoformat() != expected:
        raise ValueError("public quotes do not match completed session")
    if len(axis) < 61:
        raise ValueError("insufficient or stale index data")
    result = {}
    for code, series in prices.items():
        if (
            not set(axis[-61:]) <= series.keys()
            or max((d for d in series if d <= cutoff), default=None) != axis[-1]
        ):
            continue
        p = [series[d] for d in axis[-61:]]
        changes = [b / a - 1 for a, b in zip(p, p[1:])]
        result[code] = {
            "name": CODES[code],
            **{str(n): p[-1] / p[-1 - n] - 1 for n in (1, 5, 20, 60)},
            "vol20": statistics.stdev(changes[-20:]),
            "from_high": p[-1] / max(p[-20:]) - 1,
        }
    if "sh000300" not in result or "sh000852" not in result or len(result) < 3:
        raise ValueError("missing aligned index data")
    return axis[-1].isoformat(), result


def brief(root, period="daily"):
    now = datetime.now(TZ)
    with ThreadPoolExecutor(4) as pool:
        prices = dict(zip(CODES, pool.map(fetch, CODES)))
    expected = os.environ.get("EXPECTED_DAY")
    day, rows = calculate(prices, now, expected)
    if period == "monthly" and os.environ.get("GITHUB_EVENT_NAME") == "schedule":
        if day[:7] != now.strftime("%Y-%m") or (Path(root) / "monthly" / (day[:7] + ".md")).exists():
            print("No new monthly index bulletin due.")
            return
    prior = Path(root) / "latest/market.json"
    if prior.exists() and period == "daily":
        last = json.loads(prior.read_text())
        if last["day"] > day or (last["day"] == day and last["status"] == "verified"):
            raise ValueError("refuse to overwrite a newer or verified report")
        if (
            period == "daily"
            and last["day"] == day
            and last.get("format_version") == 2
            and last.get("indices") == rows
            and (Path(root) / "latest/status.json").is_file()
            and last.get("status") == "index_only"
            and json.loads((Path(root) / "latest/status.json").read_text())
            == {k: last[k] for k in ("day", "status", "source", "checked_at", "research_only")}
            and (Path(root) / "latest/market.md").is_file()
            and (Path(root) / "latest/market.md").read_text().startswith("# " + day)
        ):
            print((Path(root) / "latest/market.md").read_text())
            return
    delta = rows["sh000852"]["1"] - rows["sh000300"]["1"]
    label = {"daily": "收盘简报", "weekly": "周度回顾", "monthly": "月度回顾"}[period]
    lines = [
        f"# {day}　{label} · 公开指数版",
        "",
        "> 仅供研究。本页使用公开指数行情。个股风格、行业分析与风险模型仅在独立的 Drive 研究流程中生成。",
        "",
        f"中证 1000 当日相对沪深 300 为 **{delta * 100:+.2f} 个百分点**。以下按当日涨跌幅排序。",
        "",
        "|指数|当日|近 5 日|近 20 日|近 60 日|20 日日波动|距 20 日收盘高点|",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for v in sorted(rows.values(), key=lambda x: -x["1"]):
        lines.append(
            "|"
            + v["name"]
            + "|"
            + "|".join(f"{v[k]:.2%}" for k in ("1", "5", "20", "60", "vol20", "from_high"))
            + "|"
        )
    missing = [v for k, v in CODES.items() if k not in rows]
    if missing:
        lines += ["", "缺少可对齐数据的指数有 " + "、".join(missing)]
    lines += [
        "",
        f"来源为腾讯行情日线，上海时间 {now:%Y-%m-%d %H:%M} 查询。表中日期已按应到收盘日核对。",
    ]
    if period != "daily":
        n = "5" if period == "weekly" else "20"
        lines += [
            "",
            f"近 {n} 个交易日中证 1000 相对沪深 300 为 {(rows['sh000852'][n] - rows['sh000300'][n]) * 100:+.2f} 个百分点。",
        ]
    md = "\n".join(lines)
    post(
        root,
        md,
        {
            "schema": "index-brief/1",
            "format_version": 2,
            "day": day,
            "indices": rows,
            "status": "index_only",
            "source": "Tencent",
            "checked_at": now.isoformat(),
            "research_only": True,
        },
        period,
    )
    print(md)


if __name__ == "__main__":
    mode = os.environ["MODE"]
    if mode not in ("daily", "weekly", "monthly"):
        raise ValueError("unknown public report")
    brief(Path("reports"), mode)
