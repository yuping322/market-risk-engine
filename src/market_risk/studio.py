"""Build a standalone private research desk from verified replay directories."""

from pathlib import Path
import json
import pandas as pd
from market_risk_client import timestamp
from .release import verify, clean
from .report import LABELS


def review(frame):
    periods = {}
    for key, freq in (("日", "D"), ("周", "W-FRI"), ("月", "M"), ("季", "Q")):
        groups = frame.groupby(frame.index.to_period(freq))
        rows = []
        for _, g in groups:
            y = g.benchmark
            prev = frame[frame.index < g.index[0]]
            last = prev.iloc[-1] if len(prev) else {}
            diffs = {
                k[7:]: g[k].iloc[-1] - last[k]
                for k in g
                if k.startswith("spread_") and k in last and pd.notna(last[k]) and pd.notna(g[k].iloc[-1])
            }
            rows.append(
                dict(
                    start=str(g.index[0].date()),
                    end=str(g.index[-1].date()),
                    n=len(g),
                    realized=(1 + y).prod(min_count=len(g)) - 1,
                    coverage=g.coverage.min(),
                    state=g.state.iloc[-1],
                    low_beta=g.low_beta.mean() if g.low_beta.notna().all() else None,
                    changes=sorted(diffs.items(), key=lambda x: -abs(x[1]))[:3],
                    prior_beta5=prev.low_beta.tail(5).mean()
                    if prev.low_beta.tail(5).count() == 5
                    else None,
                )
            )
        periods[key] = rows
    return periods


def collect(label, source, cutoff=None):
    folder = Path(source)
    meta = verify(folder)
    if cutoff and timestamp(meta["known_at"]) > timestamp(cutoff):
        return None

    def read(name):
        return json.loads((folder / name).read_text()) if name in meta["files"] else None

    m = pd.read_csv(folder / "market.csv", parse_dates=["date"]).set_index("date")
    sector = pd.read_csv(folder / "industry.csv")
    obs = read("market_snapshot.json")
    data = dict(
        label=label,
        day=meta["asof"],
        run=meta["run_id"],
        version=meta["engine"],
        known=meta["known_at"],
        state=meta["status"],
        basis=obs["input_clock"],
        issues=meta["issues"],
        history=m.reindex(
            columns=[
                "benchmark",
                "equal",
                "breadth",
                "coverage",
                "low_beta",
                "state",
                "rotation",
                "pressure",
                "structure",
                "liquidity",
                "direction",
                "data_quality",
                "reference_index",
                "tracking_gap",
                "risk_alert",
                "quality_alert",
                "ex10_up",
                "above_ma20",
                "above_ma60",
                "sentiment",
                "seal_rate",
                "flow_intensity5",
                "down_tail",
                "top5_retention",
                "missing_n",
            ]
        )
        .reset_index()
        .to_dict("records"),
        source=meta["inputs"]["panel"],
        runtime=meta.get("runtime"),
        indicators=obs["indicators"],
        calibration=obs["calibration"],
        review=review(m),
        diagnostics=read("research_diagnostics.json"),
        books=read("portfolio_diagnostics.json"),
        industry=sector[sector.date == meta["asof"]].sort_values("ret", ascending=False).to_dict("records"),
    )
    if not data["diagnostics"]:
        raise ValueError("research diagnostics required")
    return clean(data)


def studio(runs, out, cutoff=None, allow_export=False):
    rows = []
    for spec in runs:
        label, _, path = str(spec).partition("=")
        row = collect(label if path else Path(label).name, path or label, cutoff)
        if row:
            rows.append(row)
    if not rows:
        raise ValueError("no visible runs")
    rows.sort(key=lambda r: r["known"], reverse=True)
    payload = json.dumps(dict(rows=rows, labels=LABELS), ensure_ascii=False, allow_nan=False).replace(
        "<", "\\u003c"
    )
    path = Path(out)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as f:
        template = HTML
        if not allow_export:
            template = template.replace('<button id="export">导出当前版本 JSON</button>', "")
            template = "\n".join(
                line for line in template.splitlines() if not line.startswith("el('export').onclick")
            )
        f.write(template.replace("__DATA__", payload))
    return dict(status="ok", runs=len(rows), output=str(path), research_only=True)


HTML = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'">
<title>市场与组合研究台</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f1f4f4;color:#143537;font:15px/1.6 system-ui,"PingFang SC",sans-serif;font-variant-numeric:tabular-nums}
header{background:#10393b;color:#fcfdf7;border-top:5px solid #d7bd76}main,.wrap{max-width:1180px;margin:auto;padding:20px}
h1,h2,p{margin:.3em 0}h1{font-size:26px;font-weight:560}h2{font-size:18px}small{letter-spacing:.09em;color:#a9d8ce}
select,button{max-width:100%;padding:8px;border-radius:6px;border:1px solid #adbeb9;background:white;color:#153f40;font:inherit}button{cursor:pointer}
nav,.row{display:flex;gap:12px;align-items:center;flex-wrap:wrap;justify-content:space-between}nav{margin:12px 0}
section,article{background:white;margin:13px 0;padding:18px;border:1px solid #dce4e4;border-radius:10px;overflow:auto}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(143px,1fr));gap:12px}article{margin:0}strong{font-size:22px;display:block}
p,article,summary{color:#486362}strong{color:#123f3e}summary{cursor:pointer;padding:8px 0}table{border-collapse:collapse;width:100%;white-space:nowrap;font-size:14px}
td,th{padding:8px 10px;border-bottom:1px solid #e5eeed;text-align:right}th{background:#edf5f2}th:first-child,td:first-child{text-align:left}
svg{width:100%;max-height:185px}pre{overflow:auto;font-size:13px;max-height:400px}footer{overflow-wrap:anywhere;color:#5b7171}
@media(max-width:600px){main,.wrap{padding:12px}section{padding:12px}h1{font-size:22px}}
@media print{body{background:white}section{break-inside:avoid}button{display:none}}
</style>
<header><div class="wrap"><div class="row"><div><small>MARKET RISK  /  收盘研究</small><h1>市场与组合研究台</h1></div><select id="run" aria-label="选择股票池和版本"></select></div>
<div id="stamp"></div></div></header>
<main><div class="cards" id="cards"></div>
<section><h2>市场路径</h2><p>基准累计收益 · 逐日复利，点击日期查看当天原始指标</p>
<div id="chart"></div><select id="day" aria-label="查看历史日"></select><p id="point"></p><div id="pulse"></div><p id="historical" hidden>历史日只展示当时的市场观测。选择版本末日查看对应的风险矩阵、归因和持仓。</p></section>
<section><div class="row"><h2>风格与贡献</h2><select id="style" aria-label="选择风格"></select></div>
<p id="basis"></p><div id="spread"></div><p id="interpret"></p><div id="contributors"></div><details><summary>暴露、行业和残差分解</summary><pre id="detail"></pre></details></section>
<section><h2>各版本与股票池对照</h2><div id="compare"></div><p>只比较同一方向的统计量。不同基准、日期或成分的差异不能直接解释为模型变化。</p></section>
<section><h2>状态与反例</h2><p>每次状态切换后从次日开始计算，剔除未兑现和重叠事件。少于 30 个事件仅供描述。</p><div id="cases"></div>
<details><summary>留出期误差、切换原因与相似历史</summary><pre id="holdout"></pre></details></section>
<section><div class="row"><h2>复盘</h2><select id="period" aria-label="周期"><option>日</option><option selected>周</option><option>月</option><option>季</option></select></div><p id="movers"></p>
<p>实际覆盖区间，首尾可能不足整期。上期信号为期初前 5 日低 Beta 日均差。</p><div id="review"></div></section>
<section><h2>风险与校准</h2><div id="stress"></div><p>留出期 QLIKE 差为候选减 EWMA，负值表示损失较小。样本和区间需同时审阅。</p><div id="models"></div><details><summary>缺失原因、覆盖与多重检验</summary><pre id="cal"></pre></details></section>
<section><h2>行业扩散</h2><div id="industry"></div></section>
<section id="accounts"><div class="row"><h2 id="booktitle"></h2><select id="book" aria-label="组合"></select></div><div id="account"></div><details><summary>归因、情景与组合重叠</summary><pre id="attrib"></pre></details></section>
<section><details><summary>原始诊断、来源与生成环境</summary><pre id="raw"></pre></details><button id="export">导出当前版本 JSON</button></section>
<footer>本地私有研究文件 · 内含所有选中版本的数据，请勿直接分发。时钟为历史回放假设，不代表当时已发布。收益与风险以小数保存，缺失用 — 表示。研究结果不参与交易。</footer></main>
<script type="application/json" id="payload">__DATA__</script>
<script>
const el=id=>document.getElementById(id), {rows,labels}=JSON.parse(el('payload').textContent);
const put=(id,s)=>el(id).textContent=s, fmt=(x,d=2)=>Number.isFinite(x)?x.toFixed(d):'—',pct=x=>Number.isFinite(x)?fmt(x*100)+'%':'—', pretty=x=>JSON.stringify(x,null,2);
function choices(id,opts){const s=el(id),v=s.value;s.replaceChildren(...opts.map(([k,t])=>new Option(t,k)));if(opts.some(([k])=>String(k)===v))s.value=v}
function table(id,head,values){const t=document.createElement('table');for(const [i,row] of [head,...values].entries()){
const r=t.insertRow();for(const val of row){const c=document.createElement(i?'td':'th');c.textContent=val??'—';r.append(c)}}el(id).replaceChildren(t)}
function cards(id,values){el(id).className='cards';el(id).replaceChildren(...values.map(([k,v])=>{const a=document.createElement('article'),b=document.createElement('strong');b.textContent=v??'—';a.append(k,b);return a}))}
const selected=()=>rows[+el('run').value];
function draw(){
 const r=selected(), d=r.diagnostics,h=r.history,t=h.at(-1),s=d.stress;
 put('stamp',r.known+'  ·  模拟可见时间  /  '+r.state+'  /  '+r.basis);
 cards('cards',[['压力',t.pressure],['方向',t.direction],['流动性',t.liquidity],['完整性',t.data_quality],['基准',pct(t.benchmark)],['等权',pct(t.equal)],['上涨占比',pct(t.breadth)],['模型覆盖',pct(t.coverage)],['风格轮动',t.rotation],['市场结构',t.structure]]);
 let nav=1;const y=[0,...h.map(x=>(nav*=1+x.benchmark)-1)],hi=Math.max(...y),lo=Math.min(...y),sy=v=>10+130*(hi-v)/(hi-lo||1);
 const points=y.map((v,i)=>(960*i/(y.length-1))+','+sy(v)).join(' ');
 el('chart').innerHTML=h.some(x=>!Number.isFinite(x.benchmark))?'缺失基准，暂停绘制。':'<svg role="img" aria-label="累计收益" viewBox="0 0 960 150"><path d="M0 '+sy(0)+' h960" stroke="#bacbc5"/><polyline points="'+points+'" stroke="#067a71" stroke-width="2.5" fill="none"/></svg>';
 choices('day',h.map((x,i)=>[i,x.date.slice(0,10)]).reverse());el('day').selectedIndex=0;point();
 choices('style',[['low','低 Beta − 高 Beta'],...Object.keys(d.styles).map(k=>[k,(labels[k]||k)+' · 高减低'])]);style();
 table('cases',['期限','独立事件','均值','无条件','95% 区间','近期负收益日','证据'],Object.entries(d.windows).map(([k,w])=>{const a=w.current_state;return [k+' 日',a.count,pct(a.mean),pct(a.baseline),pct(a.lower95)+' ~ '+pct(a.upper95),a.failures.map(f=>f.date).join(' / ')||'—',a.insufficient?'不足':'待复核']}));
 put('holdout',pretty({windows:d.windows,rotation:d.rotation,similar:d.similar_failures}));period();
 cards('stress',[['日风险',pct(s.daily_sigma)],['相关性趋同',pct(s.correlation_halfway_sigma)],['小盘冲击',pct(s.small_cap_drop_10pct)],['历史 ES 95%',pct(s.es95)],['历史最差日',s.worst_day]]);
 table('models',['组合','模型','实评 / 应评','留出日','标准化 RMS','QLIKE 差','95% 区间'],d.calibration.paired.filter(x=>x.stage==='holdout').map(x=>{const c=d.calibration.coverage[x.book];return [x.book,x.model,c.evaluated+' / '+c.expected,x.n,fmt(x.rms),fmt(x.delta_qlike,4),fmt(x.lower95,4)+' ~ '+fmt(x.upper95,4)]}));
 put('cal',pretty(d.calibration));table('industry',['行业','股票数','日收益','剔除龙头','上涨占比','成交占比','5 日','20 日','60 日新高','60 日新低','净流入（万元）'],r.industry.map(x=>[x.industry,x.n,...[x.ret,x.ex_leader,x.breadth,x.share,x.ret5,x.ret20,x.new_high60,x.new_low60].map(pct),fmt(x.net_flow)]));
 el('accounts').hidden=!r.books;if(r.books){put('booktitle',r.books.synthetic_weights?'示例组合 · 模拟权重':'组合风险');choices('book',Object.keys(r.books.books).map(k=>[k,k]));book()}
 put('raw',pretty(r));
}
function point(){const x=selected().history[+el('day').value];const past=+el('day').value!==selected().history.length-1;
 el('historical').hidden=!past;
 for(const section of document.querySelectorAll('main>section:not(:first-of-type)')) section.hidden=past||(section.id==='accounts'&&!selected().books);
 el('cards').hidden=past;el('cards').style.display=past?'none':'';
 cards('pulse',[['风险观察',x.risk_alert],['数据质量',x.quality_alert],['缺收益股数',x.missing_n],['剔除正贡献前十',pct(x.ex10_up)],['跌幅至少 3%',pct(x.down_tail)],['站上 20 日线',pct(x.above_ma20)],['站上 60 日线',pct(x.above_ma60)],['行业前五留存',pct(x.top5_retention)],['日线封板率',pct(x.seal_rate)],['情绪候选',x.sentiment],['5 日资金强度',pct(x.flow_intensity5)]]);
 put('point',[x.pressure,x.structure,x.rotation,'基准 '+pct(x.benchmark),'等权 '+pct(x.equal),'低 Beta '+pct(x.low_beta),'覆盖 '+pct(x.coverage)].join('  ·  '))}
function style(){
 const k=el('style').value,get=r=>k==='low'?r.diagnostics.beta:r.diagnostics.styles[k],v=get(selected());
 put('basis','暴露 '+v.exposure_date+'  /  实现 '+v.realized_date+'  /  有效 '+v.n+' 股  /  5 日均值的 252 日分位 '+pct(v.percentile_252)+'（有效 '+v.valid_252+'）');
 table('spread',['口径','当日','5 日日均','20 日日均'],[['spread','分组差'],['within','行业内'],['pure','单位标准化暴露纯收益']].map(([a,b])=>[b,...[1,5,20].map(n=>pct(v[a+'_'+n]))]));
 put('interpret','行业配置 '+pct(v.industry_effect)+'  ·  行业内选择 '+pct(v.selection_effect)+'  ·  两端各剔除一只最大贡献股后 '+pct(v.ex_leaders)+(v.spread_1*v.pure_1<0?'  ·  分组与纯收益方向相反':''));
 table('contributors',['主要贡献','行业','分组净权重','收益','贡献'],v.contributors.map(x=>[x.symbol,x.industry,pct(x.weight),pct(x.realized),pct(x.contribution)]));put('detail',pretty(v));
 table('compare',['股票池','日期','版本','有效股数','当日','5 日日均','行业内','纯收益'],rows.map(r=>{const x=get(r)||{};return [r.label,r.day,r.run,x.n,...[x.spread_1,x.spread_5,x.within_1,x.pure_1].map(pct)]}))
}
function period(){const items=selected().review[el('period').value].slice().reverse();put('movers','本期末较上期末分组差变化最大（高减低）  '+items[0].changes.map(([k,v])=>(labels[k]||k)+' '+pct(v)).join('  /  '));
 table('review',['起','止','天数','基准复利','最低覆盖','上期信号','本期低 Beta 日均','期末状态'],items.slice(0,20).map(x=>[x.start,x.end,x.n,pct(x.realized),pct(x.coverage),pct(x.prior_beta5),pct(x.low_beta),x.state]))}
function book(){const b=selected().books,x=b.books[el('book').value];if(!x)return;cards('account',[['日风险',pct(x.daily_risk)],['日跟踪误差',pct(x.daily_tracking_error)],['相关冲击风险',pct(x.correlation_stress?.daily_risk)],['损失 5% 距离 σ',fmt(x.reverse_stress?.absolute?.distance_sigma)]]);put('attrib',pretty({book:x,overlaps:b.overlaps}))}
choices('run',rows.map((r,i)=>[i,r.label+' · '+r.day+' · '+r.version+' / '+r.run.slice(0,6)]));
for(const [id,fn] of Object.entries({run:draw,style,day:point,period,book}))el(id).onchange=fn;
el('export').onclick=()=>{const a=document.createElement('a'),url=URL.createObjectURL(new Blob([pretty(selected())],{type:'application/json'}));a.download=selected().run+'.json';a.href=url;a.click();setTimeout(()=>URL.revokeObjectURL(url),5000)};
draw();
</script></html>"""
