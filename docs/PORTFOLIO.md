# 组合与账本研究

仅在本机对授权副本操作。账户、穿透明细和回执均留在私有目录。所有案例用于研究。手工替代费率和历史模拟均不授予交易权限。

## 先对账，再做净损益归因

```sh
mre reconcile --root local/statements --out local/review --fee-bps 4
mre reconcile --root local/statements --out local/net --panel local/panel.parquet --start 2025-12-01 --end 2026-01-30
```

每次使用一个账户、一个新目录。输入沿用 [ETF 模拟账本约定](LOCAL.md)，同名 Parquet 优先于 CSV。金额为人民币元，回报为小数。日期列为 trade_date。要求从纯现金开始，首日已有持仓且缺期初凭证时阻断净归因。日期区间仅裁剪归因，四张表始终完整核对。

| 表 | 必填列 | 可选列 |
|---|---|---|
| cash_ledger | cash, cash_before_execution, fees, dividends, other_cash_flow, nav | cash_interest，financing_cost，缺列按零记 |
| daily_portfolio_pnl | nav_open, nav_close, gross_return, net_return | benchmark_return，缺列对比零收益 |
| holdings | security_code, shares, market_value, close_price | tracking_index_id，share_adjustment 为有凭证的非交易股数变动 |
| trade_ledger | security_code, side, filled_notional, execution_price, filled_shares, commission, exchange_fee, tax, slippage_cost, impact_cost, premium_discount_cost | order_id，同日同证券先按订单合并 |

- 现金先计入申赎、分红、利息，扣除融资费，再计成交和显式费用。卖出为正现金流。净损益为期末净值减期初净值再减外部申赎，以期初净值为分母。
- 估值与交易合计为持仓市值变化加成交净现金流。隐式成本已反映在成交价，归因先加回再逐项扣除一次。bridge.csv 保留所有项和未解释差额，security_bridge.csv 核对逐证券数量和市值变化，包括卖清品种。differences.csv 的 share_gap 为账户各证券股数差绝对值合计，容差 1e-8 股。金额容差默认 0.01 元。
- 任一日失败时保留明细，暂停整段净归因。旧账本的 85 日费用差异和 1 日缺价需原始凭证解决，替代费率只输出诊断。输入与计算方法应按期留存。仅在净值全段通过后生成 net_attribution.json，按实际覆盖日期给出月、季、年和指定区间的 Carino 链接，首尾可能是部分期间。贡献合计等于累计净回报减累计基准回报。
- 可选 panel 使用与 run 一致的历史面板，至少 252 个预热日。逐日重建前一收盘截面，复用 snapshot、fit 和 attribute。证券期初市值除期初净值，保留现金造成的敞口差。net_factor_effects_cny.csv 按元列示风格、行业、市场、特质、模型基准与账本基准差额、成交及估值差额和各费用，net_factors.json 给出多期净超额贡献。成交及估值差额含行情口径、复权与日内交易差异，不能直接解释为交易能力。缺少持仓覆盖、日历不连续或拟合失败时保留纯账本结果，因子部分标记不可用。无 known_at 时仅作历史重建。需独立提供完整交易日历以发现账本和面板同时缺失的日子。

## 多层穿透

```sh
mre expand --positions examples/etf_positions.csv --components examples/etf_components.csv --output local/resolved.csv --audit local/lookthrough
```

组合键 book 可表示账户或策略。持仓字段见示例。成分可增加 kind（stock、fund、cash，默认 stock）、source（disclosure 或 index_proxy）、observed（首次观测日，默认等于披露日）。每个披露版本需提供完整快照。只取生效日不晚于持仓日、披露及观测日均早于持仓日的最近版本，超 120 自然日、未披露、缺口均保留 unknown。拒绝环路、超过 12 层或超重。代理及未知均标记 partial。paths.csv 保留路径、时点与来源，overlaps.csv 列示直接股票重叠和穿透增加的重叠，按各股票两侧权重较小值求和。代理权重可能有误差。现金、未知和未覆盖股票不得归一化后送入全仓风险模型。

## 容量与反向压力

原 run 的私有 portfolio_diagnostics.json 保留连续最近 20 日的毛归因。securities.csv 增加边际风险、方差贡献和变现限制。组合间比较行业重叠、风格余弦、共同证券及主动风险相关性。零向量相关性留空。

- 沿用 quant-core 的 historical_var 和 historical_cvar，在今日敞口下回放共同因子历史。至少 60 个完整观测才展示 95% 尾部损失，收益取负，剔除日数可由 expected 减 sessions 得到。历史最差日为情景，不能视作当时账户损益。
- 反向压力求达到 5% 绝对或相对损失的最小协方差距离。敞口为 v 时冲击为 −0.05 Fv / (vᵀFv)，不含特质冲击。共同方差近零时留空。相关性情景将因子协方差与同波动、全正相关矩阵等权混合。最大单股连续三日各跌 10%、停牌，及最大行业下跳 10% 均是假设。
- 调用 quant-core 的 max_participation_weights，成交额从千元转元。参与率 5%、10%、20%，成交量为历史均值的 100%、50%、25%。列出第 1、3、5、10 日未变现部分。无可用均额、零成交、已标记停牌或收盘跌停按持续冻结估算，存在受阻持仓则最长时间留空。未提供停牌及限价字段时只用可得证据。未估计成交冲击、排队和成本。
