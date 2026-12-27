"""The per-page processing pipeline and the resumable job runner.

process_page()  image/PDF page → PageRecord (regions, lines, flags)
run_job()       ordered pages → output folder, writing results per page and
                skipping pages already completed in that folder on re-run.

Nothing here is tied to the CLI: the Milestone 2 web layer calls run_job()
from a worker thread with its own on_page / should_stop callbacks.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from PIL import Image

from . import ocr
from .checks import job_warnings
from .corrections import Corrections, overlay
from .furniture import detect_furniture, order_by_printed_page
from .inputs import PageSource
from .layout import (
    Line,
    clipped_at_edge,
    column_count,
    layout_page,
    render_markdown,
    render_text,
    tall_area_fraction,
)
from .ocr import OcrPageResult, OcrRegion
from .preprocess import (
    downscale,
    load_image,
    rotate,
    rotated_size,
    sharpness_score,
    write_preview,
)
from .settings import Settings


# --------------------------------------------------------------------------- #
# Records
# --------------------------------------------------------------------------- #
@dataclass
class PageRecord:
    key: str
    source: str  # file path
    label: str  # file name (+ #pN for PDFs)
    page_index: int = 0
    id: str = ""  # the app's page id (previews, corrections); a label slug for the CLI
    page: int = 0  # 1-based position in the job; reassigned on resume
    status: str = "done"  # done | error
    error: str | None = None
    fingerprint: str = ""
    processed_at: str = ""
    elapsed: float = 0.0

    width: int = 0  # oriented page size at full resolution
    height: int = 0
    rotation: int = 0  # degrees CCW applied on top of EXIF orientation
    columns: int = 1  # text columns found on the page (see layout.find_gutters)
    scale: float = 1.0  # inference size / full size
    trials: dict = field(default_factory=dict)  # rotation → score, when tried
    weak_reason: str = ""

    sharpness: float = 0.0
    blurry: bool = False
    n_regions: int = 0
    dropped_regions: int = 0  # below the region confidence filter
    clipped_regions: int = 0  # cut off at the photo edge (kept in JSONL, out of the text)
    mean_conf: float = 0.0
    low_conf: bool = True

    printed_page: int | None = None  # from a running header/footer, if any
    furniture: list = field(default_factory=list)  # [{"line", "text", "position"}]

    text: str = ""  # everything read, in reading order
    lines: list = field(
        default_factory=list
    )  # [{"text", "heading", "para_break_before", "column", "furniture", "regions": [idx...]}]
    regions: list = field(default_factory=list)  # [OcrRegion.to_dict() + "clipped"] full-res coords

    method: str = ""  # PDF pages: "pdf" = its own text, "scan" = OCR; "" = read as a photo
    check: list = field(default_factory=list)  # why a person should look at the page

    preview: str = ""  # upright JPEG, relative to the output folder ("previews/<id>.jpg")
    preview_width: int = 0
    preview_height: int = 0

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> PageRecord:
        known = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        return cls(**known)

    def region_objects(self) -> list[OcrRegion]:
        return [OcrRegion.from_dict(r) for r in self.regions]

    def line_objects(self, skip_furniture: bool = False) -> list[Line]:
        regs = self.region_objects()
        out = []
        for ln in self.lines:
            if skip_furniture and ln.get("furniture"):
                continue
            line = Line(
                [regs[i] for i in ln["regions"]],
                heading=ln.get("heading", False),
                para_break_before=ln.get("para_break_before", False),
                column=ln.get("column", 0),
            )
            out.append(line)
        return out

    def text_lines(self, skip_furniture: bool = True, corrections: Corrections | None = None):
        """The page's lines as they should be shown: the OCR text with any
        human corrections overlaid (see corrections.py)."""
        return overlay(self, skip_furniture=skip_furniture, corrections=corrections)

    def body_text(self, skip_furniture: bool = True, corrections: Corrections | None = None) -> str:
        return render_text(self.text_lines(skip_furniture, corrections))

    def markdown_body(
        self,
        heading_level: int = 2,
        skip_furniture: bool = True,
        corrections: Corrections | None = None,
    ) -> str:
        return render_markdown(self.text_lines(skip_furniture, corrections), heading_level)


def fingerprint(path: Path) -> str:
    st = path.stat()
    return f"{st.st_size}:{st.st_mtime_ns}"


# --------------------------------------------------------------------------- #
# Loading
# --------------------------------------------------------------------------- #
def render_pdf_page(path: Path, index: int, dpi: int, max_pixels: int) -> Image.Image:
    """Render one PDF page at `dpi`, lowering it if the page would exceed
    max_pixels (oversized media boxes exist in the wild)."""
    import pymupdf

    with pymupdf.open(path) as doc:
        page = doc[index]
        w_in, h_in = page.rect.width / 72.0, page.rect.height / 72.0
        pixels = (w_in * dpi) * (h_in * dpi)
        if pixels > max_pixels:
            dpi = max(36, int(dpi * math.sqrt(max_pixels / pixels)))
        pix = page.get_pixmap(dpi=dpi, alpha=False)
        return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)


def load_source(source: PageSource, settings: Settings) -> Image.Image:
    if source.is_pdf:
        return render_pdf_page(
            source.path, source.page_index, settings.pdf_dpi, settings.pdf_max_pixels
        )
    return load_image(source.path)


# --------------------------------------------------------------------------- #
# Pre-check (cheap, before OCR starts)
# --------------------------------------------------------------------------- #
def sharpness_precheck(sources: list[PageSource], settings: Settings) -> dict[str, float]:
    """Sharpness per image page (PDF pages are checked during processing, since
    rendering them just for this would cost as much as the read itself)."""
    scores: dict[str, float] = {}
    for src in sources:
        if src.is_pdf:
            continue
        try:
            img = load_image(src.path)
            img, _ = downscale(img, settings.max_long_edge)
            scores[src.key] = sharpness_score(img)
        except Exception:
            continue
    return scores


# --------------------------------------------------------------------------- #
# Orientation
# --------------------------------------------------------------------------- #
def looks_weak(result: OcrPageResult, settings: Settings) -> str:
    """Why the first read looks weak ('' if it doesn't)."""
    if result.n_regions == 0:
        return "no regions"
    if result.n_regions < settings.weak_min_regions:
        return f"only {result.n_regions} regions"
    if result.mean_conf < settings.min_page_conf:
        return f"read quality {result.mean_conf:.2f}"
    tall = tall_area_fraction(result.regions)
    if tall >= settings.tall_region_fraction:
        return f"{tall:.0%} of text area in tall boxes (sideways?)"
    return ""


def choose_orientation(
    img: Image.Image, first: OcrPageResult, settings: Settings
) -> tuple[int, dict[str, float]]:
    """Trial 90° (then 270° if needed) on a reduced copy with the line
    classifier OFF, so an upside-down candidate scores honestly low. With it
    on, the classifier silently fixes flipped lines and both directions look
    equally good — only the reading order would come out reversed.
    Returns (rotation to apply, trial scores)."""
    trials = {"0": round(first.score, 2)}
    trial_img, _ = downscale(img, settings.trial_long_edge)
    sideways = (
        first.n_regions > 0 and tall_area_fraction(first.regions) >= settings.tall_region_fraction
    )
    results: dict[int, OcrPageResult] = {}
    for rot in (90, 270):
        r = ocr.ocr_image(
            rotate(trial_img, rot),
            use_cls=False,
            min_region_conf=settings.min_region_conf,
            box_thresh=settings.det_box_thresh,
        )
        results[rot] = r
        trials[str(rot)] = round(r.score, 2)
        if (
            sideways
            and r.mean_conf >= settings.trial_accept_conf
            and r.n_regions >= settings.weak_min_regions
        ):
            break  # clear winner; skip the other direction
    best_rot = max(results, key=lambda k: results[k].score)
    best_score = results[best_rot].score
    if best_score <= 0:
        return 0, trials
    if sideways or best_score >= settings.rotate_margin * first.score:
        return best_rot, trials
    return 0, trials


def read_upright(
    img: Image.Image, settings: Settings
) -> tuple[OcrPageResult, int, str, dict[str, float]]:
    """OCR a page the right way up: (the read, the degrees counter-clockwise it
    was turned, why the first read looked wrong, the trial scores)."""

    def read(im):
        return ocr.ocr_image(
            im,
            use_cls=True,
            min_region_conf=settings.min_region_conf,
            box_thresh=settings.det_box_thresh,
        )

    result = read(img)
    if not settings.auto_rotate:
        return result, 0, "", {}
    reason = looks_weak(result, settings)
    if reason:
        rotation, trials = choose_orientation(img, result, settings)
        if rotation:
            result = read(rotate(img, rotation))
        return result, rotation, reason, trials
    if result.flipped_fraction >= settings.flip_fraction:
        # The read looks strong only because the classifier turned each line
        # the right way up; the page itself is upside down and its reading
        # order would come out reversed. Re-read it rotated.
        reason = f"classifier flipped {result.flipped_fraction:.0%} of lines (upside down?)"
        trials = {"0": round(result.score, 2)}
        flipped = read(rotate(img, 180))
        trials["180"] = round(flipped.score, 2)
        if flipped.n_regions > 0 and flipped.flipped_fraction < settings.flip_fraction:
            return flipped, 180, reason, trials
        return result, 0, reason, trials
    return result, 0, "", {}


# --------------------------------------------------------------------------- #
# One page
# --------------------------------------------------------------------------- #
PREVIEW_DIR = "previews"


def process_page(
    source: PageSource,
    settings: Settings,
    *,
    sharpness: float | None = None,
    preview_dir: Path | None = None,
) -> PageRecord:
    """Read one page. With `preview_dir`, also write an upright JPEG of it
    there as `<page id>.jpg` (rec.preview holds the absolute path)."""
    t0 = time.perf_counter()
    rec = PageRecord(
        key=source.key,
        source=str(source.path),
        label=source.label,
        page_index=source.page_index,
        id=source.page_id,
        fingerprint=fingerprint(source.path),
        processed_at=datetime.now(UTC).isoformat(timespec="seconds"),
    )
    if source.is_pdf and settings.pdf_reader == "auto":
        _process_pdf_page(rec, source, settings, preview_dir)
        rec.elapsed = round(time.perf_counter() - t0, 2)
        return rec

    img = load_source(source, settings)
    full_w, full_h = img.size
    img_d, scale = downscale(img, settings.max_long_edge)
    rec.scale = scale

    rec.sharpness = sharpness if sharpness is not None else sharpness_score(img_d)
    rec.blurry = rec.sharpness < settings.blur_threshold

    result, rotation, rec.weak_reason, rec.trials = read_upright(img_d, settings)
    rec.rotation = rotation
    rec.width, rec.height = rotated_size((full_w, full_h), rotation)
    if preview_dir is not None and settings.previews:
        preview_path = Path(preview_dir) / f"{rec.id}.jpg"
        rec.preview_width, rec.preview_height = write_preview(
            img_d, preview_path, rotation, settings.preview_long_edge, settings.preview_quality
        )
        rec.preview = str(preview_path)

    # Regions back to full-resolution coordinates of the upright page.
    regions = [r.scaled(1.0 / scale) for r in result.regions]
    clipped: set[int] = set()
    if settings.drop_clipped:
        clipped = clipped_at_edge(
            regions,
            rec.width,
            edge_margin_frac=settings.edge_margin_frac,
            max_width_frac=settings.clipped_max_width_frac,
        )
    kept = [r for i, r in enumerate(regions) if i not in clipped]
    lines = layout_page(
        kept,
        columns=settings.columns,
        band_factor=settings.line_band_factor,
        heading_height_ratio=settings.heading_height_ratio,
        heading_max_chars=settings.heading_max_chars,
        heading_max_width_ratio=settings.heading_max_width_ratio,
        paragraph_gap_factor=settings.paragraph_gap_factor,
        column_min_gap=settings.column_min_gap,
        column_min_lines=settings.column_min_lines,
        column_max_cross=settings.column_max_cross,
    )
    rec.columns = column_count(lines)

    index_of = {id(r): i for i, r in enumerate(regions)}
    rec.regions = [dict(r.to_dict(), clipped=(i in clipped)) for i, r in enumerate(regions)]
    rec.lines = [
        {
            "text": ln.text,
            "heading": ln.heading,
            "para_break_before": ln.para_break_before,
            "column": ln.column,
            "regions": [index_of[id(r)] for r in ln.regions],
        }
        for ln in lines
    ]
    rec.text = render_text(lines)
    rec.clipped_regions = len(clipped)
    rec.n_regions = len(kept)
    rec.dropped_regions = result.dropped_regions
    rec.mean_conf = round(sum(r.conf for r in kept) / len(kept), 4) if kept else 0.0
    # Brief: mean confidence < gate, or zero regions, → low read quality.
    rec.low_conf = not kept or rec.mean_conf < settings.min_page_conf
    rec.elapsed = round(time.perf_counter() - t0, 2)
    return rec


def _process_pdf_page(
    rec: PageRecord, source: PageSource, settings: Settings, preview_dir: Path | None
) -> None:
    """Fill the record from pdf_pages.py: one region per line, so the editor,
    the corrections and every export treat the page like any other."""
    from .pdf_pages import read_pdf_page

    page = read_pdf_page(source.path, source.page_index, settings, image=True)
    img, k = page.image, page.scale
    img_d, rec.scale = downscale(img, settings.max_long_edge)
    rec.width, rec.height = img.size
    rec.method, rec.check = page.method, page.check
    rec.sharpness = sharpness_score(img_d)
    rec.blurry = page.method == "scan" and rec.sharpness < settings.blur_threshold
    if preview_dir is not None and settings.previews:
        preview_path = Path(preview_dir) / f"{rec.id}.jpg"
        rec.preview_width, rec.preview_height = write_preview(
            img_d, preview_path, 0, settings.preview_long_edge, settings.preview_quality
        )
        rec.preview = str(preview_path)
    for i, ln in enumerate(page.lines):
        x0, y0, x1, y1 = (v * k for v in ln.bbox)
        region = OcrRegion(ln.text, page.quality, [[x0, y0], [x1, y0], [x1, y1], [x0, y1]])
        rec.regions.append(dict(region.to_dict(), clipped=False))
        rec.lines.append(
            {
                "text": ln.text,
                "heading": ln.heading,
                "para_break_before": ln.para_break_before,
                "column": ln.column,
                "row": ln.row,
                "regions": [i],
            }
        )
    rec.columns = max((ln.column for ln in page.lines), default=0) or 1
    rec.text = render_text(rec.text_lines(skip_furniture=False))
    rec.n_regions = len(page.lines)
    rec.dropped_regions = page.dropped
    rec.mean_conf = round(page.quality, 4) if page.lines else 0.0
    rec.low_conf = not page.lines or rec.mean_conf < settings.min_page_conf


# --------------------------------------------------------------------------- #
# The job
# --------------------------------------------------------------------------- #
OUTPUTS_EVERY = 15.0  # seconds between rewrites of the combined files while reading


# --------------------------------------------------------------------------- #
# --------------------------------------------------------------------------- #
@dataclass
class JobSummary:
    out_dir: str
    total: int = 0
    processed: int = 0
    resumed: int = 0
    failed: int = 0
    stopped_early: bool = False
    elapsed: float = 0.0
    records: list = field(default_factory=list)  # PageRecord, in page order
    order_notes: list = field(default_factory=list)  # from sort=printed
    warnings: list = field(default_factory=list)  # JobWarning, see checks.py

    @property
    def low_conf_pages(self) -> list[PageRecord]:
        return [r for r in self.records if r.status == "done" and r.low_conf]

    @property
    def blurry_pages(self) -> list[PageRecord]:
        return [r for r in self.records if r.status == "done" and r.blurry]

    @property
    def error_pages(self) -> list[PageRecord]:
        return [r for r in self.records if r.status == "error"]


OnPage = Callable[[PageRecord, int, int, bool], None]


def refresh_outputs(
    out_dir: str | Path, sources: list[PageSource], settings: Settings, *, state=None, lock=None
):
    """Bring the output folder in line with `sources` without reading any
    page: renumber the records by their position, re-detect running
    headers/footers over the pages now included, save state.json and
    rewrite every output file (with the person's corrections applied).

    run_job calls this every few seconds while reading and at the end; the app
    calls it after a reorder or an exclusion, and a few seconds after a
    correction (app/worker.py). Records for pages no longer in `sources`
    stay in state.json, so a page excluded and included again is not read
    twice. `lock` serialises this with any other writer of the folder.
    """
    from .outputs import JobState, write_outputs

    out = Path(out_dir)
    with lock if lock is not None else nullcontext():
        state = state or JobState.load(out)
        records = []
        for i, s in enumerate(sources, start=1):
            rec = state.pages.get(s.key)
            if rec is not None:
                rec.page = i
                records.append(rec)
        detect_furniture(
            records, band=settings.furniture_band, min_pages=settings.furniture_min_pages
        )
        state.save(out)
        # corrections.json is a person's; it is read here, never written.
        write_outputs(out, state, sources, settings, corrections=Corrections.load(out))
    return state


def run_job(
    sources: list[PageSource],
    out_dir: str | Path,
    settings: Settings | None = None,
    *,
    on_page: OnPage | None = None,
    should_stop: Callable[[], bool] | None = None,
    force: bool = False,
    precheck: dict[str, float] | None = None,
    title: str | None = None,
    finalize_lock=None,
) -> JobSummary:
    """Read every page in order, writing results as each one completes.

    Resumable: `state.json` in out_dir records every finished page; a re-run
    skips pages whose file is unchanged (use force=True to redo them).
    Pausable: should_stop() is polled before each page; a True stops pulling
    from the queue and the outputs so far stay valid. `finalize_lock` (a
    threading lock) is held while the outputs are rewritten, so another
    writer of the same folder (the app saving a correction) can take turns.
    """
    from .outputs import JobState

    settings = settings or Settings()
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    state = JobState.load(out)
    state.settings = settings.to_dict()
    state.title = title or state.title or out.name
    precheck = precheck or {}

    summary = JobSummary(out_dir=str(out), total=len(sources))
    t0 = time.perf_counter()
    preview_dir = out.resolve() / PREVIEW_DIR if settings.previews else None

    def finalize():
        refresh_outputs(out, sources, settings, state=state, lock=finalize_lock)

    def save_state():
        with finalize_lock if finalize_lock is not None else nullcontext():
            state.save(out)

    written = time.monotonic()

    for i, src in enumerate(sources, start=1):
        if should_stop and should_stop():
            summary.stopped_early = True
            break
        prior = state.pages.get(src.key)
        resumed = (
            prior is not None
            and prior.status == "done"
            and not force
            and prior.fingerprint == fingerprint(src.path)
        )
        if resumed:
            rec = prior
            summary.resumed += 1
        else:
            try:
                rec = process_page(
                    src, settings, sharpness=precheck.get(src.key), preview_dir=preview_dir
                )
            except Exception as exc:
                rec = PageRecord(
                    key=src.key,
                    source=str(src.path),
                    label=src.label,
                    page_index=src.page_index,
                    id=src.page_id,
                    status="error",
                    error=f"{type(exc).__name__}: {exc}",
                    fingerprint=fingerprint(src.path) if src.path.exists() else "",
                    processed_at=datetime.now(UTC).isoformat(timespec="seconds"),
                )
                summary.failed += 1
            else:
                summary.processed += 1
                if rec.preview:
                    rec.preview = Path(rec.preview).relative_to(out.resolve()).as_posix()
        rec.page = i
        state.pages[src.key] = rec
        # state.json after every page, so a crash loses nothing and a re-run resumes.
        # The combined files only every few seconds: rewriting them all after each of
        # 400 pages made each page slower than the one before.
        if time.monotonic() - written >= OUTPUTS_EVERY:
            finalize()
            written = time.monotonic()
        else:
            save_state()
        if on_page:
            on_page(rec, i, len(sources), resumed)

    if settings.sort == "printed" and not summary.stopped_early:
        printed = {s.key: state.pages[s.key].printed_page for s in sources if s.key in state.pages}
        sources, summary.order_notes = order_by_printed_page(sources, printed)
        for i, src in enumerate(sources, start=1):
            if src.key in state.pages:
                state.pages[src.key].page = i
    finalize()
    summary.records = [state.pages[s.key] for s in sources if s.key in state.pages]
    summary.warnings = job_warnings(summary.records, settings)
    summary.elapsed = round(time.perf_counter() - t0, 2)
    return summary
