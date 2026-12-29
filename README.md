# market-risk-engine

A 股市场风格与组合风险分析 · 0.5.0

**每天先看 [收盘速览](https://github.com/yuping322/market-risk-engine/blob/reports/latest/market.md) · [按日查询](https://github.com/yuping322/market-risk-engine/blob/reports/daily/README.md) · [最近一次运行](https://github.com/yuping322/market-risk-engine/actions/workflows/daily-market.yml)**

私有 Drive 打开 `Shared_Quant_Market_Risk/00-每日看板.pdf`。按交易日查 `01-按日查看/YYYY-MM-DD.pdf`。先看日期和版本标签，再点深度报告或交互研究台。[阅读方法](docs/CLOUD.md#每天从这里开始)

**[0.5 使用说明与验收](docs/V05.md)** · [分项进展和依赖](docs/acceptance/implementation.md)

**[交付索引](docs/DELIVERIES.md)** · [历史行业与估值恢复](docs/acceptance/history.md) · [模拟研究观察与跨项目验收](docs/acceptance/research-90.md)

**[研究台与本版验收](docs/V04.md)** · [数据](docs/DATA.md) · [风格、状态与风险](docs/RESEARCH.md) · [组合与账本](docs/PORTFOLIO.md) · [运行验收](docs/SERVICE.md) · [旧输入逐项处置](docs/factor-disposition.csv)

**[查看最新日报](https://github.com/yuping322/market-risk-engine/blob/reports/latest/market.md)** · [独立交付巡检](https://github.com/yuping322/market-risk-engine/actions/workflows/delivery-health.yml) · [日报归档](https://github.com/yuping322/market-risk-engine/tree/reports/daily) · [周报](https://github.com/yuping322/market-risk-engine/tree/reports/weekly) · [月报](https://github.com/yuping322/market-risk-engine/tree/reports/monthly) · [运行状态](https://github.com/yuping322/market-risk-engine/blob/reports/latest/status.json) · [Actions](https://github.com/yuping322/market-risk-engine/actions)

**[长期路线图](docs/ROADMAP.md)** · [项目依赖、兼容性实测与升级方案](docs/DEPENDENCIES.md)

[云端运行与下游接入手册](docs/CLOUD.md) · [只读客户端](src/market_risk_client) · [验收测试](tests/test_cloud.py)

每日收盘后自动运行，次日早上复查。公开的 reports 分支、运行摘要和附件仅发布公开指数简报。配置 RCLONE_CONF 后，独立任务读取 FullA 固定快照，分别研究全市场与中证 1000，详细报告和模型只写入 Drive。只有 verified 日报可向 Drive 发布最新研究版本。行业历史不足会单独标注，绝不以当前分类倒填历史。

用一组逐日股票暴露解释市场、持仓损益与风险。支持无持仓研究，单独发布市场、风险和组合文件。数字为小数收益，时间为上海时区。历史获取时间使用模拟假设，文件只能用于隔离研究。没有账户连接、订单和调仓权限。

[0.1 开发计划与验收](docs/PLAN.md) · [实际回放](docs/ACCEPTANCE.md) · [模型与接口](docs/METHODS.md) · [完整产品设计](docs/market-risk-engine.md) · [21 维迁移清单](docs/dimension-plan.csv) · [因子对照](docs/factor-inputs.csv)

## 0.2.0 本地交付

从项目目录打开 `runs/v0.2/index.html` 查看统一研究台。四套样本、二十日版本和 ETF 模拟账本核对结果按相对路径组织。运行数据只保存在本机，不随源码提交。

[0.2 运行手册和实测结果](docs/LOCAL.md) · [逐维迁移状态](docs/migration-status.csv) · [25 项验收测试](docs/checks/v2-tests.txt)

本版增加固定快照桥接、双时点修订、六种风险估计对照、分块检验、冲击与变现分析、账本核对、ETF 成分穿透、幂等日更、版本恢复和交互式报告。上版验收与计划保留作历史依据。日更模板未加载，未接入生产账户。

## 快速验证

已安装项目的本机环境使用 .venv/bin/mre。其他环境需要 Python 3.11+ 和读取 quant-core 仓库的权限，安装用 uv venv 后执行 uv pip install -e '.[dev]'。不需要旧 analysis_v2。命令在项目目录下执行。为保护历史结果，准备面板与运行目标需使用新路径。

```sh
.venv/bin/python -m pytest -q
.venv/bin/python examples/generate.py local/fixture
.venv/bin/mre run --panel local/fixture/panel.parquet --asof 2024-06-28 --days 130 \
  --positions local/fixture/positions.csv --theme local/fixture/theme.csv \
  --scenarios examples/shocks.json --out runs/fixture
.venv/bin/mre verify runs/fixture
```

上述生成器用 390 个工作日模拟股票，模拟日期未扣除交易所假期。真实回放使用沪深 300 交易日。以下为本次本机样本的复现方法。

```sh
.venv/bin/mre prepare --root ../qsearch/data --start 2024-06-03 --end 2026-06-10 \
  --universe csi1000 --output local/replay.parquet
.venv/bin/mre run --panel local/replay.parquet --asof 2026-06-10 --days 180 \
  --scenarios examples/shocks.json --out runs/replay
.venv/bin/mre verify runs/replay
.venv/bin/mre compare runs/csi1000 runs/replay
```

最后一行适用于已有本次样本目录的本机。prepare 还支持 --universe all，使用本地可用股票的市值加权基准。输入也可来自任意满足 [数据契约](docs/METHODS.md) 的 Parquet。使用 --market-only 关闭组合与风险文件导出。--capital 指定变现日压力的名义本金，单位元，默认 1000 万元。未上传持仓时给出两套明确标记的示例权重。自定义持仓不会与示例混用。

## 阅读结果

先看运行目录的 report.html，再对照 market_snapshot.json 及 styles.csv 的分组、行业内和回归结果。market.csv、industry.csv、factor_returns.csv、residuals.csv、calibration.csv 提供逐日数据。exposures.csv 是最近一个交易日的暴露。风险文件 risk_model.json 使用 risk_model/2.0。portfolio_diagnostics.json 包含冲击、持仓重合与逐日、多期归因。securities.csv 给出个股风险贡献和变现天数。themes.csv 只在提供历史成分时生成。

manifest.json 记录源码、输入、参数、版本、产物摘要和错误。run 正常退出码为 0，部分产出为 2，输入或关键计算异常为 1。verify 复核文件完整性，不对经济有效性或来源真实性背书。compare 报告摘要变化。历史发布不覆盖，回退时直接读取上次通过验收的目录。

## 开发

```sh
ruff check src tests examples tools
ruff format --check src tests examples tools
.venv/bin/python -m pytest -q
```

FPE 工具只在配备对应 FPE 依赖的独立环境运行，详见验收文档。不要把外部仓库源码放进运行包。local/、runs/、虚拟环境、账户和行情文件均不纳入版本管理。
