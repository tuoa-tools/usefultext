"""Suspect words for a document, computed on the text as shown (corrections
applied, headers and footers left out) and cached against the files that
feed it, so polling the document view while it is read stays cheap."""

from __future__ import annotations

import threading
from pathlib import Path

from app.library import DICTIONARY_FILE, Job, Library
from usefultext.corrections import Corrections
from usefultext.spellcheck import Spellchecker, Suspect

_cache: dict[str, tuple[tuple, dict]] = {}
# job id → (ignore-list key, {page id → (its shown text, suspects before the name rule)})
_pages: dict[str, tuple[tuple, dict]] = {}
_checkers: dict[tuple, Spellchecker] = {}
_lock = threading.Lock()


def shown_lines(record, corrections: Corrections) -> list[tuple[int, str]]:
    """(line index, the text the editor shows) for every non-furniture line."""
    live = corrections.live(record)
    out = []
    for i, ln in enumerate(record.lines):
        if ln.get("furniture"):
            continue
        out.append((i, live[i].text if i in live else ln.get("text", "")))
    return out


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return 0.0


def document_suspects(
    lib: Library, job: Job, records: dict, corrections: Corrections
) -> dict[str, dict[int, list[Suspect]]]:
    """page id → {line index → suspects}, for the document's included pages.
    Recomputed only when state.json, corrections.json or the ignore list change."""
    key = (
        _mtime(job.folder / "state.json"),
        _mtime(job.folder / "corrections.json"),
        _mtime(lib.root / DICTIONARY_FILE),
        tuple(e.id for e in job.included()),
    )
    with _lock:
        hit = _cache.get(job.id)
        if hit and hit[0] == key:
            return hit[1]
    # Only pages whose shown text changed are checked again: on a long document a
    # correction used to mean checking every page. The name rule, which looks
    # across pages, is then applied to all of them, which is quick.
    words_key = (key[2],)
    with _lock:
        checker = _checkers.get(words_key)
        kept = _pages.get(job.id)
    if checker is None:
        checker = Spellchecker(ignore=lib.dictionary())
        with _lock:
            _checkers.clear()
            _checkers[words_key] = checker
    previous = kept[1] if kept and kept[0] == words_key else {}
    current: dict[str, tuple] = {}
    ids, raw, indexes = [], [], []
    for e in job.included():
        rec = records.get(e.id)
        if rec is None or rec.status != "done":
            continue
        lines = shown_lines(rec, corrections)
        texts = tuple(t for _, t in lines)
        hit = previous.get(e.id)
        found = hit[1] if hit and hit[0] == texts else checker.check_page(list(texts))
        current[e.id] = (texts, found)
        ids.append(e.id)
        indexes.append([i for i, _ in lines])
        raw.append(found)
    result: dict[str, dict[int, list[Suspect]]] = {}
    for page_id, idx, found in zip(ids, indexes, Spellchecker.drop_names(raw), strict=True):
        result[page_id] = {i: s for i, s in zip(idx, found, strict=True) if s}
    with _lock:
        _pages[job.id] = (words_key, current)
    with _lock:
        _cache[job.id] = (key, result)
    return result
