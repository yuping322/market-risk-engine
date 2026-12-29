"""Aggregate reports. No security list, positions or raw input in Git."""

import pandas as pd
import numpy as np
from market_risk.report import LABELS, pct, fmt


def alerts(o):
    m = o["metrics"]
    warnings = []
    if m["pressure"] in ("承压", "显著承压"):
        warnings.append(m["pressure"])
    if m["breadth"] < 0.3:
        warnings.append("上涨家数不足三成")
    if m["vol20"] > 0.02:
        warnings.append("近 20 日日波动超过 2%")
    if m["coverage"] < 0.97:
        warnings.append("风险模型权重覆盖低于 97%")
    if not m.get("flow_n"):
        warnings.append("资金流缺失")
    if not m.get("limit_n"):
        warnings.append("涨跌停数据缺失")
    if o["calibration"]["n"] < 40:
        warnings.append("校准样本不足 40 期")
    return warnings


def report(o, root, mode):
    def csv(name):
        return pd.read_csv(root / (name + ".csv"))

    m = o["metrics"]
    day = o["as_of"][:10]
    daily = csv("market")
    prev = daily.iloc[-2]
    label = {"daily": "市场日报", "weekly": "风格周报", "monthly": "风险校准月报", "backfill": "历史回放"}[
        mode
    ]
    text = [
        f"## {o['universe']} · {label}　{day}",
        "",
        f"**{m['direction']} · {m['pressure']}**　换手{m['liquidity']}，风格{m['rotation']}，数据{m['data_quality']}。",
        f"结构{m['structure']}，持续 {m['duration']} 个交易日。上一交易日为{prev.structure}。原分类「{m['state']}」仅供结构回溯。",
        f"基准校准纳入 {o['calibration']['n']} / {o['calibration']['sessions']} 日，绝对涨跌至少 3% 的日期纳入 {o['calibration']['extreme_included']} / {o['calibration']['extreme_days']} 日。",
        f"基准 {pct(m['benchmark'])}，等权 {pct(m['equal'])}，上涨占比 {pct(m['breadth'])}，较前日变化 {pct(m['breadth'] - prev.breadth)}。",
        "",
        "观察提示　" + ("、".join(alerts(o)) or "未触发预设的广度、波动和覆盖提示。"),
        "",
        "|市场指标|当前值|近 20 日标准差|样本数|",
        "|---|---:|---:|---:|",
    ]
    if "risk_alert" in m:
        text[3:3] = [
            f"风险观察 {m['risk_alert']}（{m['risk_change']}），数据质量 {m['quality_alert']}。上涨行业 {m['industry_up']}/{m['industry_n']}，剔除最强股后转负 {m['fragile_industries']} 个。",
            f"剔除正贡献前十后收益 {pct(m['ex10_up'])}，跌幅至少 3% 的比例 {pct(m['down_tail'])}，站上 20 日均线 {pct(m['above_ma20'])}。",
            f"日线估算封板率 {pct(m['seal_rate'])}，短线情绪候选 {m['sentiment']}，5 日资金强度 {pct(m['flow_intensity5'])}，最低匹配率 {pct(m['flow_min_coverage5'])}。",
        ]
    for k, name in zip(
        ("trend_strength", "volatility", "breadth", "liquidity", "crowding", "correlation"),
        ("20 日趋势", "20 日日波动", "上涨占比", "换手中位数 (%)", "成交额前一成占比", "个股平均相关性"),
    ):
        v = o["indicators"][k]
        f = fmt if k in ("correlation", "liquidity") else pct
        text.append(f"|{name}|{f(v['value'])}|{f(v['uncertainty'])}|{v['sample_size']}|")
    text += [
        "",
        "### 风格表现",
        "",
        "收益为日均值。分组看两端差，行业内看同业差，纯收益来自回归。分位取五日分组收益在近 60 日的位置。",
        "",
        "|风格|当日分组|5 日|20 日|行业内 5 日|纯收益 5 日|60 日分位|",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for row in sorted(o["style"], key=lambda x: -(x.get("spread_5") or 0)):
        text.append(
            "|"
            + LABELS.get(row["style"], row["style"])
            + (" ※" if row["conflict"] else "")
            + "|"
            + "|".join(
                pct(row.get(k))
                for k in ("spread_1", "spread_5", "spread_20", "within_5", "pure_5", "percentile_60")
            )
            + "|"
        )
    text += ["", "※ 分组与纯收益五日方向相反。缺失值显示为 —。", "", "### 行业与资金", ""]
    industry = csv("industry")
    top = industry[industry.date == day].sort_values("rank")
    for name, part in [("领先", top.head(3)), ("落后", top.tail(3).iloc[::-1])]:
        text.append(
            name
            + "　"
            + "、".join(
                f"{v.industry} {pct(v.ret)}（成交占比五日变化 {pct(v.share_change5)}）"
                for v in part.itertuples()
            )
            + "  "
        )
    text += [
        f"净流入 {fmt(m.get('flow'))} 万元，覆盖 {int(m['flow_n'])} 只。涨停 {fmt(m.get('limit_up'))}，跌停 {fmt(m.get('limit_down'))}。",
        "",
        "### 历史同状态",
        "",
    ]
    for n, v in o["regime"]["forward_windows"].items():
        g = v.get(m["state"])
        text.append(
            f"- 后续 {n} 日　"
            + (
                f"{g['count']} 次，均值 {pct(g['mean'])}，中位数 {pct(g['median'])}，最差 {pct(g['min'])}"
                if g
                else "暂无完整样本"
            )
        )
    if mode in ("monthly", "weekly"):
        n = 5 if mode == "weekly" else 20
        recent = daily.tail(n)
        text += [
            "",
            "### 区间表现",
            "",
            f"最近 {n} 个交易日基准复合收益 {pct(np.prod(1 + recent.benchmark) - 1)}，平均上涨占比 {pct(recent.breadth.mean())}，状态变化 {int(recent.state.ne(recent.state.shift()).sum()) - 1} 次。",
            "",
            "|风险估计|样本|标准化误差 RMS|两倍波动外占比|QLIKE|",
            "|---|---:|---:|---:|---:|",
        ]
        for r in o["benchmark_candidates"]:
            text.append(f"|{r['model']}|{r['n']}|{fmt(r['rms'])}|{pct(r['tail2'])}|{fmt(r['qlike'])}|")
        evidence = csv("style_evidence")
        text += [
            "",
            f"分块检验覆盖 {len(evidence)} 个序列，多重比较校正后 q < 0.05 的有 {int((evidence.q_bh < 0.05).sum())} 个。滚动留出窗口 {len(o['regime']['walk_forward'])} 个。候选模型只做对照，不自动切换。",
        ]
    text += [
        "",
        f"模型覆盖 {m['model_n']} 只，权重覆盖 {pct(m['coverage'])}，实际回报覆盖 {pct(m['realized_weight'])}。仅供研究，历史统计不构成预测。",
        "",
    ]
    return "\n".join(text)
