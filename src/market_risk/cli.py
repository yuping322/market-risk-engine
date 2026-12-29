import argparse
import json
import sys
from .release import verify, run, compare
from .source import prepare


def main():
    p = argparse.ArgumentParser(description="A 股市场风格与组合风险 · 离线研究")
    sub = p.add_subparsers(dest="task", required=True)
    a = sub.add_parser("prepare", help="读取 QSearch 历史目录，构造统一面板")
    for arg in ["root", "output", "start", "end"]:
        a.add_argument("--" + arg, required=True)
    a.add_argument("--universe", choices=["csi1000", "all"], default="csi1000")
    r = sub.add_parser("run", help="按指定日期回放并发布本地研究结果")
    for arg in ["panel", "out", "asof", "positions", "theme", "scenarios"]:
        r.add_argument("--" + arg, required=arg in ("panel", "out", "asof"))
    r.add_argument("--days", type=int, default=180)
    r.add_argument("--capital", type=float, default=1e7)
    r.add_argument("--market-only", action="store_true")
    sub.add_parser("verify", help="复核结果目录").add_argument("directory")
    d = sub.add_parser("compare", help="比较两次发布")
    d.add_argument("old")
    d.add_argument("new")
    args = vars(p.parse_args())
    task = args.pop("task")
    try:
        obj = {"prepare": prepare, "run": run, "verify": verify, "compare": compare}[task](**args)
    except (ValueError, KeyError, OSError) as exc:
        print(f"ERROR {type(exc).__name__} {exc}", file=sys.stderr)
        return 1
    print(json.dumps(obj, ensure_ascii=False, indent=2))
    return 2 if obj.get("status") == "partial" and task == "run" else 0
