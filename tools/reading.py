"""A printable, private reading view. Render only aggregate research fields."""

from html import escape
import math
import re

from market_risk.report import LABELS

POOLS = {"broad": "全市场", "csi1000": "中证 1000"}
TITLES = {"verified": "正式日报", "partial": "有限观察", "replay": "历史回放"}
HOME = "00-每日看板.pdf"
ARCHIVE = "01-按日查看"


def pct(v, signed=False):
    if v is None or not math.isfinite(v):
        return "—"
    return f"{v:+.2%}" if signed else f"{v:.2%}"


def diff(a, b):
    if a is None or b is None:
        return "—"
    return f"{100 * (a - b):+.2f} 个百分点"


def tag(v):
    value = str(v or "—")
    return escape(value[:36])


def link(label, ident, folder=False):
    if not re.fullmatch("[A-Za-z0-9_-]+", ident):
        raise ValueError("invalid Drive reference")
    part = "drive/folders/" + ident if folder else "file/d/" + ident + "/view"
    return f'<a href="https://drive.google.com/{part}">{escape(label)} ↗</a>'


def metrics(pool):
    return pool.get("metrics", pool)


def takeaways(pools):
    a, b = [metrics(pools[k]) for k in POOLS]
    lines = [
        f"全市场重建基准 {pct(a['benchmark'], True)}，上涨占比 {pct(a['breadth'])}。"
        f"中证 1000 样本上涨占比 {pct(b['breadth'])}。",
        f"中证 1000 样本相对全市场基准 {diff(b['benchmark'], a['benchmark'])}，"
        f"近 20 日日波动分别为 {pct(b.get('vol20'))}、{pct(a.get('vol20'))}。",
    ]
    if a.get("equal") is None and a.get("benchmark_basis"):
        lines.append(f"全市场口径为{a['benchmark_basis']}。有限观察不提供风险矩阵。")
    if a.get("equal") is not None:
        lines.append(
            f"全市场等权收益 {pct(a['equal'], True)}，相对其加权基准 {diff(a['equal'], a['benchmark'])}。"
        )
    return lines


def digest(pools, mode):
    title = {
        "daily": "收盘速览",
        "backfill": "历史回放 · 不计正式发布",
        "weekly": "周报 · 期末截面",
        "monthly": "月报 · 期末截面",
    }[mode]
    return "\n".join(
        [
            "## " + title,
            "",
            *["- " + line for line in takeaways(pools)],
            "",
            "|股票池|方向|压力|20 日趋势|权重覆盖|",
            "|---|---|---|---:|---:|",
            *[
                f"|{name}|{m['direction']}|{m['pressure']}|{pct(m.get('trend20'), True)}|{pct(m.get('coverage'))}|"
                for key, name in POOLS.items()
                for m in [metrics(pools[key])]
            ],
            "",
            "基准由股票权重重建，与公开指数存在口径差异。压力未触发仍可能出现普跌。",
            "",
        ]
    )


def style_rows(pool):
    rows = pool.get("style", [])
    if not rows:
        rows = [
            dict(style=k, spread_1=v.get("1"), spread_5=v.get("5"), spread_20=v.get("20"))
            for k, v in pool.get("spreads", {}).items()
        ]
    ranked = sorted(
        (row for row in rows if row.get("spread_5") is not None), key=lambda row: -row["spread_5"]
    )
    return ranked if len(ranked) <= 6 else ranked[:3] + ranked[-3:]


def heat(pool):
    rows = []
    for item in style_rows(pool):
        cells = ""
        for key in ("spread_1", "spread_5", "spread_20"):
            value = item.get(key)
            css = "" if not value else "pos" if value > 0 else "neg"
            cells += f'<td class="{css}">{pct(value, True)}</td>'
        name = tag(LABELS.get(item["style"], item["style"]))
        rows.append(f"<tr><td>{name}{'*' if item.get('conflict') else ''}</td>{cells}</tr>")
    return (
        "<table><tr><th>因子</th><th>当日</th><th>5 日</th><th>20 日</th></tr>" + "".join(rows) + "</table>"
    )


def comparison(pools, fields):
    rows = ""
    for label, key, kind in fields:
        cells = ""
        for pool in POOLS:
            m = metrics(pools[pool])
            v = m.get(key)
            shown = tag(v) if kind == "text" else pct(v, kind == "return")
            cells += f"<td>{shown}</td>"
        rows += f"<tr><td>{label}</td>{cells}</tr>"
    return "<table><tr><th>指标</th><th>全市场</th><th>中证 1000</th></tr>" + rows + "</table>"


def date_links(dates, archive_id):
    recent = ""
    if archive_id:
        recent = '<section class="recent"><h2>按交易日查找　' + link("全部日期", archive_id, True) + "</h2>"
        recent += (
            "".join(link(d, ident) for d, ident in sorted(dates.items(), reverse=True)[:10]) + "</section>"
        )
    else:
        recent = f'<div class="note">本页按交易日归档。查其他日期请打开 Drive 的 {ARCHIVE} 文件夹。</div>'
    return recent


def index_page(data, *, dates=None, archive_id=None, previous=None):
    """A same-day public close while the private report is pending."""
    from .brief import CODES, REPORTS

    day = data["day"]
    rows = data["indices"]
    small, large = rows["sh000852"], rows["sh000300"]
    ranked = sorted(rows, key=lambda k: -rows[k]["1"])
    rising = sum(r["1"] > 0 for r in rows.values())
    falling = sum(r["1"] < 0 for r in rows.values())
    watch = small["5"] <= -0.05 + 1e-12 and small["5"] - large["5"] <= -0.02 + 1e-12
    scoreboard = ""
    for code in ranked:
        row = rows[code]
        cells = "".join(
            f"<td>{pct(row[key], key != 'vol20')}</td>"
            for key in ("1", "5", "20", "60", "vol20", "from_high")
        )
        scoreboard += f"<tr><td>{escape(CODES[code])}</td>{cells}</tr>"
    cards = "".join(
        f"<div><small>{label}</small><b>{value}</b></div>"
        for label, value in (
            ("沪深 300", pct(large["1"], True)),
            ("中证 1000", pct(small["1"], True)),
            ("上涨指数", f"{rising} / {len(rows)}"),
            ("下跌指数", f"{falling} / {len(rows)}"),
        )
    )
    previous_link = (
        link("上一份研究 · " + previous[0] + " · " + TITLES[previous[1]], previous[2]) if previous else ""
    )
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
    <title>{escape(day)} · 仅公开指数</title><style>{CSS}</style><body><article>
    <header><div class="line"><span>市场研究　 /　 {"每日看板" if archive_id else "交易日档案"}</span>
    <span class="caution">仅公开指数</span></div><h1>{escape(day)}　收盘速览</h1>
    <p>本页生成时尚无当日完整研究。行业、风格和风险模型暂缺。请稍后重新打开同一日期。</p></header>
    <section class="cards">{cards}</section>
    <section><h2>01　收盘重点</h2>
    <p>{CODES[ranked[0]]} 居首，{CODES[ranked[-1]]} 居末。涨跌家数仅统计指数，不能代表个股广度。</p>
    <p>中证 1000 相对沪深 300，当日 {diff(small["1"], large["1"])}，近 5 日 {diff(small["5"], large["5"])}。</p>
    <p>近 20 日日波动分别为 {pct(small["vol20"])} 和 {pct(large["vol20"])}。</p></section>
    <section><h2>02　指数对照</h2><table><tr><th>指数</th><th>当日</th><th>5 日</th><th>20 日</th>
    <th>60 日</th><th>日波动</th><th>距高点</th></tr>{scoreboard}</table>
    <p class="muted">按当日收益排序。日波动和距收盘高点均使用 20 个交易日窗口。</p></section>
    <section><h2>03　五日压力观察　 /　 {"触发" if watch else "未触发"}</h2>
    <p>中证 1000 近 5 日 {pct(small["5"], True)}。跌幅至少 5% 且落后沪深 300 至少 2 个百分点才触发。仅供模拟观察。</p>
    <nav><a href="{REPORTS}/daily/{day.replace("-", "/")}.md">当日公开简报 ↗</a>{previous_link}</nav></section>
    {date_links(dates, archive_id)}
    <footer>腾讯行情　 /　 仅公开指数　 /　 上海时间 {escape(data["checked_at"][:16].replace("T", " "))} 查询</footer>
    </article></body></html>"""


def render(
    data,
    links,
    *,
    expected=None,
    dates=None,
    archive_id=None,
    alternate=None,
    industries=None,
    awaiting_revision=False,
):
    day, status, pools = data["day"], data["status"], data["universes"]
    title = TITLES[status]
    notice = {
        "verified": "按交易日归档，使用模型前仍需核验联合版本与有效期。",
        "partial": "行业或估值覆盖不足。只展示可核验的观测，未发布完整模型。",
        "replay": "事后重建，仅供复盘。该页不能证明当日可见，也不能替代正式日报。",
    }[status]
    if status == "verified" and data.get("publication"):
        notice = escape(data["publication"]) + "。上游更新后须等复核通过。"
    if expected and day != expected:
        notice = f"应到 {escape(expected)}，尚无该日正式报告。下方为 {escape(day)} 的资料。"
    badge = "good" if status == "verified" and (not expected or day == expected) else "caution"
    if awaiting_revision:
        title, badge = "等待重算", "caution"
        notice = "上游数据已更新。以下为更新前的结果，请暂停引用，等待新版通过复核。"
    a, b = [metrics(pools[k]) for k in POOLS]
    cards = "".join(
        f"<div><small>{label}</small><b>{pct(val, signed)}</b></div>"
        for label, val, signed in (
            ("全市场 · 重建基准", a["benchmark"], True),
            ("全市场 · 上涨占比", a["breadth"], False),
            ("中证 1000 · 重建基准", b["benchmark"], True),
            ("中证 1000 · 上涨占比", b["breadth"], False),
        )
    )
    nav = "".join(
        link(label, links[name])
        for name, label in [
            ("broad.pdf", "全市场深度报告"),
            ("csi1000.pdf", "中证 1000 深度报告"),
            ("studio.html", "交互研究台"),
            ("market.md", "文字详报"),
        ]
        if name in links
    )
    if alternate:
        nav += link("另看" + TITLES[alternate[0]], alternate[1])
    recent = date_links(dates, archive_id)
    head = f"""<header><div class="line"><span>市场研究　 /　 {"每日看板" if archive_id else "交易日档案"}</span>
    <span class="{badge}">{title}</span></div><h1>{escape(day)}　收盘观察</h1><p>{notice}</p></header>"""
    table = comparison(
        pools,
        [
            ("当日等权收益", "equal", "return"),
            ("20 日趋势", "trend20", "return"),
            ("20 日日波动", "vol20", "pct"),
            ("成交额前一成占比", "concentration", "pct"),
            ("市场压力", "pressure", "text"),
            ("模型权重覆盖", "coverage", "pct"),
        ],
    )
    readings = "".join(f"<p>{escape(t)}</p>" for t in takeaways(pools)[1:])
    brief = f"""<article>{head}<section class="cards">{cards}</section>
      <section><h2>01　收盘重点</h2>{readings}<p class="muted">基准按股票池重建，可能与官方指数不同。上涨占比反映池内广度。</p></section>
      <section><h2>02　两个股票池对照</h2>{table}</section>
      <section><h2>03　打开当日材料</h2><nav>{nav}</nav>
      <p class="muted">点击带箭头的链接打开原件。交互研究台请下载后用浏览器打开。下一页查看风格和行业。</p></section>
      {recent}<footer>研究用途　 /　 {title}　 /　 数据生成于 {escape(data["checked_at"][:16].replace("T", " "))}　 /　 01</footer></article>"""
    heatmaps = "".join(f"<div><h3>{label}</h3>{heat(pools[k])}</div>" for k, label in POOLS.items())
    sectors = ""
    for k, label in POOLS.items():
        m = metrics(pools[k])
        ranks = (industries or {}).get(k, [])
        body = "".join(f"<p>{escape(x[:85])}</p>" for x in ranks)
        if not body:
            body = "<p>行业排序未提供，本页不推算。</p>"
        if m.get("limit_up") is not None:
            body += (
                f"<p>涨停 {int(m['limit_up'])} 家　 ·　 跌停 {int(m['limit_down'])} 家</p>"
                if m.get("limit_down") is not None
                else ""
            )
        sectors += f"<div><h3>{label}</h3>{body}</div>"
    extended = comparison(
        pools,
        [
            ("站上 20 日均线", "above_ma20", "pct"),
            ("跌幅至少 3% 的比例", "down_tail", "pct"),
            ("剔除前十正贡献股后", "ex10_up", "return"),
            ("5 日资金强度", "flow_intensity5", "return"),
            ("短线情绪观察", "sentiment", "text"),
        ],
    )
    if all(m.get("above_ma20") is None for m in (a, b)):
        extended = comparison(
            pools,
            [
                ("可计收益权重", "realized_weight", "pct"),
                ("市场方向", "direction", "text"),
                ("结构描述", "structure", "text"),
                ("换手状态", "liquidity", "text"),
            ],
        )
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
      <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
      <title>{escape(day)} · {title}</title><style>{CSS}</style><body>{brief}
      <article><div class="line second"><b>{escape(day)}　 /　 结构拆解</b><span>{title}</span></div>
      <section><h2>04　风格分组收益差</h2><div class="columns">{heatmaps}</div>
      <p class="muted">按近 5 日日均差排序，最多展示前三和后三。红色为正，绿色为负。星号表示分组与回归纯收益方向相反。横线表示缺失。</p></section>
      <section><h2>05　行业与涨跌停</h2><div class="columns sectors">{sectors}</div></section>
      <section><h2>06　市场内部表现</h2>{extended}</section>
      <footer>仅用于研究　 /　 {title}　 /　 数据缺失不按零处理　 /　 02</footer></article></body></html>"""


CSS = """
@page{size:A4;margin:0}*{box-sizing:border-box;-webkit-print-color-adjust:exact}
body{margin:0;color:#183447;font:14px/1.55 "Noto Sans CJK SC","PingFang SC",sans-serif;background:#fff}
article{width:210mm;min-height:296mm;padding:34px 40px 54px;position:relative;break-after:page}
article:last-child{break-after:auto}
header{background:#12374a;color:white;border-radius:14px;padding:18px 24px 21px}
.line{display:flex;justify-content:space-between;align-items:center;font-size:14px;letter-spacing:1px}
.caution,.good{background:#ffdc94;color:#58380b;padding:4px 16px;border-radius:18px;font-weight:bold}
.good{background:#bcf4df;color:#135d51}
h1{font-size:32px;margin:9px 0 4px;letter-spacing:1px}
header p{color:#e3f4f6;margin:0}
section{margin-top:22px}h2{font-size:18px;margin:0 0 10px;color:#136b68}h3{font-size:15px;margin:0 0 6px}
p{margin:6px 0}.muted,footer,.note{font-size:12px;color:#496273}
.cards,.columns{display:flex;gap:12px}.cards div,.columns div{flex:1;min-width:0}
.cards div,.sectors div,.note{background:#eff5f6;padding:13px;border-radius:10px}
small{font-size:12px;color:#496273}.cards b{display:block;font-size:24px;margin-top:3px}
table{font-size:14px;width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}
td,th{padding:6px 11px;border-bottom:1px solid #dce6e9;text-align:right}
th{background:#e6eff2}td:first-child,th:first-child{text-align:left}
a{color:#075d82;text-decoration:underline;display:inline-block;font-size:14px;margin-right:13px;line-height:2}
nav a{background:#e9f3f7;border-radius:6px;padding:3px 8px;margin-right:8px}
.note{margin-top:24px}.recent h2{margin-bottom:2px}.recent a{margin-right:16px}
footer{position:absolute;bottom:24px;left:40px;right:40px;border-top:1px solid #ccdce1;padding-top:10px}
.second{padding:14px 20px;color:white;background:#12374a;border-radius:9px;font-size:19px}
.columns table{font-size:13px}.columns td,.columns th{padding:7px 5px}.sectors p{font-size:13px;line-height:1.7}
.pos{color:#a3392e;background:#fff0eb}.neg{color:#096755;background:#e6f6ed}
"""
