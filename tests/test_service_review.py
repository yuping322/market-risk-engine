"""Exercise the offline verifier on a temporary, artificial store."""

from datetime import date, timedelta
import json
import pytest
from market_risk_client import sha
from tools.service_review import review


def make_store(root, count=20, event="schedule", mode="daily", clock="computed_at"):
    def save(key, value):
        target = root / key
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(value))
        return sha(target)

    items = []
    dates = []
    day = date(2024, 3, 18)
    while len(dates) < count:
        if day.weekday() < 5:
            dates.append(day.isoformat())
        day += timedelta(days=1)
    for i, d in enumerate(dates, 1):
        rid = f"daily-{d}-{i}-1"
        base = f"releases/{d.replace('-', '/')}/{rid}/"
        known = d + "T17:00:00+08:00"
        until = d + "T23:59:00+08:00"
        source = "snap_" + d.replace("-", "") + "163000_123456789a"
        ids = {"broad": "b", "csi1000/": "c"}
        meta = dict(
            schema="mre-release/1",
            id=rid,
            revision="test",
            status="verified",
            day=d,
            source=source,
            mode=mode,
            event=event,
            workflow_run=str(i),
            repository="yuping322/market-risk-engine",
            research_only=True,
            known_at=known,
            valid_until=until,
            files={},
            inputs={},
            quality={},
            runs=ids,
            runtime={},
        )
        for pool, prefix in (("broad", ""), ("csi1000", "csi1000/")):
            key = base + prefix
            common = dict(as_of=d + "T15:00:00+08:00", known_at=known, valid_until=until)
            ext = dict(
                run_id=ids[prefix or "broad"], research_only=True, universe=pool, source_snapshot=source
            )
            obs = dict(
                schema_version="market_observation/0.1",
                clock=clock,
                metrics=dict(coverage=1, realized_weight=1, state="S"),
                indicators=list(range(6)),
                **ext,
                **common,
            )
            risk = dict(
                schema_version="risk_model/2.0",
                symbols=["A"],
                covered_symbols=["A"],
                factor_names=["market"],
                factor_categories=["country"],
                exposures=[[1]],
                factor_covariance=[[0.001]],
                specific_variance=[0.001],
                extensions=dict(
                    sample_days=90,
                    return_unit="decimal",
                    covariance_horizon="one_day",
                    benchmark_weights=[1],
                    model="demo",
                    **ext,
                ),
                **common,
            )
            for filename, data in [("market_snapshot.json", obs), ("risk_model.json", risk)]:
                meta["files"][key + filename] = save(key + filename, data)
            meta["inputs"][pool] = ids[prefix or "broad"] * 64
            meta["runtime"][pool] = {"engine_sha256": "123"}
            meta["quality"][pool] = dict(
                pool=pool,
                through=d,
                snapshot=source,
                sha256=meta["inputs"][pool],
                contract=dict(source="fulla"),
                short_industry=False,
                partitions={"A": "a"},
                created=known,
            )
        path = base + "manifest.json"
        items.append(
            dict(
                id=rid,
                path=path,
                day=d,
                revision="test",
                source=source,
                sha256=save(path, meta),
                published_at=known,
            )
        )
    save("CURRENT.json", dict(schema="mre-index/1", current=items[-1]["id"], releases=items))
    calendar = root / "calendar.csv"
    calendar.write_text("date\n" + "\n".join(dates))
    return calendar, dates[-1] + "T18:00:00+08:00"


def test_service_review(tmp_path):
    calendar, cutoff = make_store(tmp_path)
    result = review(tmp_path, calendar, cutoff)
    assert result["consecutive"] == 20 and result["cross_month"] and result["status"] == "ok"
    assert not review(tmp_path, calendar, cutoff.replace("T18", "T16"))["current"]
    next(tmp_path.rglob("csi1000/risk_model.json")).write_text("{}")
    result = review(tmp_path, calendar, cutoff)
    assert result["status"] == "pending" and result["verified"] == 19
    (tmp_path / "CURRENT.json").write_text("{}")
    with pytest.raises(ValueError, match="index"):
        review(tmp_path, calendar, cutoff)


@pytest.mark.parametrize(
    "options", [dict(mode="backfill"), dict(event="workflow_dispatch"), dict(clock="simulated_replay_only")]
)
def test_service_exclusions(tmp_path, options):
    calendar, cutoff = make_store(tmp_path, 1, **options)
    result = review(tmp_path, calendar, cutoff)
    assert result["published"] == 1 and result["verified"] == 0
