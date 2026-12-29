# 0.2.0 本地交付与运行说明

2026-12-29 · 本版在 0.1 研究基线之上增加跨阶段复核、数据回执、日更、恢复和独立对账。当前所有输出均限定为本机研究使用。没有对外连接和下单权限。

## 一、先看结果

已安装目录内的 `runs/v0.2/index.html` 是统一入口，可直接打开。上半部按股票池切换，报告中可切换五种历史曲线和交易日。报告下方是截止日证据。下半部是费用对账、逐笔异常及 20 个单日归档。源码包不带行情、账户和回放文件。

| 回放 | 截止日 | 回放长度 | 末日模型 / 基准 | 基准权重覆盖 | 完整校准日 | EWMA 标准化均方根 |
|---|---|---:|---:|---:|---:|---:|
| index，中证 1000 历史样本 | 2026-06-10 | 180 | 999 / 1,000 | 99.93% | 96 | 1.142 |
| early，较早宽样本 | 2024-12-31 | 200 | 4,999 / 5,076 | 99.22% | 54 | 1.320 |
| broad，较近宽样本 | 2026-06-10 | 160 | 5,112 / 5,195 | 97.63% | 22 | 0.800 |
| fixed，QData 转换测试 | 2026-06-10 | 100 | 259 / 259 | 100% | 38 | 0.878 |

前两项重新提取了股息、融资和跨资产序列。较近宽样本使用上版留存的历史输入，未补齐新增红利和外部市场列。宽样本基准受本机可用文件限制。固定快照为接口验证用抽样。不能把模拟时钟、基准归一结果和股票样本外推到实盘。

四套结果均通过真实 FPE 读取器的九项检查。[中证 1000](checks/v2-index-fpe.json) · [早期](checks/v2-early-fpe.json) · [近期](checks/v2-broad-fpe.json) · [转换测试](checks/v2-fixed-fpe.json) · [求解器](checks/v2-solver.json) · [测试](checks/v2-tests.txt)

### 研究结论与限制

1. 低 Beta 案例能分别查看分组、行业内、纯收益、主动暴露和假设冲击。日高减低与低减高符号相反。股息用除息日严格早于当日、过去 365 天的税前每股派现总和除以收盘价，除息记录缺失不当零。若尾部大量同分，红利仅对分界上的股票等比例分摊。旧定义采用方式见 [逐维处置](migration-status.csv)。
2. 每日用前一期可见数据估计 EWMA、普通样本、三阶 Newey–West、特征值调整、市场波动缩放和结构化特质风险。特征值版本固定种子 29，12 次模拟，属低成本对照。结构化模型用至少 30 个残差样本的个股拟合对数特质方差，岭惩罚 10，市场截距不惩罚。按可用历史在个股与结构预测间加权。
3. forecast_pairs.csv 只收录完整持仓收益可得的组合日，覆盖基准、等权、小盘、大盘、低 Beta 和样本数达标的行业。model_validation.csv 给出样本数、标准化均方根、两倍波动以外的比例和 QLIKE。标准化均方根以 1 为参考。QLIKE 为 log(预测方差) 加实际收益平方除以预测方差，同样本里越低越好。指数样本最低为特征值校正，较早宽样本为普通样本，较近宽样本为 Newey–West。现有证据不支持统一更换估计器。风险文件仍用 EWMA。
4. style_evidence.csv 按已观察的风格收益采用 5 个观测的循环分块重抽样，999 次估计均值区间、双侧检验并作 Benjamini–Hochberg 校正。样本不足 30 个观测留空。该检验描述历史差异，不能证明预测能力。state_holdout.csv 单独记录状态预测与基线。weekly.csv 可能含首尾不完整周。
5. 资金数据按实际行数和单位展示。融资为滞后一日的可见来源合计，来源数量改变时五日变化留空，缺交易所标识不能保证同源。SHIBOR、QVIX、期权和基差不作股票截面排序。行业、资金、股息有缺失时报告保留缺项。
6. 组合压力可查看 100%、50%、25% 成交量条件下 1、3、5、10 日的未变现权重，每日参与率假定 10%。缺交易量按无变现能力估计。securities.csv 提供逐股情景贡献。归因仅对可逐日核对的连续区间链接，早期两个示例各 4 天，近期宽样本小盘动量 6 天，中证 1000 两个示例各 20 天。模拟持仓不代表账户表现。

## 二、账户复核

用本机 ETF 策略历史模拟运行的四份 Parquet 独立核对 2018-01-03 至 2026-07-31，共 2,080 个交易日、1,434 条成交、9,085 行持仓。保留失败状态。原账本未修改。

- 收盘净值与现金加持仓、净收益、总成本桥接都能在 0.01 元内核对。85 日现金按列示显式费用复算差额超过容差，最大 1.635153 元。费用偏差集中于 92 条部分成交的卖单。按实际成交金额的 4 个基点另加税费对照，85 日差额均消失。该假设仅作定位，不能证明策略合同或原始收费规则。
- 2021-02-08 的 159915.SZ 持有 300 份，收盘价为空，账面市值为零。原始记录共 86 天未通过。没有用相邻日价格补值。
- ledger/differences.csv、unpriced.csv、fee_exceptions.csv、fee_diagnostic.csv 和 bridge.csv 分别保留原始检查、缺价行、逐笔费用差、替代口径和现金损益桥。tracking_groups.csv 是跟踪标的分组。真实穿透需要对应日期的披露持仓。

```sh
.venv/bin/mre reconcile --root /path/to/ledger --out runs/ledger-new --fee-bps 4
.venv/bin/mre expand --positions examples/etf_positions.csv --components examples/etf_components.csv --output local/lookthrough.csv
```

对账接受同名 CSV 或 Parquet。表名和必需列见 src/market_risk/ledger.py。每次处理一套独立账户日历，日期按日对齐。cash_before_execution 包括当日分红和其他现金流，成交金额已反映执行价，现金只再扣佣金、交易费和税。总费用另含滑点、冲击与折溢价。净值变动剔除外部资金。其他账本需先映射成该约定。穿透仅一层，取当日已生效、披露日在前且未超过 120 个自然日的最近披露。未知和现金独立保留，不把缺口归一给已知股票。

## 三、数据与日更

[QData 测试回执](checks/v2-qdata.json) 固定了测试快照。没有发现可直接使用的本机正式 QData 快照。本次用 QSearch 本地档案等间隔抽取证券，构造五张兼容表并通过 quant-data-platform d8d6b28 的 fulla_snapshot 和 DataQuery 实际读回，产出 126,965 行。测试中的估值、行业和财务观测日期为重建值，不是历史采集回执。转换工具按固定版本读取，排除未来公告，拒绝歧义版本。行业从 fetch_date 向后，财务在公告次日后可用。估值采用当日已发布值。分析师选项读取 EPS 一致预期，要求明确映射日期，实际数据尚未校验。

```sh
# 只在含 qdata 的环境运行转换工具
python tools/qdata_panel.py --root /path/to/store --snapshot SNAPSHOT_ID --benchmark 000300.SH --output local/frozen.parquet
# 两个输入均含带时区的 published_at 和 observed_at
.venv/bin/mre assemble --panel local/base.parquet --append local/revisions.parquet --output local/merged.parquet
.venv/bin/mre daily --panel local/merged.parquet --asof 2026-06-10 --days 120 --store runs/daily-test
.venv/bin/mre backfill --panel local/merged.parquet --end 2026-06-10 --count 20 --days 75 --store runs/history-test
.venv/bin/mre status --store runs/v0.2/history20 --expected 2026-06-10
```

assemble 对每一交易日与证券，按公布和实际获取两者较晚的时间选取当日 20 点之前含 20 点的最终可见版本。没有及时记录或同刻冲突即失败。追加输入与整表运行在测试样本中一致。当前仍重算所需历史窗口，未声称所有计算已增量化。daily 以内容摘要和参数复用输出，使用进程锁、隔离目录、完整性和覆盖率检查、原子 CURRENT.json 指针。回补旧日不让当前版本倒退。显式切换用 `mre recover --store 目录 --key 历史子目录名`。status 要传入预期交易日才检查时效。退出码 0 为成功，1 为异常，2 为部分、过期或对账失败。

实际回放 2026-05-14 至 2026-06-10 的 20 个交易日。第 18 次写入时磁盘不足，前 17 个已发布版本保留并在重试时复用。再次执行 20 次全部复用。已回退到首日并确认过期提示，再恢复末日。历史回放不代替真实连续运行观察。

## 四、无人值守入口

```sh
.venv/bin/python examples/receipts.py local/inbox-demo
.venv/bin/python tools/scheduled.py --inbox local/inbox-demo --store runs/demo-day --expected 2024-06-28
.venv/bin/python tools/scheduled.py --inbox local/inbox --store runs/daily --plist local/job.plist
```

日更脚本要求 calendar.json 明确列出日期为 open 或 closed，文件名 YYYY-MM-DD.ready.json，字段 session、panel、clock、sha256。clock 必须为 dual，面板路径必须在收件目录内。校验两种时间、内容摘要和截止日，遇到异常记录 events.jsonl 并退出。模板按本机时间 20:10、21:10、22:10 尝试。仅生成模板，不安装系统任务。未提供持续更新的真实收件数据、交易日历、真实题材成分、分析师快照、黄金与信用序列、券商对账单或 ETF 披露明细，因此这几项无法完成真实生产验收。没有改变其他项目、交易或纸盘。
