"""Decide what the Release workflow builds, and check what it may publish.

GitHub is often short of Apple Silicon Macs: a job can wait 15 minutes, give up and
never start, sometimes for days. So a release need not wait for that download. It is
published with the others, and a run every few hours builds what is missing and
attaches it, for up to three days.

  plan             writes tag, ref, mode and matrix to $GITHUB_OUTPUT
  check DIR        fails unless DIR holds every download a release cannot go without
"""

import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

PLATFORMS = [
    {"name": "windows-x64", "os": "windows-latest"},
    {"name": "linux-x64", "os": "ubuntu-22.04"},  # older glibc = runs on more distros
    {"name": "macos-x64", "os": "macos-15-intel"},  # Intel; GitHub retires these in fall 2027
    {"name": "macos-arm64", "os": "macos-latest"},  # Apple Silicon
]
CAN_FOLLOW = {"macos-arm64"}  # downloads a release may be published without
KEEP_TRYING = timedelta(days=3)
EVERY = timedelta(hours=4)  # must match the schedule in release.yml


class GaveUp(Exception):
    pass


def missing(assets: list[str]) -> list[dict]:
    """The platforms that have no download among a release's assets."""
    return [
        p for p in PLATFORMS if not any(a.startswith(f"UsefulText-{p['name']}") for a in assets)
    ]


def plan(
    event: str, ref_name: str, sha: str, input_tag: str, release: dict | None, now: datetime
) -> dict:
    """What to build: mode 'new' publishes a release, 'fill' adds to one, 'test' only builds.

    release is the release to fill (tagName, publishedAt, assets as names) or None.
    """
    if event == "push":
        return {"mode": "new", "tag": ref_name, "ref": ref_name, "matrix": PLATFORMS}
    if event == "workflow_dispatch" and not input_tag:
        return {"mode": "test", "tag": "", "ref": sha, "matrix": PLATFORMS}
    if release is None:
        if input_tag:
            raise SystemExit(f"There is no release {input_tag}.")
        return {"mode": "fill", "tag": "", "ref": "", "matrix": []}
    tag = release["tagName"]
    todo = missing(release["assets"])
    if todo and event == "schedule":
        age = now - datetime.fromisoformat(release["publishedAt"].replace("Z", "+00:00"))
        if age > KEEP_TRYING:
            if age <= KEEP_TRYING + EVERY:
                names = ", ".join(p["name"] for p in todo)
                raise GaveUp(
                    f"{tag} is still missing {names} after three days. "
                    f"Run Release by hand with tag {tag} to try again."
                )
            todo = []
    return {"mode": "fill", "tag": tag, "ref": tag, "matrix": todo}


def _gh(*args: str) -> str:
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True).stdout


def _release(tag: str) -> dict | None:
    """A release by tag, or the latest published one; None if there is none."""
    try:
        if not tag:  # the latest that is neither a draft nor a pre-release
            tag = _gh("api", "repos/{owner}/{repo}/releases/latest", "--jq", ".tag_name").strip()
        found = json.loads(_gh("release", "view", tag, "--json", "tagName,publishedAt,assets"))
    except subprocess.CalledProcessError:
        return None
    found["assets"] = [a["name"] for a in found["assets"]]
    return found


def main(argv: list[str]) -> int:
    if argv[:1] == ["check"]:
        names = [f.name for f in Path(argv[1]).glob("UsefulText-*")]
        lacking = [p["name"] for p in missing(names) if p["name"] not in CAN_FOLLOW]
        if lacking:
            print(f"::error::Not publishing: no download for {', '.join(lacking)}.")
            return 1
        later = [p["name"] for p in missing(names)]
        if later:
            print(
                f"::warning::Publishing without {', '.join(later)}; "
                "the scheduled run adds it when GitHub has a machine free."
            )
        return 0

    event = os.environ["GITHUB_EVENT_NAME"]
    input_tag = os.environ.get("INPUT_TAG", "").strip()
    release = None
    if event == "schedule" or input_tag:
        release = _release(input_tag)
    try:
        result = plan(
            event,
            os.environ["GITHUB_REF_NAME"],
            os.environ["GITHUB_SHA"],
            input_tag,
            release,
            datetime.now(UTC),
        )
    except GaveUp as e:
        print(f"::error::{e}")
        return 1
    print(json.dumps(result, indent=2))
    with open(os.environ["GITHUB_OUTPUT"], "a") as out:
        for key, value in result.items():
            out.write(f"{key}={json.dumps(value) if key == 'matrix' else value}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
