# 数据契约与旧输入对照

## 固定快照和单位

云端读取一次 CURRENT 后固定 COMMITTED 快照，核对分区路径、提交标记、版本号和 Parquet 全量摘要。非日历分区要求来源为 `fulla.parquet` 且协议主版本为 1。每池的 `.source.json` 记录快照、实际读取的分区、日历摘要、单位、覆盖和面板摘要。FullA 上游可能仍标为 UNKNOWN_LEGACY。读取器保留这个标记，来源名不能证明逐行历史语义或真实接收时刻。

| 项 | 来源和单位 | 面板 |
|---|---|---|
| 换手 | 行情 turnover_rate 为比例。估值 turnover_ratio 从 [FullA 写入器](https://github.com/yuping322/quant-data-platform/blob/6796db5548708d3ba62dc0a24d78b2a8dae7c029/scripts/fulla_sessions.py#L226-L242) 取百分点，从 [QData Tushare 适配器](https://github.com/yuping322/quant-data-platform/blob/6796db5548708d3ba62dc0a24d78b2a8dae7c029/src/qdata/providers/tushare.py#L319-L320) 取比例 | 5% 统一为 5。行情零值保留，空值才回退，两者缺失保留空值。turnover_source 记录路径。本地 QSearch 取自由流通换手，分母可能不同 |
| 成交额、净流入、市值 | FullA 三者均为元。QSearch total_mv 为万元 | amount 千元、net_mf_amount 万元、cap 元。历史模型的 flow 比值保留源量级，不可直接读作资金占比 |
| 收益、股息率 | 行情 change_pct 和估值 dv_ttm 为百分点。现金分红按除息日严格滞后滚动 365 天，除以当日价格 | r 和 dividend 为比例。除息历史与供应商股息率分开溯源 |
| 价格和代码 | 仅取未复权报价，缺 change_pct 时用当日 close 和当日 ex-date 参考价 pre_close | 收益不跨日裸价相除。QData 两种交易所代码格式归一到大写后缀 |
| 权重 | FullA 百分点，本地 QData 导出按 --weight-divisor 1 或 100 | 权重为比例，从快照当日向后最多 45 个自然日。缺成分不重归一，不模拟价格漂移或提前使用未来调样 |

本地调用 `python tools/qdata_panel.py` 时，如需估值换手回退，按真实写入路径传 `--source fulla` 或 `--source qdata_tushare`。明确的字段单位列使用字段名加 `_unit`，取值见 [contract](../tools/qdata_panel.py)。声明未知、混用或冲突时拒绝。原始数据没有单位标签时只按所声明的来源解释，无法从数值分布可靠识别上游错标。

## 历史、修订和增量

- [Lake.panels](../tools/fulla.py) 默认请求首日基准、252 日预热和 256 日研究，共 509 个原始交易日。可用 days 参数延长研究窗口。行情和基准中间断日拒绝。每池按行业已知权重至少 90% 的连续尾段扣除前一日暴露，独立计算 analysis_days_by_pool。少于 180 日限制发布，180 至 255 日可继续研究，最长分位不足单列。日历长度充足也可能因因子缺值而无法计算分位。
- coverage_by_session 逐日列出行业、估值、财务、基准、换手的有效权重。industry_gap_sessions 覆盖候选研究期及前一日，不一定影响最终保留尾段。行业按抓取日向后匹配，财务只用更早公告且不超过 190 天的最新可见报告期。仅有日期的历史计算按重建处理。
- 本地 `market_risk.ops.assemble(base, out, append=patch, verify_full=True, horizon=509)` 以源发布时间和首次观测时间较晚者作为可见时点，按上海时间每日 20 时截断。补丁按受影响日期重选，精确对照全量，并记录实际变化日、受影响窗口、输入摘要和迟到量。horizon 按实际依赖窗口设置。此优化用于面板修订选择，模型仍完整重算。输入和补丁需保留原始回执。使用 `latest=True` 从原始回执生成单独的最新修订回放，无法恢复先前面板已剔除的迟到行。
- 可选 security_id 由上游提供永久证券标识，原交易代码保存在 listing_symbol。更名沿用同一标识，退市后重发代码需新标识。无标识时不能识别证券历史沿革。[corporate_returns](../src/market_risk/receipts.py) 可单独核对现金分红和送转合并除权的总收益，不自动替换供应商收益，不处理配股。缺交易原因时不推断停牌或退市。

## 旧项目处置

[逐项处置表](factor-disposition.csv) 交叉核对 [133 个输入](factor-inputs.csv)、[21 维配置](dimension-plan.csv) 和 [当前输出](migration-status.csv)。旧市场维度使用 120 个名称，旧 Barra 使用 19 个，交集 6 个。方向按旧维度分别记录，同名和共享信号按新输出去重。空映射的 Macro 和 Analyst 保留在维度表。当前记录 27 项重估、35 项合并、33 项代理、38 项停用。处置说明研究用途，同名项也没有逐值等效结论。

执行 `python -m tools.catalog` 重新生成。执行 `python -m tools.catalog --check` 核对产物。回归测试见 [清单错配](../tests/test_catalog.py) 和 [数据边界](../tests/test_data.py)。清单只依赖本仓 CSV，不导入旧项目。

### 旧版 FullA 分区

[旧写入器](https://github.com/yuping322/quant-data-platform/blob/ca6b179/scripts/fulla_snapshot.py) 在 provenance 中只声明来源和历史状态，逐列来源保留在 field_state.parquet。只在汇总字段 source_ids 完全不存在时启用这个适配。要求快照来源 FullA、分区来源 fulla.parquet、版本相符、状态 UNKNOWN_LEGACY，逐字段与实际列一一对应且全部同源。将字段表摘要记录到分区回执。显式空来源、混合来源、缺列、重复列和缺失证据仍拒绝。此校验不能证明历史数据的首次获取时间。

### 主库行业的有效日期

FullA 批量修订的历史成员可能使用纳入日作为 fetch_date。标为 `is_new=N` 的行只中止上一条观测，不当作当日收到的行业归属。其他观测有明确生效或退出日期时也不能越界。缺口仅允许通过[独立历史快照](CLOUD.md#历史缺口的修复与复核)在有效区间内补充。缺少新字段的旧库继续按抓取日匹配。
