"""Build the historical migration register without loading either legacy repository."""

import argparse
import csv
from io import StringIO
from pathlib import Path

DOCS = Path(__file__).resolve().parents[1] / "docs"
# Each legacy input has one disposition. A shared output never implies a second vote.
RULES = [
    (
        "beta",
        "重估",
        "正向沪深300暴露，252日。low_beta 单列低减高",
        "beta beta_raw beta_raw_extra beta_annualized",
    ),
    ("size", "重估", "正向对数总市值，小减大另报", "natural_log_of_market_cap size"),
    ("non_linear_size", "重估", "规模三次项对规模残差", "cube_of_size non_linear_size"),
    ("momentum", "重估", "正向对数收益，252日剔除最近20日", "momentum mom_1y relative_strength"),
    ("reversal", "重估", "负向20日对数收益", "reverse_1m"),
    ("book_to_price", "重估", "正PB取倒数", "book_to_price pb_ratio"),
    ("earnings_yield", "重估", "非零PE_TTM取倒数", "earnings_yield pe_ratio"),
    (
        "residual_volatility",
        "重估",
        "正向252日市场回归残差标准差，日尺度",
        "residual_volatility residual_volatility_annualized",
    ),
    (
        "residual_volatility",
        "代理",
        "总波动与残差波动不同，仅看日残差风险",
        "historical_sigma historical_sigma_annualized volatility_20 volatility_60 vol_10",
    ),
    (
        "liquidity_barra",
        "重估",
        "正向20日平均换手取log1p",
        "liquidity_barra turnover_mean_1m average_share_turnover_quarterly",
    ),
    ("dividend", "重估", "正向股息率，按来源区分除息与dv_ttm", "dividend_yield_ratio"),
    ("profitability", "重估", "正向已披露ROE", "profitability"),
    ("growth", "重估", "正向已披露净利润同比", "growth yoy_np_q"),
    ("leverage", "代理", "正向资产负债率，不继承旧反向符号", "debt_asset_ratio leverage"),
    ("pattern", "重估", "正向日内收盘位置，零振幅缺失", "close_location_value"),
    ("intraday", "重估", "正向收盘除开盘减一", "close_open_ratio"),
    ("shibor_1w", "代理", "滞后利率水平，仅时间序列，无个股方向", "shibor_ts_momentum"),
]
GROUPS = {
    "Sector": ("industry.csv", "合并", "生效行业分组，无统一方向，不合成哑变量均值"),
    "Alpha": ("momentum", "合并", "趋势只计一次，正向中期动量，非超额预测"),
    "CashFlow": ("cashflow", "代理", "正向经营现金流与利润比，不代表余额或收益率"),
    "Growth": ("growth", "代理", "正向净利润同比，不推断其他财务项目增速"),
    "Flow": ("flow", "代理", "正向5日净流入与成交额之比，旧量价信号不计票"),
}
DIRECT = {name: (out, status, reason) for out, status, reason, keys in RULES for name in keys.split()}


def split(value):
    values = value.split("|") if value else []
    if len(values) != len(set(values)):
        raise ValueError("duplicate membership")
    return set(values)


def read(root, name, key, count):
    with (root / name).open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    result = {row[key]: row for row in rows}
    if len(rows) != count or len(result) != count or "" in result:
        raise ValueError(f"invalid name count in {name}")
    return result


def build(root=DOCS):
    inputs = read(root, "factor-inputs.csv", "旧因子名", 133)
    dims = read(root, "dimension-plan.csv", "旧维度", 21)
    statuses = read(root, "migration-status.csv", "原维度", 21)
    if dims.keys() != statuses.keys() or DIRECT.keys() - inputs.keys():
        raise ValueError("unknown dimension or factor")
    for dim, d in dims.items():
        names = split(d["原输入"])
        negative = split(d["原反向项"])
        if (
            len(names) != int(d["旧输入名数"])
            or len(names) != int(statuses[dim]["原名称数"])
            or not negative <= names
            or not names <= inputs.keys()
        ):
            raise ValueError("dimension mismatch " + dim)
    if (
        sum(bool(row["所属市场维度"]) for row in inputs.values()) != 120
        or sum(row["旧barra.py"] == "Y" for row in inputs.values()) != 19
    ):
        raise ValueError("legacy inventory changed")
    result = []
    for name, row in inputs.items():
        groups = split(row["所属市场维度"])
        neg = split(row["其中反向的维度"])
        if (
            groups != {k for k, d in dims.items() if name in split(d["原输入"])}
            or neg != {k for k, d in dims.items() if name in split(d["原反向项"])}
            or (not groups and row["旧barra.py"] != "Y")
        ):
            raise ValueError("membership or direction mismatch " + name)
        default = next(
            (v for k, v in GROUPS.items() if k in groups),
            ("", "停用", "旧单项不计入当前信号，维度替代不能证明单项等效"),
        )
        out, decision, reason = DIRECT.get(name, default)
        result.append(
            {
                "旧因子名": name,
                "当前主名": row["当前主名"],
                "旧维度与方向": "|".join(k + ("反向" if k in neg else "正向") for k in sorted(groups))
                or "仅旧barra，方向未声明",
                "旧回看期": row["声明回看期"],
                "旧所需输入": row["所需输入"],
                "旧源码定位": row["factor-compute源码定位"],
                "处置": decision,
                "新输出去重键": out,
                "新口径与限制": reason,
                "维度级对照": "|".join(k + "=" + statuses[k]["当前输出"] for k in sorted(groups)),
                "等效验证": "未验证",
            }
        )
    return result


def render(root=DOCS):
    rows = build(root)
    f = StringIO()
    writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return f.getvalue().encode("utf-8-sig")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    path = DOCS / "factor-disposition.csv"
    if parser.parse_args().check:
        if render() != path.read_bytes():
            raise SystemExit("stale disposition register")
    else:
        path.write_bytes(render())
