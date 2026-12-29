# 日常查看与数据接入

[最新日报](https://github.com/yuping322/market-risk-engine/blob/reports/latest/market.md) · [报告归档](https://github.com/yuping322/market-risk-engine/tree/reports) · [日常运行](https://github.com/yuping322/market-risk-engine/actions/workflows/daily-market.yml) · [异常记录](https://github.com/yuping322/market-risk-engine/issues)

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

公开指数版在上海时间 16 时前排除当天行情，以沪深 300 的交易日对齐。至少要求中证 1000、沪深 300 和第三个指数，缺失单列。最长容许 14 个日历日的休市或延迟，日期取自源数据。连续重跑同一份指数数据只保留一次提交。完整模型以 FullA 的交易日历为准，禁止用旧行情冒充应有的收盘日。

## 一次性启用 Drive

在 [Actions Secrets](https://github.com/yuping322/market-risk-engine/settings/secrets/actions) 添加仓库密钥 `RCLONE_CONF`，值为含 `[gdrive]` 远程端的完整 rclone 配置。需要能读取上游并向单独的风险目录写入。避免将密钥放在代码、变量、日志或聊天中。无需 Tushare 密钥。配置仅写入运行器临时目录，权限限制为当前用户，任务结束时移除。

|可选 Actions 变量|默认值|用途|
|---|---|---|
|GDRIVE_LAKE_PATH|gdrive:Shared_Quant_Market_Data_FullA|只读输入|
|GDRIVE_RISK_PATH|gdrive:Shared_Quant_Market_Risk|独立输出|

下一次任务自动识别配置。首次手工验收可运行 Daily market，勾选 preview 只读并计算。取消勾选后正式发布。查看 Run isolated Drive research 步骤，确认执行成功且没有跳过。到 Drive 检查两个股票池的覆盖、时间和版本。核对 CURRENT.json、清单摘要和最新研报日期，再用下方客户端读取。只有完整验收通过才能把该版本作为其他项目的研究输入。Drive 中的数据权限需要独立管理。

## 调度与补跑

均按上海时间。计划时间可能因 GitHub 队列延迟。

- 周一至周五 20:37 及次日 06:17 查询上游公开的 routine-data-update.yml 最近运行。最近三小时有最新成功运行才提前计算。另保留 `repository_dispatch` 事件 `qdata-published` 入口，无需接收外部参数。未修改上游仓库或配置跨仓库写令牌。
- 周一至周五 21:47、23:47 以及周二至周六 07:17、09:07 独立检查。即使上游查询失败也会运行。休市沿用最近实际收盘日，同一上游快照、同一日期和同一代码版本直接复用。
- 周日 10:17 运行 [周报](https://github.com/yuping322/market-risk-engine/actions/workflows/weekly-research.yml)。周一至周五 23:37 检查 [月报](https://github.com/yuping322/market-risk-engine/actions/workflows/monthly-calibration.yml)，完整模式按当月首个交易日，指数模式按本月首份可用简报。手动运行会强制生成。风险候选模型只展示样本外比较，不会自动替换。
- [历史回放](https://github.com/yuping322/market-risk-engine/actions/workflows/backfill.yml) 的 start、end 都要填已收盘的交易日，含首尾，单次不超过 20 个交易日。按当前固定快照重建历史，标记 replay。不会改动 CURRENT 或实时历史索引。未授权 Drive 时该任务拒绝运行。
- Drive 写入串行执行，公开报告按日、周、月分别控制并发。异常按任务类型更新同一个 GitHub Issue，恢复后自动关闭。公开简报附件保留 14 天。先看对应 Actions 运行，再按需重跑失败任务。不能以回放恢复 CURRENT。研究复现使用旧版本 ID 与当时的 as_of。

## 完整数据契约

每次只读取一次上游 snapshots/CURRENT，校验 COMMITTED、分区路径、版本号、提交标记及文件摘要后读取最近窗口。使用 433 个交易日，首日用于基准涨跌计算，252 日预热，180 日研究。沪深 300 用于估计 Beta，broad 为可用股票市值加权，csi1000 使用 000852.SH 最近可用成分权重，最多前推 45 个日历日。此处的基准收益由昨日股票权重重建，可能与公布指数不同。

行情表换手率按小数转为百分点。缺失时使用 FullA daily_basic 追加的 turnover_ratio 原始百分点，历史表单位需在首次实盘接源时核对。财务只使用更早公告，行业只使用当时已观察到的分类。模型要求最近 181 日估计窗口行业权重覆盖至少 90%，完整 FullA 估值每日不少于 4000 只，模型权重覆盖至少 90%，实现收益权重至少 95%，六项指标齐备，风险共同样本至少 60 日。集合或风险模型不合格时不能推进正式版本。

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

完整包包括 Markdown、JSON 和两个股票池的 HTML、PDF。不可变目录先写入再回读校验，最后复查旧指针并更新 CURRENT。依赖单写入者，不支持其他进程同时改写指针。历史索引仅收录正式日报，避免补算污染可见历史。交易日 as_of 为 15 时，known_at 为本次计算完成时间，published_at 为远程文件校验后登记版本的时间，下一交易日 15 时到期。实际源数据逐笔到达时间不可由历史公告日期恢复。所有产物仅供研究。

## 只读客户端

可在本地仓库运行 `python -m pip install './src/market_risk_client[tables]'`。独立包无模型依赖。只读 JSON 时可省略 tables。远程读取需要 rclone，传入同步到本地的根目录即可离线读取。为复现固定代码和数据版本。

```python
from market_risk_client import open_client
from market_risk_client.consumers import research_view

client = open_client(universe="csi1000")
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

每个客户端固定读取一次指针。as_of 需要带时区，读不到未来发布的修订。latest 拒绝过期、未知版本、摘要错误或时点不一致的数据。history 按查询截止时刻可见的每个交易日最后一次发布取值，逐日回测应逐决策时刻构造客户端。默认缓存目录为 ~/.cache/market-risk，缓存文件按摘要复核。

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
