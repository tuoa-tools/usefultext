"""What the Release workflow builds and publishes (scripts/release_plan.py)."""

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import release_plan  # noqa: E402
from release_plan import GaveUp, plan  # noqa: E402

NOW = datetime(2027, 1, 10, 12, 0, tzinfo=UTC)
ALL = [
    "UsefulText-windows-x64-setup.exe",
    "UsefulText-linux-x64.tar.gz",
    "UsefulText-macos-x64.zip",
    "UsefulText-macos-arm64.zip",
]


def release(assets, hours_old=5):
    published = (NOW - timedelta(hours=hours_old)).isoformat().replace("+00:00", "Z")
    return {"tagName": "v9.9.9", "publishedAt": published, "assets": assets}


def names(result):
    return [p["name"] for p in result["matrix"]]


def test_a_tag_builds_every_download_and_publishes():
    result = plan("push", "v9.9.9", "abc", "", None, NOW)
    assert result["mode"] == "new" and result["tag"] == result["ref"] == "v9.9.9"
    assert names(result) == ["windows-x64", "linux-x64", "macos-x64", "macos-arm64"]


def test_a_run_by_hand_without_a_tag_is_a_test_build_of_the_branch():
    result = plan("workflow_dispatch", "main", "abc", "", None, NOW)
    assert result["mode"] == "test" and result["ref"] == "abc" and len(result["matrix"]) == 4


def test_the_scheduled_run_builds_only_what_the_release_is_missing():
    result = plan("schedule", "main", "abc", "", release(ALL[:3]), NOW)
    assert result["mode"] == "fill" and result["ref"] == "v9.9.9"
    assert names(result) == ["macos-arm64"]
    assert result["matrix"][0]["os"] == "macos-latest"


def test_the_scheduled_run_does_nothing_when_the_release_is_complete():
    assert plan("schedule", "main", "abc", "", release(ALL), NOW)["matrix"] == []
    assert plan("schedule", "main", "abc", "", None, NOW)["matrix"] == []


def test_after_three_days_it_gives_up_once_and_then_stays_quiet():
    plan("schedule", "main", "abc", "", release(ALL[:3], hours_old=71), NOW)
    with pytest.raises(GaveUp, match="macos-arm64 after three days"):
        plan("schedule", "main", "abc", "", release(ALL[:3], hours_old=73), NOW)
    later = plan("schedule", "main", "abc", "", release(ALL[:3], hours_old=80), NOW)
    assert later["matrix"] == []


def test_a_run_by_hand_with_a_tag_fills_in_however_old_the_release_is():
    result = plan("workflow_dispatch", "main", "abc", "v9.9.9", release(ALL[1:], 500), NOW)
    assert names(result) == ["windows-x64"]
    with pytest.raises(SystemExit, match="no release v1.0"):
        plan("workflow_dispatch", "main", "abc", "v1.0", None, NOW)


@pytest.mark.parametrize(
    ("present", "ok"),
    [(ALL, True), (ALL[:3], True), (ALL[1:], False), ([ALL[0], ALL[2], ALL[3]], False)],
)
def test_a_release_may_go_out_without_apple_silicon_but_nothing_else(tmp_path, present, ok):
    for name in present:
        (tmp_path / name).write_bytes(b"")
    assert (release_plan.main(["check", str(tmp_path)]) == 0) is ok
