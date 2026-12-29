# 交付索引

[每天看指数日报](https://github.com/yuping322/market-risk-engine/blob/reports/latest/market.md) · [查看发布状态](https://github.com/yuping322/market-risk-engine/blob/reports/latest/status.json) · [查看执行记录](https://github.com/yuping322/market-risk-engine/actions/workflows/daily-market.yml)

## 每天看哪份

在 [Daily market](https://github.com/yuping322/market-risk-engine/actions/workflows/daily-market.yml) 点击运行记录，直接看 Summary。查历史可用[公开日期索引](https://github.com/yuping322/market-risk-engine/blob/reports/daily/README.md)。完整研究在 Drive 的 `00-每日看板.pdf`，按交易日找 `01-按日查看/YYYY-MM-DD.pdf`。无需在同名的 market.md 之间挑选。[版本判断和刷新方法](CLOUD.md#每天从这里开始)

## 查找资料

| 要解决的问题 | 入口 | 使用限制 |
|---|---|---|
| 今天有哪些公开信息 | [指数日报归档](https://github.com/yuping322/market-risk-engine/tree/reports/daily) | 先看交易日期。index_only 只含公开指数 |
| 市场风格与风险模型更新了吗 | [云端运行和客户端](CLOUD.md) · [验收标准](SERVICE.md) | Drive 的 reports 是人读报告，operations 留下运行回执。下游调用客户端检查最新版本、有效期和两个股票池 |
| 今天是否按时交付 | [独立巡检](https://github.com/yuping322/market-risk-engine/actions/workflows/delivery-health.yml) · [告警说明](CLOUD.md#每日交付巡检) | 看当次检查时间和状态。公开指数简报、自动联合版本和跨月稳定性分别核对 |
| 能否依赖定时交付 | [2026-12-29 例行复核](acceptance/routine-20261229.md) · [跨月验收](SERVICE.md) | 分开核对任务运行、报告日期和正式版本。历史复核不会自动更新 |
| 历史行业与估值如何恢复 | [数据平台写入说明](https://github.com/yuping322/quant-data-platform/blob/main/docs/fulla-history.md) · [历史重建核对](acceptance/history.md) | 可复现历史修订。历史可见性需另有当时的接收记录 |
| 原 analysis_v2 能力迁到了哪里 | [迁移清单](migration-status.csv) · [逐项处置](factor-disposition.csv) · [因子输入](factor-inputs.csv) | 对照实际口径和限制，保留尚未验证项 |
| 模拟盘和研究试验如何复核 | [90 天观察规则和跨项目验收](acceptance/research-90.md) | 仅模拟，收益复算一致与取得前瞻资格分别统计 |

## 需要 Drive 权限的文件

从配置的 FullA 与市场风险根目录查找。默认分别为 `Shared_Quant_Market_Data_FullA` 和 `Shared_Quant_Market_Risk`。不在公开仓库保存私有链接、密钥、个股明细或持仓。

| 根目录 | 相对路径 | 用途 |
|---|---|---|
| FullA | `snapshots/CURRENT` | 原始主快照 |
| FullA | `history/CURRENT.json`、`history/releases/<id>/manifest.json` | 历史修订和清单摘要 |
| 市场风险 | `history-audit/<id>/<运行号>-<尝试号>/` | 打开 review.md，再按需取 receipt.json 和 sessions.csv |
| 市场风险 | `reports/daily/YYYY/MM/DD/<发布号>/` | 按交易日找日报和 JSON，先看 status |
| 市场风险 | `health/daily/YYYY/MM/DD/<运行号>-<尝试号>/` | 按上海检查日期查 health.md 与 health.json，含应到日和有效期 |
| 市场风险 | `operations/<发布号>.json` | 受限运行的具体缺口。看到 partial 或 observation_only 时不得据此使用风险矩阵 |
| 市场风险 | `CURRENT.json` | 正式联合版本入口。回放不能推进这一指针 |

## 维护约定

源码、测试、数据契约、检查方法、研究规则和不含个人信息的验收记录随 main 管理。公开指数报告随 reports 分支管理。涉及授权数据的重建、校验与回放保留在 Drive，逐次固定版本。个人模拟账、交易明细及输入原件保留在本机。新交付在本页补入口，历史说明保留当时的日期和限制，不用新结果覆盖。
