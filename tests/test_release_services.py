"""Integration boundaries between untrusted input, private results and public code."""

from datetime import datetime, timezone, timedelta
import json
from pathlib import Path
import shutil

import pytest
from examples.generate import fixture
from market_risk.release import run, dump, digest
from market_risk.checks import validate_risk
from market_risk.studio import studio
from market_risk_client import open_product, Store
from market_risk_client.consumers import VIEWS
from tools.compatibility import diff
from tools.dependencies import inspect, registry, ROOT
from tools.products import promote
from tools.publish import bundle


@pytest.fixture(scope="module")
def source(tmp_path_factory):
    p = tmp_path_factory.mktemp("sample")
    x = fixture()
    x.to_parquet(p / "panel.parquet")
    run(p / "panel.parquet", p / "result", str(x.date.max().date()), 130, shared=True)
    return p / "result"


def test_studio(source, tmp_path):
    path = tmp_path / "offline.html"
    with pytest.raises(ValueError, match="visible"):
        studio([source], path, "2020-01-01T20:00:00+08:00")
    studio(["</script><img>=%s" % source, "对照=%s" % source], path)
    html = path.read_text()
    assert "</script><img>" not in html and "低 Beta" in html
    payload = json.loads(html.split('id="payload">')[1].split("</script>")[0])
    for row in payload["rows"]:
        assert len(row["history"]) == 130 and set(row["review"]) == set("日周月季")
        assert not row["books"] and row["review"]["季"][-1]["end"] == row["day"]
    assert len(payload["rows"]) == 2
    with pytest.raises(FileExistsError):
        studio([source], path)


def test_matrix_guards_and_drift(source, tmp_path):
    path = tmp_path / "revised"
    shutil.copytree(source, path)
    assert diff(source, path)["status"] == "pass"
    risk = path / "risk_model.json"
    m = path / "manifest.json"
    data = json.loads(risk.read_text())
    assert validate_risk(data)["self_active"]["variance"] == 0
    data["specific_variance"][0] = -1
    with pytest.raises(ValueError):
        validate_risk(data)
    data["specific_variance"][0] = 1
    data["factor_names"].reverse()
    dump(risk, data)
    manifest = json.loads(m.read_text())
    manifest["files"][risk.name] = digest(risk)
    dump(m, manifest)
    result = diff(source, path)
    assert not result["ordered_axes"] and result["status"] == "review"


def test_products_do_not_write_joint_pointer(source, tmp_path):
    store = Store(tmp_path / "mirror")
    now = datetime.now(timezone.utc)
    for kind in ("market", "risk"):
        for i in (1, 2):
            assert (
                promote(
                    store,
                    "broad",
                    kind,
                    source,
                    "snap",
                    now,
                    now + timedelta(hours=3),
                    "attempt-" + str(i),
                    "rev",
                    "same-input",
                )
                == "attempt-1"
            )
        data = open_product(store.root, universe="broad", kind=kind)
        assert data.latest()["known_at"] == now.isoformat()
        with pytest.raises(FileNotFoundError):
            open_product(store.root, universe="csi1000", kind=kind)
    assert not store.path("CURRENT.json").exists()
    with pytest.raises(ValueError):
        open_product(store.root, universe="broad", kind="../market")


def test_pdf_independent_and_private_meta(source, tmp_path, monkeypatch):
    now = datetime.now(timezone.utc)

    def fail(*args, **kwargs):
        raise FileNotFoundError("pdf")

    monkeypatch.setattr("tools.publish.subprocess.run", fail)
    monkeypatch.setenv("GITHUB_EVENT_NAME", "schedule")
    monkeypatch.setenv("GITHUB_RUN_ID", "123")
    stage = tmp_path / "release"
    record, _, data = bundle(
        dict(broad=source, csi1000=source),
        stage,
        "daily",
        "snap",
        now,
        now + timedelta(days=1),
        "daily-1",
        "revision",
        True,
    )
    meta = json.loads((stage / record["path"]).read_text())
    assert meta["event"] == "schedule" and meta["workflow_run"] == "123"
    assert len(data["warnings"]) == 2 and len(list(stage.rglob("studio.html"))) == 1
    assert len(list(stage.rglob("research_diagnostics.json"))) == 2


def test_watch_and_registered_views():
    deps = registry()
    core = deps["quant-core"]
    registered = json.loads((ROOT / "contracts/consumers.json").read_text())
    assert {k: tuple(d["views"]) for k, d in registered.items()} == VIEWS
    assert all(d["research_only"] for d in registered.values())

    def changed(files):
        return inspect(
            "quant-core",
            core,
            lambda u: {"sha": "1" * 40} if "commits" in u else dict(status="ahead", files=files),
        )["impact"]

    assert changed([dict(filename="README.md")]) == "documentation"
    assert (
        changed([dict(filename="README.md", previous_filename="src/quant_core/core.py")]) == "compatibility"
    )
    assert changed([dict(filename="README.md")] * 300) == "review"
    assert all(Path(ROOT / item["evidence"]).exists() for item in deps.values())


def test_single_pool_failure_does_not_block_other_stream(source, tmp_path, monkeypatch):
    from tools import cloud, fulla
    from market_risk import release

    class BrokenLake:
        def confirm(self, day, now):
            assert day == "2024-06-28"

        def __init__(self, root, cache):
            self.store = Store(root, cache)
            self.id = "snapshot"
            self.pool_errors = {"csi1000": "unavailable"}
            self.short_industry = False

        def calendar(self, now):
            return ["2024-06-28"], str(now.date() + timedelta(days=2))

        def panels(self, sessions, folder):
            return {"broad": (source.parent / "panel.parquet", "")}

    monkeypatch.chdir(tmp_path)
    Path("cfg").touch()
    for k, v in dict(
        MODE="daily",
        LAKE="source",
        OUTPUT="drive",
        RCLONE_CONFIG="cfg",
        GITHUB_RUN_ID="9",
        GITHUB_RUN_ATTEMPT="1",
        GITHUB_SHA="test",
        PREVIEW="false",
    ).items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(fulla, "Lake", BrokenLake)
    monkeypatch.setattr(release, "run", lambda panel, out, *args, **kw: shutil.copytree(source, out))
    with pytest.raises(ValueError, match="joint CURRENT"):
        cloud.main()
    assert not Path("drive/CURRENT.json").exists()
    for kind in ("risk", "market"):
        assert open_product("drive", universe="broad", kind=kind).latest()
    evidence = json.loads(next(Path("drive/operations").glob("*.json")).read_text())
    assert evidence["failures"] == {"csi1000": "unavailable"} and len(evidence["products"]) == 2
