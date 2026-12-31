"""Reader navigation must never promote a partial, unindexed or replay report."""

import json

import pytest

from market_risk_client import Store
from tools import brief, reader, reading


DAY = "2026-12-28"


def test_public_overview_and_archive(tmp_path):
    rows = {
        code: dict(name=label, vol20=0.02, from_high=-0.03, **{"1": 0.01, "5": -0.03, "20": 0.03, "60": 0})
        for code, label in brief.CODES.items()
    }
    rows["sh000852"]["5"] = -0.05
    report = "\n".join(brief.overview(DAY, rows, "daily"))
    assert "6 涨、0 跌" in report and "五日压力观察 · 触发" in report
    assert "drive.google.com" not in report and "01-按日查看/2026-12-28.pdf" in report
    rows["sh000852"]["5"] = -0.04999
    assert "五日压力观察 · 未触发" in "\n".join(brief.overview(DAY, rows, "daily"))
    for day in (DAY, "2027-01-04"):
        brief.save(tmp_path / ("daily/" + day.replace("-", "/") + ".md"), "test")
    brief.date_index(tmp_path)
    archive = (tmp_path / "daily/README.md").read_text()
    assert archive.index("2027/01/04.md") < archive.index("2026/12/28.md")


def test_selection_and_replay_label(tmp_path):
    store = Store(tmp_path)

    def operation(mode, n, status):
        ident = f"{mode}-{DAY}-{n}-1"
        path = store.path("operations/" + ident + ".json")
        brief.save(
            path,
            dict(
                id=ident,
                day=DAY,
                mode=mode,
                status=status,
                observation_only=status == "partial",
                research_only=True,
                source="fixture",
            ),
        )
        return path.name

    files = [
        operation("daily", 11, "verified"),
        operation("backfill", 9, "replay"),
        operation("daily", 5, "partial"),
        operation("backfill", 10, "replay"),
    ]
    group = reader.sources(store, files)[DAY]
    choices = reader.choose(store, DAY, group)
    assert [k for k, v in choices] == ["replay", "partial"]
    assert choices[0][1]["id"].endswith("-10-1")
    group["verified"] = {"id": "indexed"}
    assert reader.choose(store, DAY, group)[0] == ("verified", {"id": "indexed"})


def test_partial_html_has_no_fake_model(tmp_path, monkeypatch):
    store = Store(tmp_path)
    item = dict(id=f"daily-{DAY}-5-1", source="fixture")
    values = dict(
        benchmark=-0.01,
        breadth=0.42,
        vol20=0.014,
        benchmark_basis="有报价股票等权",
        pressure="<bad>",
        spreads={"beta": {"1": 0.01, "5": 0, "20": None}},
    )
    data = dict(
        status="partial",
        day=DAY,
        research_only=True,
        source="fixture",
        checked_at=DAY + "T19:00:00+08:00",
        universes={"broad": values, "csi1000": values},
    )
    brief.save(store.path(reader.directory(DAY, item) + "/market.json"), data)
    monkeypatch.setattr(reader, "entries", lambda p: {"market.json": "j", "market.md": "m"})
    actual, links, extra = reader.load_page(store, DAY, [("partial", item)])
    html = reading.render(
        actual, links, expected="2026-12-29", archive_id="archive", dates={DAY: "dec28"}, **extra
    )
    assert "有限观察" in html and "应到 2026-12-29" in html and "有报价股票等权" in html
    assert "file/d/dec28/view" in html and "全市场深度报告" not in html
    assert "<bad>" not in html and "&lt;bad&gt;" in html and "+0.00%" in html
    with pytest.raises(ValueError):
        reading.link("bad", 'a" onclick="xxx')


def test_backfill_does_not_replace_latest(monkeypatch):
    store = Store("gdrive:private")
    dates = [DAY, "2026-12-25"]
    monkeypatch.setattr(
        reader,
        "entries",
        lambda p: {
            reading.ARCHIVE: "days",
            "operations": "ops",
            reading.HOME: "home",
            "2026-12-25.pdf": "old",
        },
    )
    monkeypatch.setattr(reader, "sources", lambda *args: {day: {} for day in dates})
    monkeypatch.setattr(reader, "choose", lambda *args: True)
    monkeypatch.setattr(reader, "load_page", lambda store, day, choices: ({"day": day}, {}, {}))
    monkeypatch.setattr(reader, "render", lambda data, links, **extra: data["day"])
    writes = []

    def write(html, dest, previous):
        writes.append((html, dest, previous))
        return previous or "new"

    monkeypatch.setattr(reader, "write_pdf", write)
    assert reader.refresh(store, DAY, dates[1], dates[1]) == "ready"
    assert writes[-1] == (DAY, store.root + "/" + reading.HOME, "home")
    assert writes[-2][2] == "old" and len(writes) == 3
    with pytest.raises(ValueError):
        reader.refresh(store, dates[1])


def test_duplicate_drive_objects(monkeypatch):
    monkeypatch.setattr(reader, "command", lambda *args: json.dumps([dict(Name="m", ID="x")] * 2))
    with pytest.raises(ValueError, match="ambiguous"):
        reader.entries("folder")


def test_index_bridge_is_dated_and_replaced_in_place(tmp_path, monkeypatch):
    day = "2026-12-29"
    values = dict(vol20=0.02, from_high=-0.03, **{"1": 0.01, "5": -0.03, "20": 0.03, "60": 0})
    data = dict(
        day=day,
        source="Tencent",
        checked_at=day + "T18:02:00+08:00",
        schema="index-brief/1",
        status="index_only",
        research_only=True,
        format_version=3,
        indices={k: dict(values, name=v) for k, v in brief.CODES.items()},
    )
    from tools import delivery
    from datetime import datetime

    clock = datetime.fromisoformat(day + "T19:00:00+08:00")
    report = brief.render(day, data["indices"], datetime.fromisoformat(data["checked_at"]), "daily")
    brief.post(tmp_path / "full", report, data)
    (tmp_path / "full/latest").rename(tmp_path / "latest")
    assert not (tmp_path / "daily").exists()
    monkeypatch.setattr(reader, "datetime", type("Clock", (), dict(now=lambda tz: clock)))
    with pytest.raises(ValueError):
        delivery.public_check(tmp_path, DAY, clock)
    store = Store("gdrive:private")
    monkeypatch.setattr(
        reader,
        "entries",
        lambda p: {
            reading.ARCHIVE: "days",
            "operations": "ops",
            reading.HOME: "home",
            DAY + ".pdf": "old",
            day + ".pdf": "pinned",
        },
    )
    monkeypatch.setattr(reader, "sources", lambda *args: {DAY: {}})
    monkeypatch.setattr(reader, "choose", lambda *args: True)
    monkeypatch.setattr(reader, "load_page", lambda store, d, c: ({"day": d, "status": "replay"}, {}, {}))
    monkeypatch.setattr(reader, "render", lambda data, links, **extra: data["day"])
    writes = []

    def write(html, dest, previous):
        writes.append((html, dest, previous))
        return previous or "new"

    monkeypatch.setattr(reader, "write_pdf", write)
    assert reader.refresh(store, day, public=tmp_path) == "ready"
    assert "仅公开指数" in writes[-1][0] and "上一份研究 · 2026-12-28 · 历史回放" in writes[-1][0]
    assert "file/d/pinned/view" in writes[-1][0] and writes[-2][-1] == "pinned"
    monkeypatch.setattr(reader, "sources", lambda *args: {day: {}})
    monkeypatch.setattr(reader, "public_copy", lambda *args: pytest.fail("must prefer the research copy"))
    reader.refresh(store, day, public=tmp_path)
    assert writes[-2] == (day, store.root + "/" + reading.ARCHIVE + "/" + day + ".pdf", "pinned")


@pytest.mark.parametrize("changed", [False, True])
def test_reader_marks_superseded_home_and_preserves_dated_copy(tmp_path, monkeypatch, changed):
    from market_risk_client import sha

    store = Store(tmp_path / "drive")
    upstream = Store(tmp_path / "lake")
    brief.save(upstream.path("snapshots/CURRENT"), "v2" if changed else "v1")
    ident = f"daily-{DAY}-123-1"
    item = dict(
        id=ident,
        source="v1",
        published_at="2026-12-28T20:28:57Z",
        path=f"releases/2026/12/28/{ident}/manifest.json",
    )
    folder = reader.directory(DAY, item)
    values = dict(benchmark=-0.01, breadth=0.42, vol20=0.014)
    meta = dict(id=ident, day=DAY, source="v1", status="verified", mode="daily")
    brief.save(
        store.path(folder + "/market.json"),
        dict(
            meta,
            research_only=True,
            checked_at=DAY + "T23:00:00+08:00",
            universes={"broad": values, "csi1000": values},
        ),
    )
    brief.save(store.path(folder + "/market.md"), "report")
    files = {
        folder + "/" + name: sha(store.path(folder + "/" + name)) for name in ("market.md", "market.json")
    }
    brief.save(store.path(item["path"]), dict(meta, files=files, valid_until="2026-12-29T15:00:00+08:00"))
    item["sha256"] = sha(store.path(item["path"]))
    monkeypatch.setattr(reader, "sources", lambda *_: {DAY: {"verified": item}})
    monkeypatch.setattr(
        reader, "entries", lambda *_: {reading.ARCHIVE: "archive", "market.md": "md", "market.json": "js"}
    )
    pages = []
    monkeypatch.setattr(reader, "write_pdf", lambda html, *args: pages.append(html) or "id")

    class Remote:
        root = "remote:drive"
        remote = True
        read = store.read
        path = store.path

    result = reader.refresh(Remote(), DAY, upstream=upstream)
    assert result == ("awaiting_revision" if changed else "ready")
    assert "2026-12-29 04:28 发布" in pages[0] and "2026-12-29 15:00 到期" in pages[0]
    assert "等待重算" not in pages[0] and ("等待重算" in pages[1]) == changed
