"""Partial research when there is too little as-observed sector history."""

import pandas as pd
from market_risk.model import features, STYLES
from market_risk.market import price_axes, tails
from market_risk.report import LABELS, pct
from market_risk.release import clean


def limited(panels, snapshot, now, day):
    lines = [
        f"# {day}　市场观察 · 行业历史不足",
        "",
        "> 历史行业分类覆盖不足，暂时只展示直接观测的分组差。没有更新风险模型和 CURRENT。",
        "",
        f"FullA 快照 `{snapshot}`。仅供研究。",
    ]
    data = {
        "schema": "style-coverage/1",
        "day": day,
        "status": "partial",
        "research_only": True,
        "source": snapshot,
        "checked_at": now.isoformat(),
        "universes": {},
    }
    for key, (path, _) in panels.items():
        x = features(pd.read_parquet(path))
        dates = x.index.get_level_values(0).unique()[-21:]
        if len(dates) != 21 or str(dates[-1].date()) != day:
            raise ValueError("observation date mismatch")
        series = []
        observations = []
        for prev, cur in zip(dates, dates[1:]):
            base = x.loc[prev]
            base = base[base.weight > 0]
            returns = x.loc[cur].r.reindex(base.index)
            if not 0.98 <= base.weight.sum() <= 1.02 or base.weight[returns.notna()].sum() < 0.95:
                raise ValueError("partial benchmark unavailable")
            observed = returns.notna()
            weights = base.weight[observed]
            observations.append(
                dict(
                    benchmark=(weights @ returns[observed]) / weights.sum(),
                    realized_weight=weights.sum() / base.weight.sum(),
                    breadth=returns[observed].gt(0).mean(),
                )
            )
            series.append(
                {
                    k: tails(base[k].to_numpy(float), returns.to_numpy(float))
                    for k in STYLES
                    if k != "non_linear_size"
                }
            )
        frame = pd.DataFrame(series)
        stats = {
            k: {n: v.tail(n).mean() if v.tail(n).count() == n else None for n in (1, 5, 20)}
            for k, v in frame.items()
        }
        if frame.iloc[-1].count() < 4:
            raise ValueError("insufficient observed styles")
        prices = pd.DataFrame(observations)
        prices["vol20"] = prices.benchmark.rolling(20).std()
        today = price_axes(prices).iloc[-1].to_dict()
        breadth = today["breadth"]
        data["universes"][key] = {**today, "spreads": stats, "n": returns.count()}
        low_beta = {n: -v if v is not None else None for n, v in stats["beta"].items()}
        data["universes"][key]["low_minus_high_beta"] = low_beta
        label = "全市场" if key == "broad" else "中证 1000"
        lines += [
            "",
            f"## {label}",
            "",
            f"**{today['direction']} · {today['pressure']}**　重建基准 {pct(today['benchmark'])}，"
            f"20 日日波动 {pct(today['vol20'])}，昨日权重可计收益的比例 {pct(today['realized_weight'])}。",
            "",
            f"有效股票 {returns.count()} 只，上涨占比 {pct(breadth)}。使用前一交易日暴露，比较两端各一成股票的等权日均收益。",
            "",
            "低 Beta 减高 Beta　" + " / ".join(f"{n} 日均 {pct(v)}" for n, v in low_beta.items()),
            "",
            "下表为高减低日均差，Beta 行方向与上方相反。缺失值不作零处理。",
            "",
            "|风格|当日|5 日|20 日|",
            "|---|---:|---:|---:|",
        ]
        for k, v in stats.items():
            lines.append("|" + LABELS[k] + "|" + "|".join(pct(n) for n in v.values()) + "|")
        del x
    return "\n".join(lines), clean(data)
