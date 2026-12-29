# 历史行业分类与估值恢复手册

[交付索引](../DELIVERIES.md) · [上游重建](https://github.com/yuping322/quant-data-platform/actions/workflows/fulla-history.yml) · [双池独立核对](https://github.com/yuping322/market-risk-engine/actions/workflows/history-audit.yml) · [模型回放](https://github.com/yuping322/market-risk-engine/actions/workflows/backfill.yml)

## 重建解决什么问题

申万成分的纳入日和退出日描述分类有效期。某交易日的估值描述那天的市值等字段。实际重新取得这些记录的时间为 observed_at。三个时间分别保存。恢复的是可按来源、版本和摘要复核的历史数据。要证明某一天开盘前已经拿到信号，仍需当时的发布和接收证据。

原库保持不变。风险引擎按[历史读取规则](../CLOUD.md#历史缺口的修复与复核)补足缺口。原库有可见行业时优先保留。历史区间含首尾两日，到期或区间之间无分类时留空。可用正市值少于 4,000 只的交易日才整日使用修订估值。禁止用今天的行业表向过去填充。

## 查一个历史版本

1. 在 FullA 的 history/CURRENT.json 读取 id 和 sha256。核对 history/releases/对应版本/manifest.json 的 SHA-256、状态和观察时间。回看旧版本时使用验收回执中保存的指针，不用新的 CURRENT 推断旧结果。
2. 用清单中的 base_snapshot 取得原行情、旧估值、交易日历和指数权重。按 [read_frames](../../tools/revisions.py) 核对行业、估值的分区路径、提交标记、逐表来源和 Parquet 摘要。
3. [独立核对任务](../../.github/workflows/history-audit.yml) 在每月 6 日上海时间 13:27 检查届时已发布的修订。可在上游完成后手动运行。确认回执的 pointer.id 与目标版本相同。若上游延迟或失败，成功核对旧版本也不表示本月已更新。
4. 在市场风险 Drive 的 history-audit 目录按修订版本、运行号和尝试号查找。review.md 是摘要，sessions.csv 是逐日证据，receipt.json 保存来源、检查时刻、代码版本和 CSV 摘要。三件文件不含个股持仓。CSV 只保留聚合数值。
5. 将同一个目录下载到本机仓库的 `local/history-review/`，在仓库根目录按顺序运行[复核笔记本](history-check.ipynb)。校验哈希并复算通过数量。若要对照旧版，分目录保存各次下载。

## 怎样解释逐日证据

| 字段 | 解释 |
|---|---|
| members、valuations | 按交易日统计有效行业成员和正市值样本。核对清单最小值，校验原始日期唯一性和行业区间无交叠 |
| base_positive_cap、base_undated、base_later、base_eligible | 原库正市值、无有效发布日期、晚于交易日、发布日期不晚于交易日的证券数。按各类单独去重，不保证加总相等 |
| compared、agreed | 同日同证券只比较原库唯一且两边市值有效的记录。允许误差为 0.01 元加修订市值的百万分之一。差异不自动覆盖旧记录 |
| quoted、matched_caps、matched_industries、matched_pb、matched_pe | 按未复权行情做左连接。分别检查市值、行业、市净率和滚动市盈率，不把市值齐全当作所有字段齐全 |
| broad_industry_weight | 可匹配的正市值中有行业分类的比例 |
| index_matched_weight、index_industry_weight、index_cap_weight | 中证 1000 使用当时可见成分权重，最多向后沿用 45 个日历日。缺项不重新归一 |
| covered | 正市值匹配不少于 4,000 只，全市场行业权重、中证 1000 行业权重和市值覆盖权重各不低于 90% |

验收需要 320 个交易日与固定日历一致，末尾连续通过至少 181 天。输出采用不可变路径，写入后下载比对。尾部不足也会留下已算出的缺口证据，任务报失败。验证成功标为 verified_reconstruction_only。模型拟合、风险校准、有效期、日报回读和正式投产各自检查。历史数据验收不会改动最新模型指针。

## 代码与测试

- [数据平台写入与隔离规则](https://github.com/yuping322/quant-data-platform/blob/main/scripts/fulla_history_sources.py) · [风险引擎接入](https://github.com/yuping322/market-risk-engine/commit/2b9c494)
- [双池核对程序](../../tools/revision_check.py) · [故障用例](../../tests/test_revision_check.py) · [接入与替换用例](../../tests/test_data.py)
- 本地执行 `python -m pytest -q tests/test_revision_check.py tests/test_data.py`。用例不读取账户或远程数据。

## 2026 年 12 月 29 日运行记录

- [上游独立重建](https://github.com/yuping322/quant-data-platform/actions/runs/52476251489)覆盖 2025 年 9 月 2 日至 2026 年 12 月 28 日，清单摘要已核对。历史有效日期与本次实际观察日期分列。
- [验收代码及自动化 9553c4b](https://github.com/yuping322/market-risk-engine/commit/9553c4b) · [CI](https://github.com/yuping322/market-risk-engine/actions/runs/52477506344) · [独立对账](https://github.com/yuping322/market-risk-engine/actions/runs/52478404311) · [历史回放](https://github.com/yuping322/market-risk-engine/actions/runs/52478544370)
- 在上述运行的对应 Drive 目录中查具体覆盖、差异和回执。遇到重试时以每次运行的尝试号区分，禁止根据本页的历史日期推断最新数据状态。

## 复核新旧市值差异

[复核笔记本](history-check.ipynb)末尾提供可选逐证券检查。只取同一日、同证券代码且旧表键唯一的正市值。把出现差异的记录按证券分组，并在原库字段齐全时用收盘价乘总股本复算。旧表单位必须确认是元与股。这个乘积检查可以发现内部数值矛盾，不能证明原供应商当时的披露时间。

在保存当次材料的机器上，核验摘要、原库分区清单、日期明细及异常复核结论放在 `local/history-review/`。这些私有文件不会随克隆自动出现。重新下载原始分区前先核对目标版本和许可，保持工作目录不受 Git 跟踪。

### 本次验收结论

2026-12-29 的独立核对和本地复算均通过。原始主快照中存在正市值但发布日期缺失的历史记录。按原始数据优先、整日替换不足日的规则处理后，双池的 320 个交易日均通过独立覆盖检查。覆盖达标仍可能有部分证券缺少行业，缺失保留为空。

2026-12-28 回放清单中两个池均引用了同一份修订，估值不足日和行业权重未达标日均为零。该清单状态为 replay，valid_until 为空。使用 9553c4b 版本进行的本次回放仅能复核历史，不能证明后续版本日更已经发布。个人核对明细留在本机，原始资料及研究产物按交付索引查找。
