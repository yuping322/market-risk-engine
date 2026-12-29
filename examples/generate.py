"""Make a fully synthetic fixture with changing exposures and dated holdings."""

import argparse
from pathlib import Path
import numpy as np
import pandas as pd


def fixture(n=80, days=390):
    rng = np.random.default_rng(29)
    dates = pd.bdate_range("2023-01-02", periods=days)
    m = rng.normal(0, 0.008, days)
    rows = []
    for j in range(n):
        r = m * (0.6 + rng.random()) + rng.normal(0, 0.013, days)
        p = 20 * np.cumprod(1 + r)
        rows.append(
            pd.DataFrame(
                dict(
                    date=dates,
                    symbol=f"TEST{j:03}",
                    r=r,
                    market=m,
                    industry="ABCD"[j % 4],
                    weight=1 / n,
                    cap=p * rng.uniform(10000, 200000),
                    amount=rng.uniform(5000, 150000, days),
                    turnover=rng.uniform(0.1, 10, days),
                    close=p,
                    high=p * 1.01,
                    low=p * 0.98,
                    open=p * (1 - r / 2),
                    pb=rng.uniform(0.5, 6),
                    pe_ttm=rng.uniform(5, 70),
                    roe=rng.uniform(-5, 18),
                    netprofit_yoy=rng.uniform(-50, 50),
                )
            )
        )
    return pd.concat(rows, ignore_index=True)


def generate(folder):
    folder = Path(folder)
    folder.mkdir(exist_ok=False, parents=True)
    x = fixture()
    x.to_parquet(folder / "panel.parquet", index=False)
    short = x[x.date.isin(x.date.unique()[-21:])]
    short[short.symbol.isin(["TEST001", "TEST002"])][["date", "symbol"]].assign(
        book="example", weight=0.5
    ).to_csv(folder / "positions.csv", index=False)
    short[short.symbol.isin(["TEST001", "TEST002", "TEST003"])][["date", "symbol"]].assign(
        theme="sample"
    ).to_csv(folder / "theme.csv", index=False)
    print(x.date.max().date())


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder")
    generate(parser.parse_args().folder)
