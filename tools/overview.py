"""Generate an offline, relative-link research index. No data server required."""

import argparse
import json
from html import escape as h
from pathlib import Path
from market_risk.release import verify
from market_risk.ops import status

LABEL = {
    "index": "中证 1000 历史成分",
    "fixed": "QData 桥接抽样",
    "early": "宽样本 · 较早阶段",
    "broad": "宽样本 · 较近阶段",
}
NAMES = {
    "ewma": "指数加权",
    "eigen": "特征值修正",
    "newey_west": "Newey–West",
    "sample": "样本协方差",
    "volatility": "波动状态修正",
    "structural": "结构化特质风险",
}
PAGE = """<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>市场与组合研究台</title><style>
*{box-sizing:border-box}body{margin:0;background:#f4f5f1;color:#183645;font:15px/1.65 system-ui;font-variant-numeric:tabular-nums}
main{max-width:1160px;margin:auto;padding:2em 4%}header{border-top:4px solid #176c64;padding:1.5em 0}h1{font-size:32px;letter-spacing:1px;margin:0}
h2{font-size:21px;margin:1.5em 0 .7em}small{color:#4d6466}a{color:#11635f;text-underline-offset:4px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,235px),1fr));gap:14px}article,.panel{background:white;border:1px solid #dde5e2;border-radius:12px;padding:18px}
article a{font-weight:bold}article b{font-size:28px;display:block;margin:10px 0 0}article .track{background:#eee;height:6px;border-radius:3px;margin:12px 0}
.track div{height:100%;background:#208274;border-radius:3px}.panel{overflow:auto}table{width:100%;border-collapse:collapse;white-space:nowrap}
td,th{padding:9px 10px;text-align:right;border-bottom:1px solid #e1e8e7}td:first-child,th:first-child{text-align:left}
th{background:#edf4f2;color:#17625a;font-size:13px}.warn{border-left:4px solid #ad5514}p{margin:7px 0}.dates{display:flex;gap:10px;flex-wrap:wrap}
.dates a{border:1px solid #d3e1dc;border-radius:6px;padding:6px 12px;text-decoration:none}a:hover{color:#894309;background:#fff7e9}
</style><main><header><small>MARKET RISK ENGINE　 /　0.2　 /　历史数据</small><h1>市场与组合研究台</h1>
<p>市场风格、行业轮动、风险预测与持仓归因。各报告可逐日查看，示例权重只用于回放。</p></header>"""


def load(path):
    return json.loads(path.read_text())


def build(root):
    buf = [PAGE, '<div class="grid">']
    grid = []
    for key, title in LABEL.items():
        base = root / key
        if not base.exists():
            continue
        manifest = verify(base)
        if manifest["status"] != "ok":
            raise ValueError("partial run")
        obs = load(base / "market_snapshot.json")
        c = obs["coverage"]
        ratio = c["weight_covered"]
        buf.append(f"""<article><a href="{key}/report.html">{title} ↗</a><br><small>截至 {h(manifest["asof"])} · {manifest["days"]} 日</small>
        <b>{c["model_n"]:,} <small style="font-size:15px">/ {c["universe"]:,} 只</small></b><small>基准权重覆盖 {ratio:.2%}</small>
        <div class="track"><div style="width:{ratio * 100:.2f}%"></div></div>
        <p>{h(obs["metrics"]["state"])} · {h(obs["metrics"]["rotation"])}</p>
        <a href="{key}/style_evidence.csv">统计检验</a>　<a href="{key}/model_validation.csv">模型对照</a></article>""")
        grid.append((title, {r["model"]: r for r in obs["benchmark_candidates"]}))
    buf.append('</div><h2>预测风险与实际波动</h2><div class="panel"><table><tr><th>标准化收益均方根</th>')
    for title, entry in grid:
        buf.append(f"<th>{title}<br>{entry.get('ewma', {}).get('n', 0)} 个完整日</th>")
    buf.append("</tr>")
    for k, label in NAMES.items():
        buf.append(f"<tr><td>{label}</td>")
        for _, entry in grid:
            metric = entry.get(k, {}).get("rms")
            buf.append("<td>" + ("—" if metric is None else f"{metric:.3f}") + "</td>")
        buf.append("</tr>")
    buf.append(
        "</table><p>参考值为 1。大于 1 表示实现波动高于预测。各列样本期与可用日期不同，模型不会自动替换。</p></div>"
    )
    audit = root / "ledger" / "reconciliation.json"
    if audit.exists():
        data = load(audit)
        buf.append(f"""<h2>ETF 历史模拟账本</h2><div class="panel warn"><b>按原始记录核对　{data["fail_days"]} 天未通过 / {data["sessions"]:,} 天</b>
        <p>未定价持仓 {data["unpriced"]} 条。现金差额最大 {data["max_abs"]["cash_end"]:.4f} 元。费用对照保留原始结果。</p>""")
        if "diagnostic_only" in data:
            alt = data["diagnostic_only"]
            buf.append(
                f"<p>现金差异超过容差 {alt['original_cash_exceptions']} 天，按 {alt['fee_bps']:g} 基点重算显式费用后剩余 {alt['remaining_cash_exceptions']} 天。</p>"
            )
            buf.append('<a href="ledger/fee_exceptions.csv">逐笔费用差异</a>　')
        buf.append(
            '<a href="ledger/unpriced.csv">缺价持仓</a>　<a href="ledger/differences.csv">逐日对账</a>　<a href="ledger/tracking_groups.csv">跟踪标的</a></div>'
        )
    if (root / "history20").is_dir():
        info = status(root / "history20")
        buf.append(
            f'<h2>每日回放 · {len(info["history"])} 个历史版本</h2><div class="panel"><div class="dates">'
        )
        for key in info["history"]:
            verify(root / "history20" / "history" / key)
            buf.append(f'<a href="history20/history/{h(key)}/report.html">{h(key[:10])}</a>')
        buf.append("</div><p>每日窗口为 75 个交易日，与上方长窗口独立估计。回放不代表实时运行。</p></div>")
    buf.append(
        "<p><small>仅限本地研究。报告无交易权限。QData 桥接使用转换测试数据。</small></p></main></html>"
    )
    (root / "index.html").write_text("".join(buf), encoding="utf8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    build(parser.parse_args().folder)
