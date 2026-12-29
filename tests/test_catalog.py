from collections import Counter

import pytest

from tools.catalog import DOCS, build, render


def test_legacy_register():
    assert render() == (DOCS / "factor-disposition.csv").read_bytes()
    rows = build()
    assert len(rows) == 133
    assert set(Counter(r["处置"] for r in rows)) == {"重估", "合并", "代理", "停用"}
    assert all(r["等效验证"] == "未验证" for r in rows)
    assert all(bool(r["新输出去重键"]) == (r["处置"] != "停用") for r in rows)
    by_name = {r["旧因子名"]: r for r in rows}
    assert by_name["beta_raw_extra"]["旧维度与方向"] == "BetaRisk反向"
    assert by_name["bbic"]["新输出去重键"] == by_name["momentum"]["新输出去重键"]
    assert by_name["gold_ts_momentum"]["处置"] == "停用"


@pytest.mark.parametrize(
    "file,old,new",
    [
        ("factor-inputs", "BetaRisk,BetaRisk,", "BetaRisk,,"),
        ("dimension-plan", "beta_raw_extra,beta_raw_extra", "beta_raw_extra,beta_raw"),
        ("migration-status", "BetaRisk,1,", "BetaRisk,2,"),
    ],
)
def test_crosswalk_rejects_drift(tmp_path, file, old, new):
    for name in ("factor-inputs", "dimension-plan", "migration-status"):
        path = name + ".csv"
        text = (DOCS / path).read_text()
        (tmp_path / path).write_text(text.replace(old, new) if name == file else text)
    with pytest.raises(ValueError, match="mismatch"):
        build(tmp_path)
