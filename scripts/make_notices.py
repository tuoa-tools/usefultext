#!/usr/bin/env python3
"""Write the licences of everything inside a packaged UsefulText to one file:
app/static/licences.txt, which every package carries and the app's Help links to.

It is made on the machine that builds the package, from what is installed there,
so the versions are the ones being shipped. prepare_bundle.py calls it; a missing
licence stops the build.

    python scripts/make_notices.py

UsefulText's own code is MIT. The packaged app also contains PyMuPDF (AGPL-3.0)
and x265 (GPL-2.0 or later, inside pillow-heif), so the package as a whole is
offered under the AGPL-3.0.
"""

from __future__ import annotations

import json
import re
import sys
import sysconfig
import tomllib
from importlib.metadata import Distribution, PackageNotFoundError, distribution
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEXTS = ROOT / "packaging" / "licences"
OUT = ROOT / "app" / "static" / "licences.txt"
REPO = "https://github.com/tuoa-tools/usefultext"
COMMON = {
    "AGPL-3.0": "GNU Affero General Public License, version 3",
    "GPL-3.0": "GNU General Public License, version 3",
    "GPL-2.0": "GNU General Public License, version 2",
    "LGPL-3.0": "GNU Lesser General Public License, version 3",
    "Apache-2.0": "Apache License, version 2.0",
}
# Where what a package says about itself isn't what we ship.
STATED = {
    "pymupdf": "AGPL-3.0",  # dual licensed; this is the one we use it under
    "pillow-heif": "BSD-3-Clause; with x265 (GPL-2.0 or later), libheif, libde265 (LGPL-3.0)",
}
# pillow-heif lists what its ready-made build contains, x265 and its source among them.
X265_SOURCE = re.compile(r"Name: x265\n(?:(?!Name: ).*\n)*?\s*Source code: (https://\S+)")
LICENCE_FILE = re.compile(r"(licen[cs]e|copying|notice)", re.IGNORECASE)
RULE = "=" * 78

INTRO = """\
UsefulText {version}: licences

UsefulText's own source code is under the MIT licence.

This packaged app also contains other people's software. Some of it is under the
GNU Affero General Public License (AGPL) and the GNU General Public License
(GPL), so the packaged app as a whole is offered under the AGPL, version 3.

In short: you may use, copy, change and share the app, for any purpose. If you
pass it on, changed or not, you must do so under the same licence and offer its
source code. It comes with no warranty. This is a summary; the licences below
are what counts. They cover the app, not the documents you make with it.

SOURCE CODE

  UsefulText {version}   {repo}/tree/v{version}
  PyMuPDF {pymupdf}   https://github.com/pymupdf/PyMuPDF/tree/{pymupdf}
  MuPDF {mupdf}   https://mupdf.com/downloads/archive/mupdf-{mupdf}-source.tar.gz
  x265, libheif and libde265: the exact versions are linked under "pillow-heif"
  below.

If one of these links stops working, ask at {repo}/issues
and the source will be provided.
"""


class MissingLicence(Exception):
    """Something would be shipped without its licence."""


def _normal(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _entry(title: str, licence: str) -> str:
    return f"  {title:<48} {licence}"


def python_packages() -> list[Distribution]:
    """Every package the app needs on this platform, from pyproject.toml down."""
    from packaging.requirements import Requirement

    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    waiting = [(Requirement(r), "") for r in project["dependencies"]]
    found: dict[str, Distribution] = {}
    while waiting:
        req, extra = waiting.pop()
        if req.marker and not req.marker.evaluate({"extra": extra}):
            continue
        name = _normal(req.name)
        if name in found:
            continue
        try:
            found[name] = distribution(req.name)
        except PackageNotFoundError as exc:
            raise MissingLicence(f"{req.name} is needed but not installed") from exc
        waiting += [(Requirement(r), "") for r in found[name].requires or []]
    return [found[name] for name in sorted(found)]


def _python_notice(dist: Distribution) -> tuple[str, str]:
    """(one line for the list, the full section) for an installed package."""
    meta = dist.metadata
    stated = meta.get("License-Expression") or meta.get("License") or ""
    classes = [
        c.split("::")[-1].strip()
        for c in meta.get_all("Classifier") or []
        if c.startswith("License ::")
    ]
    short = stated.strip().splitlines()[0].strip() if stated.strip() else "; ".join(classes)
    texts = []
    for file in dist.files or []:
        if LICENCE_FILE.search(file.name) and file.suffix.lower() not in (".py", ".pyc", ".h"):
            path = Path(dist.locate_file(file))
            if path.is_file():
                texts.append(f"[{file.name}]\n{path.read_text('utf-8', 'replace').strip()}")
    if len(stated.strip().splitlines()) > 1:  # some put the whole text in the metadata
        texts.append(stated.strip())
    if not short and not texts:
        raise MissingLicence(f"{meta['Name']} {dist.version} states no licence")
    short = STATED.get(_normal(meta["Name"]), short) or "see below"
    home = meta.get("Home-page") or next(
        (u.split(",", 1)[1].strip() for u in meta.get_all("Project-URL") or []), ""
    )
    title = f"{meta['Name']} {dist.version}"
    head = f"{title}\nLicence: {short}" + (f"\n{home}" if home else "")
    return _entry(title, short), "\n\n".join([head, *dict.fromkeys(texts)])


def ui_packages(frontend: Path) -> list[tuple[str, str]]:
    """The same for the JavaScript libraries built into the page."""
    modules = frontend / "node_modules"
    waiting = list(json.loads((frontend / "package.json").read_text("utf-8"))["dependencies"])
    found: dict[str, tuple[str, str]] = {}
    while waiting:
        name = waiting.pop()
        if name in found:
            continue
        folder = modules / name
        if not (folder / "package.json").is_file():
            raise MissingLicence(f"{name} is not in node_modules: run npm ci in frontend/")
        info = json.loads((folder / "package.json").read_text("utf-8"))
        files = [p for p in sorted(folder.iterdir()) if LICENCE_FILE.search(p.name)]
        texts = [p.read_text("utf-8", "replace").strip() for p in files if p.is_file()]
        licence = info.get("license") or ""
        if not licence or not texts:
            raise MissingLicence(f"{name} {info.get('version')} has no licence text")
        title = f"{name} {info['version']}"
        found[name] = (
            _entry(title, licence),
            "\n\n".join([f"{title}\nLicence: {licence}", *texts]),
        )
        waiting += list(info.get("dependencies") or {})
    return [found[name] for name in sorted(found)]


def _python_itself() -> str:
    version = sys.version.split()[0]
    for folder in (Path(sysconfig.get_path("stdlib")), Path(sys.base_prefix)):
        for name in ("LICENSE.txt", "LICENSE"):
            if (folder / name).is_file():
                text = (folder / name).read_text("utf-8", "replace").strip()
                return f"Python {version}\nLicence: PSF-2.0\n\n{text}"
    return f"Python {version}\nLicence: PSF-2.0\nhttps://docs.python.org/3/license.html"


def build(frontend: Path | None = ROOT / "frontend") -> str:
    """The whole file. `frontend` is None where the UI's libraries aren't installed."""
    import pymupdf

    sys.path.insert(0, str(ROOT))
    from usefultext import __version__

    common = {}
    for key, title in COMMON.items():
        path = TEXTS / f"{key}.txt"
        if not path.is_file():
            raise MissingLicence(f"{path.relative_to(ROOT)} is missing")
        common[title] = path.read_text("utf-8").strip("\n")

    python = [_python_notice(d) for d in python_packages()]
    page = ui_packages(frontend) if frontend else []
    models = (
        "OCR models (PP-OCRv6 and PP-OCR mobile v2.0)\nLicence: Apache-2.0\n"
        "From PaddleOCR, converted by RapidOCR\n"
        "https://github.com/PaddlePaddle/PaddleOCR\nhttps://github.com/RapidAI/RapidOCR"
    )
    sections = [
        "UsefulText\nLicence: MIT\n\n" + (ROOT / "LICENSE").read_text("utf-8").strip(),
        *(text for _, text in python),
        *(text for _, text in page),
        models,
        _python_itself(),
    ]
    listing = [
        "WHAT IS INSIDE",
        "",
        *(line for line, _ in python),
        *(line for line, _ in page),
        _entry("OCR models", "Apache-2.0"),
        _entry("Python " + sys.version.split()[0], "PSF-2.0"),
    ]
    if sys.platform != "win32":  # Windows uses Python's own program instead
        listing.append(_entry("PyInstaller bootloader", "GPL-2.0 or later, with an exception"))
    if not any(X265_SOURCE.search(text) for _, text in python):
        raise MissingLicence("pillow-heif no longer says where x265's source is: check it")
    parts = [
        INTRO.format(
            version=__version__,
            repo=REPO,
            pymupdf=pymupdf.VersionBind,
            mupdf=pymupdf.VersionFitz,
        ),
        "\n".join(listing),
        *sections,
        *(f"{title}\n\n{text}" for title, text in common.items()),
    ]
    return f"\n\n{RULE}\n".join(part.strip("\n") for part in parts) + "\n"


def main() -> int:
    try:
        text = build()
    except MissingLicence as exc:
        print(f"licences: {exc}", file=sys.stderr)
        return 1
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(text, encoding="utf-8")
    print(f"licences: {text.count(RULE)} sections, {len(text) / 1e3:.0f} KB -> {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
