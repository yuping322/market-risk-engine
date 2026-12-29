"""Exercise the public-only publication, observer and monitor together."""

from datetime import date, datetime, timedelta
from http.client import IncompleteRead
from io import BytesIO
import json

import pytest

from market_risk.context import fingerprint
from tools import brief, delivery
from tools.capture import capture

DAY = "2025-01-06"
CLOSE = date.fromisoformat(DAY)
PRICES = {CLOSE - timedelta(days=i): 100 + i for i in range(85)}


@pytest.mark.parametrize("fault", ["stale", "empty", "short", "gap", "truncated", "duplicate"])
def test_secondary_endpoint(monkeypatch, fault):
    calls = []
    rows = [[d.isoformat(), "unused", p] for d, p in PRICES.items()]

    def quote(url, timeout):
        calls.append(url)
        if len(calls) == 1 and fault == "truncated":
            raise IncompleteRead(b"{")
        first = dict(
            stale=rows[1:], empty=[], short=rows[:60], gap=rows[:5] + rows[6:], duplicate=rows + rows[:1]
        )
        selected = first[fault] if len(calls) == 1 else rows
        return BytesIO(json.dumps({"data": {"sh000852": {"day": selected}}}).encode())

    monkeypatch.setattr(brief, "urlopen", quote)
    assert brief.fetch("sh000852", window=(CLOSE, DAY), required=set(sorted(PRICES)[-61:])) == PRICES
    assert len(set(calls)) == 2
    assert not brief.fetch("sh000852", window=(CLOSE, "2025-01-07"))
    assert len(calls) == 4
    assert brief.fetch("sh000852") == PRICES


def test_monthly_noop_skips_quotes(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_EVENT_NAME", "schedule")
    monkeypatch.setattr(brief, "fetch", lambda *a, **kw: pytest.fail("unnecessary quote request"))
    month = datetime.now(brief.TZ).strftime("%Y-%m")
    monkeypatch.setenv("EXPECTED_DAY", month + "-01")
    brief.save(tmp_path / "monthly" / (month + ".md"), "published")
    brief.brief(tmp_path, "monthly")
    monkeypatch.setenv("EXPECTED_DAY", "2020-12-31")
    brief.brief(tmp_path, "monthly")


@pytest.fixture
def bulletin(tmp_path, monkeypatch):
    monkeypatch.setenv("EXPECTED_DAY", DAY)
    monkeypatch.setattr(brief, "fetch", lambda *a, **kw: PRICES)
    brief.brief(tmp_path)
    return tmp_path


@pytest.mark.parametrize(
    "file",
    ["latest/market.md", "README.md", "daily/README.md", "daily/2025/01/06.md", "latest/status.json"],
)
def test_damaged_copy_rejected_then_repaired(bulletin, file):
    path = bulletin / file
    path.write_text("# " + DAY)
    with pytest.raises(ValueError):
        delivery.public_check(bulletin, DAY, datetime.now(brief.TZ))
    with pytest.raises(ValueError):
        capture(bulletin, bulletin / "out", "schedule")
    assert not (bulletin / "out").exists()
    brief.brief(bulletin)
    stamp = delivery.public_check(bulletin, DAY, datetime.now(brief.TZ))
    receipt = capture(bulletin, bulletin / "out", "workflow_dispatch")
    assert receipt["digest"] == fingerprint(receipt["report"])
    brief.brief(bulletin)
    assert delivery.public_check(bulletin, DAY, datetime.now(brief.TZ)) == stamp


@pytest.mark.parametrize(
    "field,value",
    [("5", None), ("20", True), ("60", float("nan")), ("vol20", -0.1), ("from_high", 0.1), ("1", -1)],
)
def test_invalid_metric(bulletin, field, value):
    path = bulletin / "latest/market.json"
    data = json.loads(path.read_text())
    data["indices"]["sh000852"][field] = value
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="invalid index"):
        capture(bulletin, bulletin / "out", "schedule")
    with pytest.raises(ValueError, match="invalid index"):
        delivery.public_check(bulletin, DAY, datetime.now(brief.TZ))


def test_impossible_time_and_no_roll_back(bulletin):
    path = bulletin / "latest/market.json"
    data = json.loads(path.read_text())
    data["checked_at"] = "2099-01-01T00:00:00+08:00"
    brief.post(bulletin, "# " + DAY, data)
    with pytest.raises(ValueError):
        capture(bulletin, bulletin / "out", "schedule")
    data["day"] = "2025-01-07"
    brief.save(path, data)
    with pytest.raises(ValueError, match="newer"):
        brief.brief(bulletin)
    assert json.loads(path.read_text()) == data
