"""The licences file every package carries (scripts/make_notices.py)."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import make_notices  # noqa: E402

from usefultext import __version__  # noqa: E402


def test_says_what_the_package_is_under_and_where_the_source_is():
    text = make_notices.build(frontend=None)
    start = text[: text.index("WHAT IS INSIDE")]
    assert f"/tree/v{__version__}" in start and "AGPL, version 3" in start
    assert "mupdf.com/downloads" in start
    for wanted in ("GNU AFFERO GENERAL PUBLIC LICENSE", "x265", "MIT License", "Apache License"):
        assert wanted in text


def test_every_direct_dependency_is_listed():
    names = {make_notices._normal(d.metadata["Name"]) for d in make_notices.python_packages()}
    assert {"pymupdf", "pillow-heif", "rapidocr", "onnxruntime", "pywebview", "fastapi"} <= names


def test_a_missing_licence_text_stops_the_build(monkeypatch, tmp_path):
    monkeypatch.setattr(make_notices, "ROOT", tmp_path)
    monkeypatch.setattr(make_notices, "TEXTS", tmp_path)
    with pytest.raises(make_notices.MissingLicence):
        make_notices.build(frontend=None)


@pytest.mark.parametrize(
    "link", ["https://bitbucket.org/x/x265_git/src/4.2", "https://github.com/x/x265/tree/4.3"]
)
def test_x265_source_link_is_found_wherever_it_is(link):
    """Its address changed between pillow-heif 1.7 and 1.9."""
    listed = "Name: libheif\n  Source code: https://h\n\nName: x265\nLicense: GPLv2\n"
    assert make_notices.X265_SOURCE.search(f"{listed}  Source code: {link}\n").group(1) == link
    other = f"{listed}\nName: MinGW\n  Source code: {link}\n"
    assert make_notices.X265_SOURCE.search(other) is None
