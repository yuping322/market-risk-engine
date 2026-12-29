import argparse
import json
import sys
from .release import verify, run, compare
from .source import prepare
from .ledger import reconcile, expand
from .ops import status, daily, recover, backfill, assemble, ingest_ready


def main():
    p = argparse.ArgumentParser(description="A 股市场风格与组合风险 · 离线研究")
    sub = p.add_subparsers(dest="task", required=True)
    a = sub.add_parser("prepare", help="读取 QSearch 历史目录，构造统一面板")
    for arg in ["root", "output", "start", "end"]:
        a.add_argument("--" + arg, required=True)
    a.add_argument("--universe", choices=["csi1000", "all"], default="csi1000")
    a.add_argument("--isolate-dividend-conflicts", action="store_true")
    r = sub.add_parser("run", help="按指定日期回放并发布本地研究结果")
    for arg in ["panel", "out", "asof", "positions", "theme", "scenarios"]:
        r.add_argument("--" + arg, required=arg in ("panel", "out", "asof"))
    r.add_argument("--days", type=int, default=180)
    r.add_argument("--capital", type=float, default=1e7)
    r.add_argument("--market-only", action="store_true")
    r.add_argument("--legacy", action="store_true")
    sub.add_parser("verify", help="复核结果目录").add_argument("directory")
    d = sub.add_parser("compare", help="比较两次发布")
    d.add_argument("old")
    d.add_argument("new")
    commands = {"prepare": prepare, "run": run, "verify": verify, "compare": compare}

    def command(name, func, helptext, fields):
        commands[name] = func
        parser = sub.add_parser(name, help=helptext)
        for key in fields.split():
            parser.add_argument("--" + key, required=True, type=int if key == "count" else str)
        return parser

    a = command("assemble", assemble, "按公布与到达双时点合并修订记录", "panel output")
    a.add_argument("--append")
    a.add_argument("--latest", action="store_true")
    a.add_argument("--verify-full", action="store_true")
    a.add_argument("--horizon", type=int, default=509)
    from .universes import build_universe

    command(
        "universe", build_universe, "构建可见的历史成分与跟踪对照", "panel weights benchmark output index"
    )
    a = command("reconcile", reconcile, "现金、成交、持仓与净值独立对账", "root out")
    a.add_argument("--tolerance", type=float, default=0.01)
    a.add_argument("--fee-bps", type=float)
    a.add_argument("--panel")
    a.add_argument("--start")
    a.add_argument("--end")
    a = command("expand", expand, "按披露时点穿透 ETF 并保留未知权重", "positions components output")
    a.add_argument("--audit")
    from .studio import studio

    a = command("studio", studio, "生成可离线查询的研究台", "out")
    a.add_argument("--runs", nargs="+", required=True)
    a.add_argument("--cutoff")
    a.add_argument("--allow-export", action="store_true")
    a = command("daily", daily, "本地幂等日更", "panel store asof")
    for name in ["positions", "theme", "scenarios"]:
        a.add_argument("--" + name)
    a.add_argument("--days", type=int, default=120)
    a.add_argument("--min-coverage", type=float, default=0.95)
    a = command("backfill", backfill, "逐交易日回补与重放", "panel store end count")
    a.add_argument("--days", type=int, default=120)
    a = command("status", status, "检查当前版本、时效与完整性", "store")
    a.add_argument("--expected")
    command("recover", recover, "切换至已验证的历史版本", "store key")
    a = command("ready", ingest_ready, "按封存回执运行本地日更", "inbox store expected")
    a.add_argument("--days", type=int, default=120)
    from .context import archive, context
    from .forward import forward, register

    command("register", register, "冻结候选试验定义和登记时间", "source store")
    from .strategy import matrix, joint
    from .watch import watch
    from .overlay import overlay

    a = command("overlay", overlay, "配对跨市场截面与收盘研究", "run context output")
    a.add_argument("--proposal")

    command("archive", archive, "追加外部观测并保存本机接收时间", "source store")
    a = command("context", context, "按时点复原跨市场观测与事件修订", "plan output")
    inputs = a.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--source")
    inputs.add_argument("--store")
    a = command("forward", forward, "按固定网格复核 90 天指数观察", "receipts calendar asof output")
    a.add_argument("--decisions")
    a.add_argument("--registration")
    a = command("matrix", matrix, "策略版本与环境配对", "run source output")
    a.add_argument("--ledger")
    command("joint", joint, "联合冲击、汇率与共享容量", "source output")
    a = command("watch", watch, "只读双池时效检查和本地告警日志", "root expected store")
    a.add_argument("--brief")
    a.add_argument("--simulate-failure", action="store_true")
    args = vars(p.parse_args())
    task = args.pop("task")
    try:
        obj = commands[task](**args)
    except (ValueError, KeyError, OSError, TypeError) as exc:
        print(f"ERROR {type(exc).__name__} {exc}", file=sys.stderr)
        return 1
    print(json.dumps(obj, ensure_ascii=False, indent=2))
    return 2 if obj.get("status") in {"partial", "fail", "stale"} else 0
