# 模拟研究观察与跨项目验收

[返回交付索引](../DELIVERIES.md)

观察期为 2027 年 1 月 4 日至 4 月 3 日。2026 年 12 月 29 日及此前检查仅用于演练。只看模拟账，压力情景按百分比计，不合并独立账户的本金，不触发交易、自动减仓或策略升级。

## 固定的观察问题

公开指数日报能否增进对未来五个交易日中证 1000 压力事件的识别？

- 上海时间 08:50 记录最近已收盘交易日 T 的报告版本、获取时刻和实际可见时刻。下一交易日 09:30 前无法证实可见的记录留作缺口。原记录和更正分开，同一天只取最早可验证版本。
- 对照 A 从不预警。规则 B 使用同源未取整指数值，中证 1000 近五个交易日累计收益不高于 −5%，且落后沪深 300 至少 2 个百分点时触发。C 为截止前人工判断，缺失不填。该探索性规则在看过演练样例后登记。
- 目标事件为 T 收盘至 T+5 收盘累计收益不高于 −3%。从首个合格 T 起每五个交易日选一个起点。缺失不顺延，未到期保留，连续预警另报独立段数。
- 在相同日期统计应到、及时、可评、命中、误报、漏报、正确静默、召回率与预警命中率，分母为零时记录无法计算。C 仅在三方都有数据时单列。没有独立可复算交易路径时不报告避损收益。
- 公开指数、双池直接观测和完整模型各自留痕。预览、重建回放、过期、缺失、任务跳过和 verified_observation_only 均不计完整模型有效日。即使 verified_current 或 verified_existing 也须检查交易日、可见时间、有效期与重复版本。

## 复核入口与验收基线

| 项目 | 可重用方法 | 关键检查 |
|---|---|---|
| 市场风险 | [市场方向与压力](../RESEARCH.md) · [校准](../../src/market_risk/validation.py) · [重叠与容量](../../tools/overlap.py) | 分股票池记录应评与实评、漏失极端日和权重。按交易日、标的和方向合并容量需求，不把成交缺口等同于损失 |
| ETF | [冻结与原件绑定](https://github.com/yuping322/etf-strategy-admission/blob/main/docs/decisions/ADR-025-baseline-binding.md) · [只读检查](https://github.com/yuping322/etf-strategy-admission/blob/main/tools/forward/readiness.py) | 使用同一到期窗口分别统计原账、技术通过与资格认可。旧冻结不补认证，独立研究原件不齐全时只作工程演练 |
| 股票 | [发布包与时点复核](https://github.com/yuping322/short-alpha-admission/blob/main/docs/operations/PAPER_REVIEW.md) | 对照计划可见、开盘、成交与拒绝，复算原记录、最多延迟一次和跳过迟到。净额摘要与完整回执分别登记 |
| 因子研究 | [试验计数与隔离窗口](https://github.com/yuping322/qsearch/blob/main/qsearch/routine/README.md) | 保留全部尝试与淘汰项，区分同窗与隔离评估。分窗本身不能证明从未查看过留出数据 |

原始修复记录见 [市场风险](https://github.com/yuping322/market-risk-engine/commit/e302df1)、[观察版](https://github.com/yuping322/market-risk-engine/commit/cbf9aa4)、[ETF](https://github.com/yuping322/etf-strategy-admission/commit/8a7e192)、[股票](https://github.com/yuping322/short-alpha-admission/commit/26c99ab)、[回执写入](https://github.com/yuping322/short-alpha-admission/commit/179f9c6) 和 [因子研究](https://github.com/yuping322/qsearch/commit/3b12f30)。

## 复盘节奏

每周检查标的重叠、低估值与低波动共同暴露、未知分位与共享容量。记录特征和持仓各自的日期，过期快照不得替代新样本。每月复核校准、极端日缺失和研究试验分母。2 月 2 日、3 月 4 日、4 月 3 日按已到期样本总结。样本不足时列出待评窗口，不自动授予资格。

## 本机材料

在保管原件的电脑上，从仓库目录打开 `local/acceptance/2026-12-29/` 的模拟研究修复验收压缩包。先读其中的 `research-90/修复验收/复核说明.md`，再查差异明细与输入校验表。压缩包不含原始发布附件和复算输入。该目录由 Git 忽略，换机克隆不会复制个人材料。
