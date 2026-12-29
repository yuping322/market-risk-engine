# 0.5 分项验收

[运行说明](../V05.md) · [服务验收](../SERVICE.md) · [观察规则](research-90.md)

共 86 项。验证 40 项，受限 38 项，待观察 8 项。验证指对应软件行为通过本地样例或回放，范围含复用既有能力。受限指已有部分实现，仍缺功能或所需数据。待观察需要未来到期的真实样本。三者均不代表策略有效性、生产发布或实盘准入。

|编号|顺序|工作|结论|核验入口和限制|
|---|---|---|---|---|
|A01|P0|建立版本基线|验证|release.verify、重复运行逐文件对比|
|A02|P0|锁定模拟观察规则|待观察|forward.score 固定规则和首个合格日，完整实收样本尚未到期|
|A03|P0|复核 320 日历史覆盖|受限|revision_check、历史 320 日覆盖表，原始旧表本机仅 239 日|
|A04|P0|解释校准损失|受限|missing_returns.csv、sensitivity.csv。QSearch 双池核对，FullA 缺原日面板|
|A05|P0|拆开五种覆盖率|验证|daily_quality.csv 分列当日行情、行业、建模、昨日样本兑现与校准|
|A06|P0|统一计量单位与方向|验证|qdata_panel.contract、source.prepare、pulse.flow_windows，保留旧 flow|
|A07|P0|核对旧因子与观察项|验证|model.STYLES、EXTRAS、factor-disposition.csv|
|A08|P0|区分五种发布路径|验证|test_cloud、test_release_services、test_service_review|
|A09|P0|拆开三套时间口径|验证|context.snapshot、overlay、forward.score 各有截止时间|
|A10|P0|建立故障样本库|验证|tests/test_context.py、test_pulse.py 及原有故障测试|
|B01|P0|登记数据源能力|受限|tools.domain_audit 已支持核对固定 FullA 分区，未取生产快照|
|B02|P0|归档原始版本与接收时间|验证|archive、context，本地追加和接收时间隔离|
|B03|P0|建立证券与交易状态表|受限|tools.attach_observations 检查状态、复用和时钟，缺完整历史证券主表|
|B04|P0|校对双池与指数成分|验证|universe、model.snapshot、pulse.measure|
|B05|P0|建立每日质量清单|受限|profile 和 context 可辨缺报、部分、过期及真实零，未跑生产全表|
|B06|P0|留存涨停与炸板名单|受限|board_audit.csv 可接独立名单，历史名单覆盖有限|
|B07|P0|留存题材与分类变化|受限|themes 逐日成员、接收时间检查，缺历史成员变动原件|
|B08|P0|核实个股资金口径|受限|tools.flow_review 可对账，待两个供应商原件|
|B09|P1|留存杠杆与 ETF 数据|受限|context.series_change 校验场所和份额调整，缺日更原件|
|B10|P1|留存跨市场数据|受限|global_close 已收港美指数，原发布时间缺失时使用收到时间|
|B11|P1|留存事件与修订|受限|event_review 保留首次实际值及修订，缺正式事件源|
|B12|P0|独立核对增量更新|受限|assemble --verify-full 及 archive 去重测试，待全源跨月验收|
|C01|P0|区分市场宽度样本|验证|market.csv 当日池、昨日池、昨日模型样本三套分母|
|C02|P0|识别加权与广度背离|验证|divergence 与 pressure 并存，历史双池计数复核|
|C03|P0|拆解权重拉动|验证|positive_contribution、negative_contribution、ex10_up/down 和分母|
|C04|P0|展开收益分布|验证|distribution 七个互斥区间与分位数|
|C05|P0|增加趋势宽度|验证|model.features 用完整收益窗口构造可比净值|
|C06|P0|评价行业上涨质量|验证|industry.csv 的 ex_leader 和 fragile，历史反转样例复算|
|C07|P0|测量行业轮动速度|受限|top5_retention、phase 识别缺组，分类同名重定义仍需版本证据|
|C08|P0|解释风格切换|验证|diagnostics.style_case、styles、研究台方向和冲突|
|C09|P0|识别拥挤与脆弱性|验证|crowding_pct、down_tail 和既有压力分解|
|C10|P0|分开风险与质量预警|受限|risk_alert 和 quality_alert 独立，面板缺整日须由上游日历阻断|
|C11|P0|交付私有收盘首页|验证|report.html、bulletin、studio 私有摘要|
|C12|P0|验证首版回放与兼容|验证|run --legacy 同输入对账，客户端兼容测试|
|D01|P1|核对封板与炸板集合|受限|price_limits 同域与 board_status 差异，缺连续独立名单|
|D02|P1|计算封板和炸板率|验证|touched_n、sealed_n、broken_n、seal_rate、break_rate 和分位|
|D03|P1|跟踪连板梯队与晋级|验证|Ladder 在连续日线内记录 1、2、3、4 板以上及左端未知|
|D04|P1|复盘前日强势股|验证|board_next_return、board_next_missing、board_next_exit|
|D05|P1|建立情绪阶段候选|待观察|sentiment 六类及未知，阈值为探索性|
|D06|P1|计算行业与题材生命周期|受限|phases 支持成员日断点，真实题材历史待补|
|D07|P1|处理主题重叠和集中|受限|unique_day_members、gross_day_members 和 ex_leader，缺持仓穿透后的主题金额|
|D08|P1|计算资金强度和广度|验证|1、5、10、20 日同样本先合计金额再计算强度|
|D09|P1|识别价格与资金背离|验证|price_flow 对缺失、中性及背离分开处理|
|D10|P1|研究融资与 ETF 申赎|受限|ETF 拆合、分红输入及场所缺报测试，未接入真实申赎流水|
|D11|P1|联读短线情绪和中期风格|待观察|research_diagnostics.sentiment_style 事件、区间和反例|
|E01|P1|对齐各地交易日与时钟|验证|分市场日历、显式时区、夏令时和截止前可见性测试|
|E02|P1|接入港股环境|验证|global_close 的 HSI、HSCEI 和 HSTECH 实收|
|E03|P1|接入美股与波动率|受限|美股权益实收，VIX 存在过期样本|
|E04|P1|核对利率与离岸汇率|受限|context 支持汇率方向、收益率基点、信用期限和评级，未接常态供应商|
|E05|P1|补齐国内衍生品环境|受限|原衍生品列和合约换月防护，需逐合约历史|
|E06|P1|研究跨资产风险偏好|受限|overlay 同一收盘截面的相对强弱和相关性，商品债券实证待补|
|E07|P1|建立事件观察表|受限|event_review 支持预告、取消、首发及修订，未接一致预期历史|
|E08|P1|关联市场异动和资讯|受限|事件标识去重、当天关联和事后标签，跨源实体映射待补|
|E09|P1|检验外部变量的增量|待观察|overlay 配对外部变量，真实 15 时观测需累积|
|E10|P2|有条件扩展亚太市场|受限|亚太指数适配器和日历已接，东方财富未通过在线取数|
|F01|P0|复核风险矩阵接口|验证|checks.validate_risk 和 verify_fpe 复核轴、方差、时钟|
|F02|P0|比较六类风险估计|验证|validation 六类同日比较与滞后波动基线|
|F03|P1|补做极端日敏感性|验证|sensitivity.csv 与严格校准独立|
|F04|P1|核对持仓与净损益|验证|ledger.reconcile 现金、持仓、数量、费用检查|
|F05|P1|验证多期归因|验证|net_pnl.linked_periods，缺基准仅给绝对净损益|
|F06|P1|核实 ETF 穿透及代理|验证|ledger.expand、test_portfolio 嵌套与代理|
|F07|P1|对比多策略共同风险|受限|overlap、pair_metrics 和穿透工具，需真实母子账户映射|
|F08|P1|模拟共享流动性|验证|joint 按比例分配共享容量，停牌和跌停阻断|
|F09|P1|补齐联合压力情景|受限|joint 与原 reverse_stress 可分项运行，未联动多日价格重估|
|F10|P1|锁定策略与信号时钟|受限|matrix 约束版本、信号及执行窗口，需完整原始信号|
|F11|P1|生成环境与策略对照矩阵|受限|matrix 同版本同日比较，净额限已核对且现金开盘的匹配账户|
|F12|P1|解释策略表现变差|受限|残差、反例和原归因可核对，尚缺独立策略历史|
|F13|P1|复核股票和 ETF 模拟路径|受限|path_review 已复算股票导出路径与 ETF 账面回报，不能替代独立成交凭证|
|G01|P0|预登记研究问题|验证|register 唯一试验编号、冻结字段和摘要|
|G02|P0|启动双池服务观察|待观察|service_review 需连续 20 个真实交易日且跨月|
|G03|P0|保留原 90 天前瞻观察|待观察|observe.yml 采集、forward 固定网格，待完整观察期|
|G04|P0|修正多期限验证设计|验证|trials.compare_signals 多期限无重叠验证与严格标签隔离|
|G05|P1|比较新增预警候选|待观察|AB、ABC、ABD 配对，未补写人工或候选判断|
|G06|P1|控制多重比较与退出|受限|q_bh 包含当批失败项，跨批统一试验分母待建立|
|G07|P0|演练发布与恢复|验证|发布失败与并发保护、过期拒读、恢复测试|
|G08|P0|验证只读下游|受限|最新 FPE 读取双池本地包，联合正式版本仍需两端回执|
|G09|P1|完善日报与告警记录|验证|watch 本地告警去重、重试和恢复|
|G10|P1|形成周报月报和季度复评|待观察|studio 日周月季复盘，需两个季度决策记录|
|G11|P0|验收首版研究交付|受限|本清单与本地验收，未授予服务资格|
|H01|P2|扩展 A 股指数池|受限|universe 支持指定指数，逐池历史数据需另行验真|
|H02|P2|研究特殊交易信息|受限|domain_audit 可盘点特殊交易表，未做跨口径序列拼接|
|H03|P2|研究跨币种组合|受限|joint 显示汇率及交叉项，缺真实外币组合和汇率时序|
|H04|P2|生成受约束的文字解释|验证|overlay.narrative 仅接受可核对的事实及顺序，失败回退模板|
|H05|P2|按需增加通知通道|验证|tools.local_channel 本地角色白名单、静默、超时和重试，外发关闭|
|H06|P2|拓展研究消费端|受限|FPE 已本地验证，其他消费端未部署|
|H07|P2|扩展研究台查询|验证|studio 历史日隔离末日持仓，导出按钮默认关闭|
