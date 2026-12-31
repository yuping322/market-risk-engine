# 日常查看与数据接入

[最新日报](https://github.com/yuping322/market-risk-engine/blob/reports/latest/market.md) · [报告归档](https://github.com/yuping322/market-risk-engine/tree/reports) · [日常运行](https://github.com/yuping322/market-risk-engine/actions/workflows/daily-market.yml) · [异常记录](https://github.com/yuping322/market-risk-engine/issues)

## 每天从这里开始

1. 在 [Daily market](https://github.com/yuping322/market-risk-engine/actions/workflows/daily-market.yml) 的运行结果页看 Summary。先核对交易日，再看指数涨跌家数、大小盘差、波动回撤和五日压力观察。指数家数不能当作上涨股票占比。模拟观察沿用[登记规则](acceptance/research-90.md)，不会触发交易。历史简报可从[公开日期索引](https://github.com/yuping322/market-risk-engine/blob/reports/daily/README.md)按天打开。
2. 私有 Drive 收藏 `Shared_Quant_Market_Risk/00-每日看板.pdf`。第一页面向日常阅读，列出两个股票池的基准、广度、压力和报告入口。第二页看风格分组、行业与市场内部表现。点击链接读深度报告。交互研究台需要下载到本地用浏览器打开。
3. 过去某一天只查 `01-按日查看/YYYY-MM-DD.pdf`。文件名使用交易日期，次日早上补跑仍归前一交易日。首页可点击最近十个有材料的日期，点「全部日期」进入文件夹。没有当天资料时核对上一份的日期，查看[独立巡检](#每日交付巡检)。
4. 同一天优先展示 CURRENT 索引收录的正式日报。没有正式日报时，优先展示明确标注的历史回放，其次为有限观察。另一份可用材料单列链接。当天只有公开简报时先生成标有「仅公开指数」的速览。正式报告到达后沿用同一个日期链接。正式标签只说明当时发布过，不能证明现在仍有效、按时自动交付或满足跨月验收。回放使用事后信息，观察不含完整风险模型。周报、月报、模型原件仍在原路径。

阅读 PDF 是可刷新的副本，原始研究包和历史回执保持不变。日报与回放完成后自动整理，先核验按日文件，再更新固定首页。更新失败时先看 Actions 摘要，旧首页的日期不会自动变化。需要单独刷新时手动运行 Daily market，选中 `reader_only`，保留 `preview` 为关闭。该操作用公开指数更新 reports 并从已有研究包重建阅读入口，不发布模型、不计入自动交付。勾选 `preview` 不写入。请勿将个人文件放进阅读副本路径，避免同名冲突。

## 先看数据状态

仓库已公开。每次先核对 reports 分支的 latest/status.json 和报告交易日期。公开任务只使用腾讯指数行情，GitHub 的报告、摘要、附件均不读取 Drive 结果。Drive 任务运行在独立的机器上，仓库权限为只读。密钥、模型输出、私有报告和数据错误详情不会通过该任务发布到 GitHub。公开 Issue 仅记录任务类型和运行链接。

|查看位置|状态|含义|
|---|---|---|
|reports/latest/status.json|index_only|公开指数简报可读，无法据此判断 Drive 模型是否就绪|
|reports/latest/status.json|failed|上一次公开简报生成失败，需核对保留报告的交易日|
|Drive operations|partial|行业历史不足，只读观察值，未更新最新模型|
|Drive 发布清单|verified|完整研究包通过校验，只有正式日报能推进 CURRENT.json|
|Drive 发布清单|replay|历史重建，未纳入当前版本索引|

只有原仓库 main 分支的计划任务、手工触发和预设的上游事件可以运行发布任务。拉取请求仅执行只读 CI。CI 会对已拉取的全分支历史运行 Gitleaks，校验工作流语法，并测试公开简报与 Drive 数据隔离。收录任何新的 Actions 依赖时，固定完整提交哈希，核实来源。

公开指数版在上海时间 16 时前排除当天行情，以沪深 300 的交易日对齐。至少要求中证 1000、沪深 300 和第三个指数，缺失单列。独立只读任务从已提交的交易日历给出应到日期，公开任务只接收 ISO 日期。行情必须精确匹配。日历不可用时公开任务按最近已收盘工作日保守检查，遇到无法确认的休市就保留旧报告，日历故障仍告警。连续重跑同一份指数数据只保留一次提交。完整模型以 FullA 的交易日历为准，禁止用旧行情冒充应有的收盘日。

## 一次性启用 Drive

在 [Actions Secrets](https://github.com/yuping322/market-risk-engine/settings/secrets/actions) 添加仓库密钥 `RCLONE_CONF`，值为含 `[gdrive]` 远程端的完整 rclone 配置。需要能读取上游并向单独的风险目录写入。避免将密钥放在代码、变量、日志或聊天中。无需 Tushare 密钥。配置仅写入运行器临时目录，权限限制为当前用户，任务结束时移除。

|可选 Actions 变量|默认值|用途|
|---|---|---|
|GDRIVE_LAKE_PATH|gdrive:Shared_Quant_Market_Data_FullA|只读输入|
|GDRIVE_RISK_PATH|gdrive:Shared_Quant_Market_Risk|独立输出|

下一次任务自动识别配置。首次手工验收可运行 Daily market，勾选 preview 只读并计算。取消勾选后正式发布。查看 Run isolated Drive research 步骤，确认执行成功且没有跳过。到 Drive 检查两个股票池的覆盖、时间和版本。核对 CURRENT.json、清单摘要和最新研报日期，再用下方客户端读取。只有完整验收通过才能把该版本作为其他项目的研究输入。Drive 中的数据权限需要独立管理。

## 调度与补跑

均按上海时间。计划时间可能因 GitHub 队列延迟。

- 周一至周五 20:37 及次日 06:17 提前检查 FullA 实际发布。已确认上一日回执但新数据尚未到时显示 waiting_upstream，不算当日成功，也不关闭故障单。另保留 `repository_dispatch` 事件 `qdata-published` 入口，无需接收外部参数。未修改上游仓库或配置跨仓库写令牌。
- 周二至周六 01:17、03:17、05:17 分别只读检查，覆盖夜间回补后上游快照发生变化的情况。09:30 前确认上游已发布且联合版本缺失时才补跑日报。仅缺公开简报时只更新阅读入口。已交付、上游未到、检查异常或晚于开盘时不触发额外写入。计划时间不能保证开盘前完成。
- 周一至周五 21:47、23:47 以及周二至周六 07:17、08:03 例行核对，数据未到会失败并告警。08:03 至开盘留有 87 分钟，排队和计算仍可能超时。休市沿用最近实际收盘日。相同输入、运行环境、代码和触发类别通过回读后可复用。
- 周日 10:17 运行 [周报](https://github.com/yuping322/market-risk-engine/actions/workflows/weekly-research.yml)。周一至周五 23:37 检查 [月报](https://github.com/yuping322/market-risk-engine/actions/workflows/monthly-calibration.yml)，完整模式按当月首个交易日，指数模式按本月首份可用简报。手动运行会强制生成。风险候选模型只展示样本外比较，不会自动替换。
- [历史回放](https://github.com/yuping322/market-risk-engine/actions/workflows/backfill.yml) 的 start、end 都要填已收盘的交易日，含首尾，单次不超过 20 个交易日。按当前固定快照重建历史，标记 replay。不会改动 CURRENT 或实时历史索引。未授权 Drive 时该任务拒绝运行。
- Drive 写入串行执行，公开报告按日、周、月分别控制并发。异常按任务类型更新同一个 GitHub Issue，恢复后自动关闭。公开简报附件保留 14 天。先看对应 Actions 运行，再按需重跑失败任务。不能以回放恢复 CURRENT。研究复现使用旧版本 ID 与当时的 as_of。

## 每日交付巡检

同一交易日也可能有多次上游发布。早版通过后，FullA 补充数据会改变快照。遇到这种情况，应暂停下游引用，等自动重算并核对新回执。自动日报发布新版本后，以及上游事件复用已有版本后，会在同一次 Actions 运行中另起 `confirm_delivery` 复核。它独立读取上游和双池，完成前再次比对两个当前指针，并将回执写入 Drive。原有独立定时巡检继续运行。手动预览不触发补发。

看板和日期档案标明该版本的上海发布时间与到期时间。刷新首页时若最新上游与当日报告不一致，首页会标为“等待重算”，日期档案仍保留原报告。PDF 只反映刷新时的信息，引用前看最近的复核结果。08:50 的公开简报收件只证明公开文件当时可见，不能代替双池核验。

[Delivery health](https://github.com/yuping322/market-risk-engine/actions/workflows/delivery-health.yml) 独立于日报，周一至周五 23:16、周一至周六 08:37 和 09:16 检查实际产物。即使日报从未启动，也可发现缺报。检查结果按上海检查日期写入 Drive 的 `health/daily/YYYY/MM/DD/<运行号>-<尝试号>/health.md` 和 `health.json`。手动运行默认 preview，只检查，不写入、不发告警。手动预览发现交付失败时任务也会失败。预警和过期后的历史复核仍单列在摘要中。盘前调用会将可补跑的检查结果交给日报任务。

|摘要|如何处理|
|---|---|
|verified|同一应到日的公开简报、FullA 回执和自动联合发布通过。仍要按[跨月规则](SERVICE.md)单独验收|
|retrospective|早间检查延迟至交易日 15 时后，或核验过程中版本到期。仅证明到期前的历史交付，不能据此继续使用旧版本，也不关闭告警。缺报、破损、回执或版本不匹配仍会失败|
|upstream、source、calendar|检查上游清单、指针、快照提交、交易日历及读取权限。试跑和跳过不会产生可用的新回执|
|public、joint|检查公开分支和双池模型及报告。手工发布、回放、观察、过期与错版都不能证明自动交付|
|source_changed、release_changed|上游快照不匹配或检查期间联合指针改变。查最新日报和复核，旧回执不单独证明恢复|
|expired、session|版本已过期或交易日不符。仅供回看，勿当作当前版本|
|missing、damaged、invalid|缺少材料、文件摘要不符或其他核验失败。检查发布与读取权限，不手工修改指针|
|weights_due、weights_expired|中证 1000 最新有效权重距 45 日上限剩 10 天以内会预警。应到日超过上限失败|
|calendar_due、history_due|日历距离末个交易日不超过 30 天，或每月 6 日结束后仍无当月历史修订。核对上游刷新及历史核验|
|missing_config、unverified、runner|查 Actions 配置、依赖安装及 Drive 权限。检查器无法启动或写入时可能没有 Drive 记录|

[异常单](https://github.com/yuping322/market-risk-engine/issues)按任务归集。预警也会开单，只有对应检查恢复才自动关闭。定时任务取消或超时另有完成事件检查。GitHub 全站或整个仓库调度停摆会同时影响日报和巡检，外部观察应核对巡检本身的运行时间。08:50 尚无当次结果时记录缺口，开盘前再核对。次晨补到可满足开盘前可见，跨月连续验收仍要求收盘当日发布。

同一输入复用时若清单指向的核心文件缺失或摘要不符，下一次正式运行重新计算，生成新发布号并回读。原文件原样保留。指针损坏、权限异常或上游中途换版会阻止联合更新。请先排查对应异常，再重跑日报。禁止手改索引或以回放替代当天结果。

## 完整数据契约

每次固定上游 snapshots/CURRENT，核对根 manifest.json 的 v2_snapshot_id、routine.snapshot、through、写入时刻及行情、指数、估值的实际末日。计算结束和联合指针推进前再次核对。历史回放不套用当日发布条件。读取器校验 COMMITTED、分区路径、版本号、提交标记及文件摘要后读取最近窗口。默认请求 509 个交易日，首日用于基准涨跌计算，252 日预热，最多 256 日风格历史。模型仍用 180 日估计。短前缀按池单独检查，长分位不够保持缺失。沪深 300 用于估计 Beta，broad 为可用股票市值加权，csi1000 使用 000852.SH 最近可用成分权重，最多前推 45 个日历日。此处的基准收益由昨日股票权重重建，可能与公布指数不同。

行情表换手率按小数转为百分点。缺失时才使用 FullA 估值换手率。主库逐行识别 `_unit_version`，无版本列的旧表按百分点读取，已有版本列但行标记为空的记录缺少单位证据，不作换手率补值。`shares-cny-ratio-v1` 按小数乘 100。独立历史修订按清单 `turnover_unit` 区分 `percentage_points` 和 `ratio`，未知单位拒绝加载。财务只使用更早公告，行业优先使用当时已观察到的分类，缺失时可按下述有效区间重建。模型要求最近 181 日估计窗口行业权重覆盖至少 90%，完整 FullA 估值每日不少于 4000 只，模型权重覆盖至少 90%，实现收益权重至少 95%，六项指标齐备，风险共同样本至少 60 日。集合或风险模型不合格时不能推进正式版本。

```text
CURRENT.json
releases/YYYY/MM/DD/<id>/manifest.json
                      market_snapshot.json  risk_model.json
                      style_returns.parquet  exposures.parquet
                      industry_rotation.parquet  regime.json
                      risk_alerts.json  quality.json
                      csi1000/...
history/{factor_returns,market_state,industry,specific_returns}/<universe>/YYYY/MM/DD/<id>.parquet
calibration/YYYY/MM/DD/<id>/<universe>/*.parquet
reports/{daily,weekly,monthly,backfill}/YYYY/MM/DD/<id>/
operations/<id>.json
```

完整包包括 Markdown、JSON、studio.html 和两个股票池的 HTML。PDF 失败时记录警告并保留其他格式。不可变目录先写入再回读校验，最后复查旧指针并更新 CURRENT。依赖单写入者，不支持其他进程同时改写指针。历史索引仅收录正式日报，避免补算污染可见历史。交易日 as_of 为 15 时，known_at 为本次计算完成时间，published_at 为远程文件校验后登记版本的时间，下一交易日 15 时到期。实际源数据逐笔到达时间不可由历史公告日期恢复。所有产物仅供研究。

## 只读客户端

可在本地仓库运行 `python -m pip install './src/market_risk_client[tables]'`。独立包无模型依赖。只读 JSON 时可省略 tables。远程读取需要 rclone，传入同步到本地的根目录即可离线读取。为复现固定代码和数据版本。

```python
from market_risk_client import open_client, open_joint
from market_risk_client.consumers import research_view

# 下游调度器提供应到交易日，示例日期需要替换。不要从待验报告倒推日期。
pools = open_joint(expected_day="2026-12-29")
client = pools["csi1000"]
assert pools["broad"].record["id"] == client.record["id"]
snapshot = client.market.latest()
risk = client.risk.latest()
styles = client.styles.latest()
sectors = client.industries.latest()
day = client.record["day"]
observations = client.market.history(day[:8] + "01", day)
view = research_view(client, "factor-portfolio-engine")
pinned = open_client(universe="csi1000", release_id=client.record["id"],
                     as_of=client.record["published_at"])
assert pinned.risk.latest()["schema_version"] == "risk_model/2.0"
```

独立客户端 0.5.0 的 open_joint 只取一次联合指针，四份数据全部校验通过后返回双池。可用 joint_research_view(project, expected_day=...) 一次读取两池的指定项目视图。独立产品可分批更新，不能混用多个 latest。as_of 需要带时区，读不到未来发布的修订。latest 拒绝过期、未知版本、摘要错误或时点不一致的数据。history 按查询截止时刻可见的每个交易日最后一次发布取值，逐日回测应逐决策时刻构造客户端。默认缓存目录为 ~/.cache/market-risk，缓存文件按摘要复核。

|下游项目|只读用途|
|---|---|
|factor-portfolio-engine|risk_model/2.0，离线校验暴露、协方差与特异方差|
|alpha-governor、factor-evaluation|市场状态、风格分组和回归差异|
|strategy-evaluation、etf-strategy-admission|市场和行业维度的分组复盘|
|strategy-builder|市场、风格和行业研究|
|short-alpha-admission|风险与市场环境对照|
|qsearch|四种研究数据的联合分析|
|equity-valuation-risk|风险结构和行业轮动|

上述入口只返回数据，未改动任何下游决策、准入或下单逻辑。禁止直接把 GitHub 指数简报当作风险模型输入。

## 发布回读与研究字段

Actions 摘要的 Drive 行区分 missing_config、preview_only、verified_current、verified_existing、archive_only、not_due 和 failed。正式或预览缺配置均失败。日报在更新 CURRENT 或复用版本后，从两个股票池分别读回当前市场快照和风险模型，检查版本、摘要和截止时点。跳过和仅归档的任务不能作为新日报凭证。公开分支始终只给指数结果。

完整快照 metrics 的 direction 取当日基准收益符号，structure 为旧 state 的结构释义。pressure 在跌幅至少 3% 或上涨占比不足一成时为显著承压，跌幅至少 2%、上涨占比不足三成或二十日日波动高于 2% 时为承压。rotation 描述风格，liquidity 以换手中位数相对过去二十日中位数的 0.7、1.3 倍划分。data_quality 标记数据缺口。均为描述性规则，未经预测能力验证。

calibration_audit 按实现日保留预热、模型不可用、拟合失败、权重缺失和入样原因。missing_weight 相对于前一日建模基准。calibration.common_day_scores 仅用基准、小盘、低 Beta 均有 EWMA 预测且基准过去二十日波动可用的日期。比较基准 EWMA 与滞后波动，分开报告两个风格篮子。无共同日期时均方根与损失为空。

## 只读模拟组合检查

运行 `python -m tools.overlap --holdings books.csv --fills fills.csv --out local/review`。持仓列为 date、book、symbol、weight（净值占比），可附 pb_q、vol20_q（0 至 1 分位），缺失单列。各账按净值和已投资部分分别比较，重叠取同一标的较小权重之和。低市净率与低波动分位均不超过三分之一计共同暴露。不要合并母子账。不同日期各自计算。

可选成交列为 date、book、symbol、side（buy 或 sell）、filled_shares、filled_notional、capacity_shares。按账、日、标的和方向预先汇总，假定同日同向共用最小容量，比较独立与共享的成交金额加权缺口。结果仅反映按历史成交比例放大的模拟压力。输入和结果保留本机，不进入发布工作流。


## 独立产品与联合读取

每日分别校验 products/{broad,csi1000}/{market,risk}/CURRENT.json。单个池缺失或仅市场合格时，其余通过的产品可以更新，联合 CURRENT 保持上一完整版本。部分失败仍记入私有 operations 并将任务标为失败。旧版本过期会被客户端拒绝。周报、月报、回补和预览不推进任何产品指针。独立发布的同名日期可能来自不同批次，跨池或跨产品计算只用联合入口。

```python
from market_risk_client import open_client, open_product
root = "gdrive:Shared_Quant_Market_Risk"
joint = open_client(root, universe="csi1000")
snapshot = joint.market.latest()
diagnostics = joint.research.latest()
market = open_product(root, universe="broad", kind="market").latest()
```

研究诊断从 0.4 开始提供，读取更早的归档时该字段不可用。私有研报目录中的 studio.html 可下载离线查看，页内历史时钟属于计算假设。正式发布时间以联合回执为准。详见 [研究台说明](V04.md)。

## 首次接入时的观察报告

当且仅当两池都因行业或估值历史覆盖不足无法出完整模型、各自最近 20 日的基准和分组检查通过，日、周、月任务才可单独完成观察报告。预演状态为 `preview_observation_only`，不会写 Drive。正式状态为 `verified_observation_only`，表示私有观察文件已写入、按内容回读通过。该状态会将正式交付标为失败并告警。保留观察文件，不推进市场或风险指针，不计入 20 日完整运行验收。行业和估值历史都达到门槛后自动走完整计算。其他数据异常仍然失败，`failed_*` 只指示代码阶段及行号。

从 Drive 私有输出目录进入 `reports/daily/YYYY/MM/DD/daily-YYYY-MM-DD-<run>-<attempt>/market.md` 查看。JSON 中 `status=partial`，两池分别提供上涨占比、有效证券数、原始高减低分组差和单列的低减高 Beta 日均差。它们未经行业或其他风格控制，不能替代风险矩阵。对应回执位于 `operations/<id>.json`。请以报告交易日期判断新鲜度。读取远端输入时仅批量下载固定快照指定的分区对象，仍逐文件验证提交标记、版本和摘要。

观察版也按昨日池内权重重建当日涨跌，保留有收益的权重比例，列示 20 日波动、方向和压力。缺失收益不当作零，按有收益的权重重新归一。这里只用价格与广度，不给出依赖行业历史的结构判断。


估值历史检查仍对完整模型逐日要求至少 4000 只正市值。观察版单独取 252 天预热和 21 个交易日。长窗口存在估值缺口时，观察期每天至少需要 4000 只有收益的报价，缺口日屏蔽市值、市净率和市盈率。若缺口涉及这 21 日，全市场统一按前日有报价股票等权重建，报告明确标注。否则保留市值加权。中证 1000 始终使用可见的指数成分权重。私有 operations 回执包括缺口日期，观察报告不能代替正式指数和风险数据。

## 历史缺口的修复与复核

[上游历史任务](https://github.com/yuping322/quant-data-platform/actions/workflows/fulla-history.yml)支持手动触发，每月 6 日北京时间 11 时 12 分刷新最近 320 个交易日。它先校验 FullA 主快照，再独立获取申万一级行业历史成员和逐日估值。上传至 FullA 根目录下的 `history/releases/<id>/`，回读成功才更新 `history/CURRENT.json`，不修改主库。上游修订失败时先检查其工作流，禁止直接编辑指针或自行拼接分区。

风险任务每次固定两个快照版本，校验来源、摘要、单位和时间。缺少修订指针时只读原库，修订指针存在但内容不合法时停止运行。一个交易日的主库已知正市值样本少于 4,000 只才按整日替换。行业仅在主库没有可见记录时，按申万纳入至退出日期的闭区间补充，且只在修订快照覆盖范围内生效。行情预热日没有有效市值时不分配市值权重。行业、估值、模型和实现收益校验照常执行。

回放归档中每个池的 `replay/` 保留整个估计窗口的市场状态、行业、因子收益和个股残差。根目录为全市场，`csi1000/` 为中证 1000。报告的 `history_revisions` 和矩阵的 `extensions.history_revision` 记录实际获取时间和修订摘要。历史有效期不代表原始接收时间，使用修订的回放没有实时有效窗口，不计入正式运行天数。下游线上依赖请走既有日报读取接口，离线复核按 release ID 和清单摘要固定版本。

## 例行重跑与故障判定

- 日更预检仅在快照、时间及三张收盘表回执一致、但尚未覆盖应到交易日时返回 `waiting_upstream`。独立巡检将其标为 `upstream_pending`，仍计入未交付。字段矛盾或回执损坏报 `upstream`，不能按等待处理。
- 公开指数主接口返回过期、短缺或与沪深 300 最近 61 个收盘日不对齐的行情时，尝试备用接口。两次失败仍须满足沪深 300、中证 1000 和至少一个其他指数的门槛。自动月报已存在时直接跳过取数。
- 公开巡检和盘前留档共用时间、状态和数值检查。第 3 版日报还核对 Markdown 正文、首页、日期目录和当日副本。同日重跑重新取得有效行情后可修复这些副本。拒绝回退到更早交易日或覆盖已验证报告。
- 联合日报巡检和复用还核对三个 HTML、清单列出的 PDF、研究诊断和风险检查文件的摘要。生成 PDF 失败时仍保留 HTML 并记录告警。已发布附件丢失或摘要不符时，日更在新运行编号下重建，保留旧版本供排查。
