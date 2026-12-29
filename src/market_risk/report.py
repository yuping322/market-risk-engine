"""Self-contained Chinese offline report, no scripts or network resources."""

from html import escape
import numpy as np
import pandas as pd

LABELS = dict(
    zip(
        [
            "beta",
            "momentum",
            "size",
            "non_linear_size",
            "book_to_price",
            "earnings_yield",
            "growth",
            "profitability",
            "residual_volatility",
            "liquidity_barra",
            "defense",
            "reversal",
            "flow",
            "cashflow",
            "leverage",
            "efficiency",
            "beta_pool60",
            "intraday",
            "pattern",
            "dividend",
            "analyst",
        ],
        [
            "Beta",
            "中期动量",
            "规模",
            "非线性规模",
            "账面市值比",
            "盈利收益率",
            "利润成长",
            "盈利能力",
            "残差波动",
            "流动性",
            "防御",
            "短期反转",
            "资金流",
            "现金流",
            "杠杆",
            "经营效率",
            "等权池 Beta 60日",
            "日内涨跌",
            "收盘位置",
            "股息率",
            "分析师预期",
        ],
    )
)


def pct(n):
    return "—" if n is None or pd.isna(n) else f"{n:+.2%}"


def fmt(n):
    return "—" if n is None or pd.isna(n) else f"{n:.2f}"


def table(headers, rows):
    def tr(row, cell):
        return "<tr>" + "".join(f"<{cell}>{escape(str(v))}</{cell}>" for v in row) + "</tr>"

    return (
        "<div class='scroll'><table><thead>"
        + tr(headers, "th")
        + "</thead><tbody>"
        + "".join(tr(r, "td") for r in rows)
        + "</tbody></table></div>"
    )


CSS = """
*{box-sizing:border-box}body{margin:auto;max-width:1080px;padding:26px 4%;background:#f5f5ef;color:#132f39;font:15px/1.7 system-ui}
header{border-bottom:3px solid #19655f;padding-bottom:16px}small{letter-spacing:1px;color:#38716e}
h1{font-size:clamp(22px,4vw,34px);line-height:1.25}h2{font-size:20px;margin:34px 0 8px}
section{background:white;border:1px solid #dce5df;border-radius:10px;padding:18px;margin-top:14px}
.scroll{overflow:auto}table{border-collapse:collapse;width:100%;white-space:nowrap;font-variant-numeric:tabular-nums}
th,td{text-align:right;padding:7px 11px;border-bottom:1px solid #e4ebe5}th:first-child,td:first-child{text-align:left}
th{color:#23635b;background:#ebf3ee;font-size:13px}strong{color:#995120}summary{cursor:pointer}p{margin:8px 0}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:12px}
b{font-size:22px;display:block}.mute{font-size:13px;color:#45626b}
@media print{body{background:white;padding:0;font-size:11px}th,td{padding:3px}.scroll{overflow:visible}}
"""


def render(study, styles, state, books, header, calibration, theme, errors):
    d = study.daily.iloc[-1]
    s = study.recent[-1]
    doc = [
        '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">',
        "<title>市场风格与组合风险</title><style>" + CSS + "</style><body>",
        f"<header><small>历史回放　/　{s.day.date()}　/　仅供研究</small><h1>市场风格与组合风险</h1>",
        f"模型覆盖 {s.meta['model_n']} / {s.meta['universe']} 只，基准权重覆盖 {s.meta['weight_covered']:.2%}。基准按覆盖样本归一，状态规则未经预测验证。</header>",
    ]

    def heading(i, name):
        doc.append(f"<h2>{i:02d}　{name}</h2>")

    def add(labels, rows):
        doc.append("<section>" + table(labels, rows) + "</section>")

    tiles = [
        ("等权收益", pct(d.equal)),
        ("覆盖基准", pct(d.benchmark)),
        ("上涨比例", f"{d.breadth:.1%}"),
        ("个股中位数", pct(d["median"])),
        ("低减高 Beta", pct(d.low_beta)),
        ("小减大", pct(d.small_minus_big)),
    ]
    doc.append(
        '<div class="tiles">'
        + "".join(f"<section>{title}<b>{v}</b></section>" for title, v in tiles)
        + "</div>"
    )
    if "risk_alert" in d:
        doc.append("<h2>收盘核对</h2>")
        add(
            ["风险观察", "相对前日", "质量", "上涨 / 平 / 下跌", "正收益行业", "剔除最强后转负行业"],
            [
                [
                    d.risk_alert,
                    d.risk_change,
                    d.quality_alert,
                    f"{d.advancers} / {d.bin_flat} / {d.decliners}",
                    f"{d.industry_up} / {d.industry_n}",
                    d.fragile_industries,
                ]
            ],
        )
        add(
            [
                "剔除正贡献前十",
                "下跌至少 3%",
                "站上 MA20",
                "站上 MA60",
                "同域封板率",
                "资金强度 5 日",
                "量价资金",
            ],
            [
                [
                    pct(d.ex10_up),
                    pct(d.down_tail),
                    pct(d.above_ma20),
                    pct(d.above_ma60),
                    pct(d.seal_rate),
                    pct(d.flow_intensity5),
                    d.price_flow,
                ]
            ],
        )
        doc.append(
            "<p>昨日本池模型样本，按有效收益统计。封板由日线价格估算。资金强度按同一有效样本的净额与成交额计算。仅作描述。</p>"
        )
    doc.append(navigator(study))
    heading(1, "风格证据")
    doc.append(
        "<p>下表统一按高减低，分组取两端各 10%。行业内按有效行业等权。纯收益对应一单位模型暴露。多日为日均值，方向冲突按近 5 日判断。红利在分位边界遇到并列时按比例分摊。</p>"
    )
    add(
        [
            "风格",
            "当日分组",
            "行业内",
            "当日纯收益",
            "5 日分组",
            "5 日纯收益",
            "20 日分组",
            "60 日分位",
            "方向冲突",
        ],
        (
            [
                LABELS.get(r["style"], r["style"]),
                *[
                    pct(r.get(k))
                    for k in [
                        "spread_1",
                        "within_1",
                        "pure_1",
                        "spread_5",
                        "pure_5",
                        "spread_20",
                        "percentile_60",
                    ]
                ],
                "有" if r["conflict"] else "",
            ]
            for r in styles.to_dict("records")
        ),
    )
    heading(2, "行业轮动与主题")
    sec = study.sectors.query("date == @s.day")
    add(
        [
            "申万一级",
            "家数",
            "当日",
            "剔除最强股",
            "5 日",
            "20 日",
            "涨幅排名变化 5 日",
            "上涨占比",
            "成交份额",
        ],
        (
            [
                r.industry,
                r.n,
                pct(r.ret),
                pct(r.ex_leader),
                pct(r.ret5),
                pct(r.ret20),
                fmt(r.rank_change5),
                pct(r.breadth),
                pct(r.share),
            ]
            for r in sec.itertuples()
        ),
    )
    if theme is None:
        doc.append("<p>未提供历史题材成分，当日主题分析停用。</p>")
    else:
        add(
            ["当日主题", "收益", "覆盖", "成分", "交叉成员"],
            (
                [r.theme, pct(r.ret), r.n, r.members, r.overlap]
                for r in theme[theme.date == s.day].itertuples()
            ),
        )
    heading(3, "情绪、资金与估值")
    add(
        [
            "交易日",
            "涨停",
            "跌停",
            "触板未封",
            "成交前10%占比",
            "净流入源单位",
            "资金覆盖",
            "市净率",
            "正市盈率",
        ],
        (
            [
                i.date(),
                fmt(r.limit_up),
                fmt(r.limit_down),
                fmt(r.opened),
                pct(r.concentration),
                fmt(r.flow),
                int(r.flow_n),
                fmt(r.pb_median),
                fmt(r.pe_positive),
            ]
            for i, r in study.daily.tail(5).iterrows()
        ),
    )
    heading(4, "市场状态与历史类比")
    doc.append(
        f"<p><strong>{d.direction} · {d.pressure}</strong>　换手{d.liquidity}，数据{d.data_quality}。结构{d.structure}（原代码 {d.state}）持续 {d.duration} 日。风格信号 {d.rotation}。低 Beta 五日标准分 {fmt(d.low_beta_z)}，小盘 {fmt(d.smb_z)}。滞后一日 SHIBOR 1W {fmt(d.shibor_1w)}%。行业离散度标准分 {fmt(d.dispersion_z)}，20 日小减大累计差 {pct(d.smb20)}。历史相似日只选取已兑现的样本。</p>"
    )
    add(
        ["状态切换至", "独立窗口数", "随后五日均值", "中位数", "最差", "最好"],
        (
            [k, r["count"], pct(r["mean"]), pct(r["median"]), pct(r["min"]), pct(r["max"])]
            for k, r in state["events"].items()
        ),
    )
    add(
        ["相似交易日", "标准化距离", "随后五日基准收益"],
        ([r["date"], fmt(r["distance"]), pct(r["next5"])] for r in state["similar_sessions"]),
    )
    wf = state["walk_forward"]
    if wf:
        cond = np.mean([abs(i["conditional"] - i["realized"]) for i in wf])
        base = np.mean([abs(i["baseline"] - i["realized"]) for i in wf])
        doc.append(
            f"<p>滚动留出 {len(wf)} 个互不重叠的五日窗口，按状态估计的平均绝对误差 {cond:.2%}，无条件基线 {base:.2%}。样本有限。</p>"
        )
    heading(5, "风险预测复核")
    doc.append(
        f"<p>研究 {calibration['sessions']} 日，基准绝对涨跌至少 3% 的 {calibration['extreme_days']} 日中纳入 {calibration['extreme_included']} 日。前一日风险预测与次日完整基准收益配对 {calibration['n']} 次。标准化收益均方根 {fmt(calibration['rms'])}，参考值 1。该统计不证明未来表现。</p>"
    )
    grid = study.validation[1]
    if not grid.empty:
        doc.append(
            "<p>相同股票池的逐日预测。均方根接近 1 表示波动尺度较匹配。QLIKE 为方差预测损失，同一组日期内越低越好。</p>"
        )
        add(
            ["候选模型", "完整基准日", "均方根", "超过两倍比例", "QLIKE"],
            (
                [v.model, v.n, fmt(v.rms), pct(v.tail2), fmt(v.qlike)]
                for v in grid[grid.book == "benchmark"].itertuples()
            ),
        )
    heading(6, "组合穿透与压力")
    if books:
        label = "规则生成的示例权重" if books["synthetic_weights"] else "导入权重"
        doc.append(
            f"<p>{label}，每个组合按 {books['capital_cny']:,.0f} 元估算。贡献为期初持仓毛超额，未扣交易成本。压力测试只包含共同因子冲击。</p>"
        )
        add(
            [
                "组合",
                "日风险",
                "跟踪误差",
                "主动 Beta",
                "主动规模",
                "累计毛超额",
                "连续对账日",
                "最长变现日",
            ],
            (
                [
                    k,
                    pct(v["daily_risk"]),
                    pct(v["daily_tracking_error"]),
                    fmt(v["active_exposure"]["beta"]),
                    fmt(v["active_exposure"]["size"]),
                    pct((v["linked"] or {}).get("active")),
                    len(v["realized"]),
                    fmt(v["max_exit_days"]),
                ]
                for k, v in books["books"].items()
            ),
        )
        add(
            ["冲击下相对基准", *books["books"]],
            (
                [label, *[pct(v["stress"][label]["active"]) for v in books["books"].values()]]
                for label in books["shocks"]
            ),
        )
        for k, v in books["books"].items():
            for msg in v["alerts"] + ([v["attribution_cutoff"]] if "attribution_cutoff" in v else []):
                doc.append("<p>" + escape(k + " · " + msg) + "</p>")
            if v["linked"]:
                doc.append(
                    "<details><summary>"
                    + escape(k)
                    + " · 多期贡献明细</summary>"
                    + table(
                        ["因子", "贡献"],
                        (
                            [LABELS.get(z, z), pct(val)]
                            for z, val in sorted(v["linked"]["effects"].items(), key=lambda i: -abs(i[1]))
                        ),
                    )
                    + "</details>"
                )
        for pair in books["overlaps"]:
            doc.append(
                "<p>"
                + escape(" × ".join(pair["books"]))
                + f"　权重重合 {pair['overlap']:.2%}，模型相关性 {pair['risk_correlation']:.3f}</p>"
            )
    else:
        doc.append("<p>未生成组合结果。</p>")
    if books:
        add(
            ["组合", "成交量假设", "1 日未变现", "3 日", "5 日", "10 日"],
            (
                [
                    key,
                    f"{mult:.0%}",
                    *[
                        pct(r["unliquidated_weight"])
                        for r in val["liquidation"]
                        if r["volume_fraction"] == mult
                    ],
                ]
                for key, val in books["books"].items()
                for mult in [1.0, 0.5, 0.25]
            ),
        )
    heading(7, "数据与限制")
    if "financing" in d:
        doc.append(
            f"<p>滞后一日融资余额合计 {fmt(d.financing / 1e8)} 亿元，来源行数 {fmt(d.financing_sources)}。五日变化 {pct(d.financing_5d)}。沪深 300 隐含波动指标 {fmt(d.get('qvix_300'))}。</p>"
        )
    missing = [
        LABELS.get(key, key)
        for key in ("dividend", "analyst", "flow", "pattern")
        if pd.isna(d.get("spread_" + key))
    ]
    if missing:
        doc.append("<p>末日缺失或无法分组　" + "、".join(missing) + "</p>")
    doc.append(
        "<p>缺失的财务风格按行业中位数及截面均值依次处理。无观测显示为 —。本地历史快照无法证明实际获取时刻，严禁提交交易。</p>"
    )
    doc.append(
        "<p>填补比例　"
        + "　".join(f"{LABELS[k]} {v:.2%}" for k, v in s.meta["imputation_rates"].items() if v)
        + "</p>"
    )
    for msg in errors:
        doc.append("<p>" + escape(str(msg)) + "</p>")
    doc.append('<p class="mute">运行编号 ' + escape(header["run_id"]) + "</p></body></html>")
    return "".join(doc)


def navigator(study):
    """Self-contained history viewer, all controls work with file:// URLs."""
    cols = ["benchmark", "equal", "low_beta", "small_minus_big", "breadth", "state", "rotation"]
    frame = study.daily[cols].copy()
    frame.insert(0, "date", frame.index.strftime("%Y-%m-%d"))
    data = frame.to_json(orient="values", force_ascii=False).replace("<", "\\u003c")
    return (
        """<section><div style="display:flex;gap:12px;align-items:center;flex-wrap:wrap">
    <label>历史曲线　<select id="series">
    <option value="1">覆盖基准 · 累计收益</option><option value="2">等权 · 累计收益</option>
    <option value="3">低减高 Beta · 日收益差</option><option value="4">小减大 · 日收益差</option>
    <option value="5">上涨比例</option></select></label>
    <output id="point" aria-live="polite"></output></div>
    <svg id="history" role="img" aria-label="历史行情与选定日" viewBox="0 0 840 154" style="width:100%;display:block"></svg>
    <input type="range" aria-label="查看历史日" id="day" min="0" style="width:100%;accent-color:#19655f">
    <div id="detail"></div><div class="mute">选择日期仅更新本图和图内指标。下方报表保留截止日口径。</div></section>
    <script>(()=>{const rows="""
        + data
        + """;
    const el=k=>document.getElementById(k), sel=el('series'), range=el('day'), svg=el('history');
    range.max=rows.length-1;range.value=range.max;
    const pct=n=>n==null?'—':(100*n).toFixed(2)+'%';
    function draw(){
      const k=Number(sel.value),j=Number(range.value);let acc=1;
      const vals=rows.map(r=>r[k]==null?null:k>2?r[k]:(acc*=1+r[k])-1);
      const high=Math.max(.00001,...vals),low=Math.min(0,...vals);
      const x=i=>64+758*i/Math.max(1,rows.length-1),y=v=>12+122*(high-v)/(high-low);
      const curve=vals.map((v,i)=>v==null?'':((!i||vals[i-1]==null)?'M':'L')+x(i)+' '+y(v)).join(' ');
      svg.innerHTML=[high,low,0].filter((n,i,a)=>a.indexOf(n)===i && (i<2||Math.min(y(low)-y(0),y(0)-y(high))>16)).map(v=>
        '<path d="M64 '+y(v)+' h758" stroke="#d3dcd7"/><text x="1" y="'+(y(v)+5)+'" font-size="13" fill="#45626b">'+pct(v)+'</text>').join('')+
        '<path d="'+curve+'" stroke="#167563" stroke-width="2" fill="none"/><path d="M'+x(j)+' 8 v132" stroke="#995120" stroke-dasharray="4 3"/>'+
        (vals[j]==null?'':'<circle cx="'+x(j)+'" cy="'+y(vals[j])+'" r="4" fill="#995120"/>');
      const r=rows[j];el('point').textContent=r[0]+'　'+pct(vals[j]);
      el('detail').textContent=r[6]+' · '+r[7]+'　当日基准 '+pct(r[1])+'　低减高 Beta '+pct(r[3])+'　小减大 '+pct(r[4]);
    }
    range.oninput=sel.onchange=draw;draw()})();</script>"""
    )
