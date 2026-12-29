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
    date_index(root)
    save(root / "latest/market.md", md)
    save(root / "latest/market.json", data)
    save(
        root / "latest/status.json",
        {k: data[k] for k in ("day", "status", "source", "checked_at", "research_only")},
    )
    save(
        root / "README.md",
        "[按日期找日报](daily/README.md) · [周报](weekly) · [月报](monthly) · [运行状态](latest/status.json) · [机器摘要](latest/market.json)\n\n"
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


REPORTS = "https://github.com/yuping322/market-risk-engine/blob/reports"


def date_index(root):
    days = []
    for path in (Path(root) / "daily").glob("????/??/??.md"):
        day = "-".join((*path.parts[-3:-1], path.stem))
        if date.fromisoformat(day).isoformat() == day:
            days.append(day)
    lines = [
        "# 按交易日查收盘简报",
        "",
        "点击日期查看当日指数版。详细研究请在自己的 Drive 搜索同名日期 PDF。",
    ]
    last = None
    for day in sorted(days, reverse=True):
        if day[:7] != last:
            lines += ["", "## " + day[:7], ""]
            last = day[:7]
        lines.append(f"[{day}]({day.replace('-', '/')}.md)　")
    save(Path(root) / "daily/README.md", "\n".join(lines))


def overview(day, rows, period):
    label = {"daily": "收盘速览", "weekly": "周度回顾", "monthly": "月度回顾"}[period]
    window = {"daily": "1", "weekly": "5", "monthly": "20"}[period]
    desc = {"1": "当日", "5": "近 5 日", "20": "近 20 日"}[window]
    ranked = sorted(rows.values(), key=lambda x: -x[window])
    strongest, weakest = ranked[0], ranked[-1]
    small, large = rows["sh000852"], rows["sh000300"]
    up = sum(r[window] > 0 for r in ranked)
    down = sum(r[window] < 0 for r in ranked)
    relative = small["5"] - large["5"]
    watch = small["5"] <= -0.05 + 1e-12 and relative <= -0.02 + 1e-12
    lines = [
        f"# {day}　{label} · 公开指数版",
        "",
        f"**{desc} {up} 涨、{down} 跌、{len(ranked) - up - down} 平**　"
        f"领跑 {strongest['name']} {strongest[window]:+.2%}　"
        f"末位 {weakest['name']} {weakest[window]:+.2%}。统计范围为 {len(ranked)} 个指数。",
        "",
        f"- **大小盘对照**　中证 1000 相对沪深 300，当日 {(small['1'] - large['1']) * 100:+.2f}、"
        f"近 5 日 {relative * 100:+.2f}、近 20 日 {(small['20'] - large['20']) * 100:+.2f} 个百分点。",
        f"- **波动与回撤**　中证 1000 近 20 日日波动 {small['vol20']:.2%}，"
        f"沪深 300 为 {large['vol20']:.2%}。两者距各自 20 日收盘高点分别为 {small['from_high']:.2%}、{large['from_high']:.2%}。",
        f"- **五日压力观察 · {'触发' if watch else '未触发'}**　中证 1000 近 5 日 {small['5']:+.2%}。"
        "跌幅至少 5% 且落后沪深 300 至少 2 个百分点才触发。仅为模拟观察。",
        "",
        f"### 指数对照　按{desc}收益排序",
        "",
        "|指数|当日|近 5 日|近 20 日|近 60 日|20 日日波动|距 20 日高点|",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for v in ranked:
        lines.append(
            "|"
            + v["name"]
            + "|"
            + "|".join(f"{v[k]:+.2%}" for k in ("1", "5", "20", "60"))
            + f"|{v['vol20']:.2%}|{v['from_high']:.2%}|"
        )
    lines += [
        "",
        "### 继续查看",
        "",
        f"[按日期找指数简报]({REPORTS}/daily/README.md) · [公开状态]({REPORTS}/latest/status.json) · "
        "[交付巡检](https://github.com/yuping322/market-risk-engine/actions/workflows/delivery-health.yml)",
        "",
        f"Drive 搜索 `00-每日看板.pdf`，查当天请打开 `01-按日查看/{day}.pdf`。"
        "先看页首交易日和版本标签。正式、观察和回放分别标注。公开指数不代表私有模型已发布。",
    ]
    return lines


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
            and last.get("format_version") == 3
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
    lines = overview(day, rows, period)
    missing = [v for k, v in CODES.items() if k not in rows]
    if missing:
        lines += ["", "缺少可对齐数据的指数有 " + "、".join(missing)]
    lines += [
        "",
        f"来源为腾讯行情日线，上海时间 {now:%Y-%m-%d %H:%M} 查询。表中日期已按应到收盘日核对。",
    ]
    md = "\n".join(lines)
    post(
        root,
        md,
        {
            "schema": "index-brief/1",
            "format_version": 3,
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
