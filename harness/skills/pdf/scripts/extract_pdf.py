#!/usr/bin/env python3
"""
Universal offline PDF & Image extractor (digital + scanned + mixed) for the pdf skill.
- Per-page routing: inspects every page individually for digital text, scanned images,
  fake-digital hidden/vector text, and legacy non-Unicode Tamil fonts.
- Digital pages: pdfplumber + PyMuPDF with automatic table strategy cascade
  (lines -> lines_strict -> text/lines -> text/text), bounding-box merged-cell handling,
  multi-page table stitching via column X-edge alignment, multi-column gutter detection,
  double-printed fake-bold deduplication, ligature expansion, ZWNJ cleanup, and
  hidden PDF content extraction (AcroForm widgets, annotations, embedded files, signatures).
- Scanned pages & standalone images: giant-page pixel cap (<=3000px), auto-orientation
  (90/180/270 deg), smart UVDoc unwarping (--unwarp auto|always|never) in bounded RAM batches,
  RapidDoc (ONNX) with proper colspan/rowspan HTML table parsing, RapidOCR fallback for
  Tamil/faint text, and real per-page OCR confidence reporting in metadata.json.
"""

from __future__ import annotations

import os

# Cap BLAS / OpenMP / ONNXRuntime CPU threads BEFORE importing numeric/ML libraries
# so OCR never starves concurrent local LLM inference.
_MAX_THREADS = min(4, os.cpu_count() or 4)
for _env_var in (
    "OMP_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
    "NUMEXPR_NUM_THREADS",
    "ORT_INTRA_OP_NUM_THREADS",
    "ORT_INTER_OP_NUM_THREADS",
):
    os.environ.setdefault(_env_var, str(_MAX_THREADS))

import argparse
import gc
import json
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".webp"}

LEGACY_TAMIL_FONTS = (
    "bamini",
    "tab",
    "tam",
    "vanavil",
    "shree-tam",
    "shreetam",
    "senthamil",
    "amudham",
    "tsc",
)

import unicodedata

LIGATURE_MAP = str.maketrans({
    "\ufb00": "ff",
    "\ufb01": "fi",
    "\ufb02": "fl",
    "\ufb03": "ffi",
    "\ufb04": "ffl",
    "\ufb05": "st",
    "\ufb06": "st",
    "\u200c": "",  # Strip invisible ZWNJ artifacts common in Tamil PDFs / Tesseract tam
    "\u200d": "",  # Strip invisible ZWJ artifacts
})

TAMIL_UNICODE_RE = re.compile(r"[\u0B80-\u0BFF]")
READABLE_CHAR_RE = re.compile(r"[A-Za-z0-9\u0900-\u0D7F\u4E00-\u9FFF]")


def _clean_text_quality(text: str) -> str:
    if not text:
        return ""
    return unicodedata.normalize("NFC", text).translate(LIGATURE_MAP)


# ---------------------------------------------------------------------------
# Proper colspan / rowspan HTML Table Parser
# ---------------------------------------------------------------------------
class _SingleTableParser(HTMLParser):
    """HTML table parser with an occupied-cell grid matrix for exact colspan/rowspan alignment."""

    def __init__(self):
        super().__init__()
        self._grid: dict[tuple[int, int], str] = {}
        self._max_row = -1
        self._max_col = -1
        self._row_idx = -1
        self._col_idx = 0
        self._in_cell = False
        self._cell_buf: list[str] = []
        self._colspan = 1
        self._rowspan = 1

    def _next_free_col(self, r: int, c: int) -> int:
        while (r, c) in self._grid:
            c += 1
        return c

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]):
        t = tag.lower()
        if t == "tr":
            self._row_idx += 1
            self._col_idx = 0
        elif t in ("td", "th"):
            if self._row_idx < 0:
                self._row_idx = 0
            self._in_cell = True
            self._cell_buf = []
            attr_map = {k.lower(): (v or "") for k, v in attrs}
            try:
                self._colspan = max(1, int(re.match(r"\d+", attr_map.get("colspan", "1") or "1").group(0)))  # type: ignore[union-attr]
            except Exception:
                self._colspan = 1
            try:
                self._rowspan = max(1, int(re.match(r"\d+", attr_map.get("rowspan", "1") or "1").group(0)))  # type: ignore[union-attr]
            except Exception:
                self._rowspan = 1
        elif t == "br" and self._in_cell:
            self._cell_buf.append(" ")

    def handle_endtag(self, tag: str):
        t = tag.lower()
        if t in ("td", "th") and self._in_cell:
            self._in_cell = False
            val = _clean_text_quality(" ".join("".join(self._cell_buf).split()))
            c0 = self._next_free_col(self._row_idx, self._col_idx)
            for dr in range(self._rowspan):
                for dc in range(self._colspan):
                    rr = self._row_idx + dr
                    cc = c0 + dc
                    # Place value in origin cell; keep empty string for spanned continuation cells
                    # (matching clean non-duplicated tabular layout while preserving exact column alignment).
                    self._grid[(rr, cc)] = val if (dr == 0 and dc == 0) else ""
                    if rr > self._max_row:
                        self._max_row = rr
                    if cc > self._max_col:
                        self._max_col = cc
            self._col_idx = c0 + self._colspan

    def handle_data(self, data: str):
        if self._in_cell:
            self._cell_buf.append(data)

    @property
    def rows(self) -> list[list[str]]:
        if self._max_row < 0 or self._max_col < 0:
            return []
        out: list[list[str]] = []
        for r in range(self._max_row + 1):
            row = [self._grid.get((r, c), "") for c in range(self._max_col + 1)]
            if any(cell.strip() for cell in row):
                out.append(row)
        return out


def _parse_html_table(html: str) -> list[list[str]]:
    p = _SingleTableParser()
    p.feed(html or "")
    return p.rows


# ---------------------------------------------------------------------------
# Per-page inspection & hidden PDF content extraction (PyMuPDF)
# ---------------------------------------------------------------------------
def _has_legacy_tamil_font(fonts: list[tuple]) -> list[str]:
    found: list[str] = []
    for f in fonts or []:
        fname = str(f[3] if len(f) > 3 else "").lower()
        # Strip subset prefix like 'ABCDEF+Bamini'
        base = fname.split("+")[-1]
        for marker in LEGACY_TAMIL_FONTS:
            if marker in base:
                found.append(str(f[3]))
                break
    return found


def _inspect_pdf_pages_and_hidden(
    pdf_path: Path,
    password: str | None,
    out_dir: Path,
) -> dict[str, Any]:
    """
    Open PDF with pymupdf, handle owner/user passwords, classify every page as
    digital vs OCR (detecting fake-digital & legacy Tamil fonts), and extract
    hidden PDF content (forms, annotations, embedded files, signatures).
    """
    import pymupdf

    doc = pymupdf.open(str(pdf_path))
    used_password: str | None = None
    password_status = "none"

    if doc.is_encrypted:
        if doc.authenticate(""):
            used_password = ""
            password_status = "owner_password_auto_unlocked"
        elif password is not None and doc.authenticate(password):
            used_password = password
            password_status = "user_password_unlocked"
        else:
            doc.close()
            return {
                "password_required": True,
                "password_status": "password_required",
                "num_pages": 0,
            }

    num_pages = len(doc)
    page_classifications: list[dict[str, Any]] = []
    forms_out: list[dict[str, Any]] = []
    annots_out: list[dict[str, Any]] = []
    embedded_out: list[dict[str, Any]] = []
    sigflags = 0

    try:
        sf = int(doc.get_sigflags() or 0)
        sigflags = sf if sf > 0 else 0
    except Exception:
        sigflags = 0

    # Embedded portfolio files
    try:
        emb_names = list(doc.embfile_names() or [])
        if emb_names:
            emb_dir = out_dir / "embedded_files"
            emb_dir.mkdir(parents=True, exist_ok=True)
            for name in emb_names:
                info = doc.embfile_info(name) or {}
                data = doc.embfile_get(name)
                safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(name).name) or "embedded.bin"
                target = emb_dir / safe_name
                target.write_bytes(data)
                embedded_out.append({
                    "name": name,
                    "saved_path": str(target),
                    "size": len(data),
                    "description": info.get("desc", ""),
                })
    except Exception:
        pass

    has_tamil_unicode = False

    for p_idx in range(num_pages):
        page = doc[p_idx]
        pno = p_idx + 1
        rect = page.rect
        page_area = max(float(rect.width * rect.height), 1.0)

        # Text & character quality
        raw_txt = _clean_text_quality(page.get_text("text") or "")
        stripped = raw_txt.strip()
        readable_chars = len(READABLE_CHAR_RE.findall(stripped))
        if TAMIL_UNICODE_RE.search(stripped):
            has_tamil_unicode = True

        bad_chars = sum(
            1
            for ch in stripped
            if ch == "\ufffd" or (0xE000 <= ord(ch) <= 0xF8FF) or (ord(ch) < 32 and ch not in "\n\r\t")
        )
        gibberish_ratio = (bad_chars / max(len(stripped), 1)) if stripped else 0.0

        # Image coverage ratio
        img_area = 0.0
        try:
            for info in page.get_image_info(xrefs=True) or []:
                bbox = info.get("bbox")
                if bbox:
                    ir = pymupdf.Rect(bbox) & rect
                    if not ir.is_empty:
                        img_area += float(ir.width * ir.height)
        except Exception:
            pass
        img_coverage = min(1.0, img_area / page_area)

        # Vector drawing count
        try:
            drawing_count = len(page.get_drawings() or [])
        except Exception:
            drawing_count = 0

        # Legacy Tamil fonts
        try:
            legacy_fonts = _has_legacy_tamil_font(page.get_fonts(full=False))
        except Exception:
            legacy_fonts = []

        # Routing decision
        route = "digital"
        reason = "digital_text"
        warnings: list[str] = []

        has_native_ledger_rows = (
            len(re.findall(r"\b\d{1,2}[-/]\d{1,2}[-/]\d{2,4}\b", raw_txt)) >= 3
            and len(re.findall(r"\b\d[\d,]*\.\d{2}\b", raw_txt)) >= 3
        )

        if legacy_fonts:
            route = "ocr"
            reason = "legacy_tamil_font"
            warnings.append(f"Legacy non-Unicode Tamil font detected ({', '.join(legacy_fonts[:3])}); routed to OCR.")
        elif img_coverage >= 0.50 and (
            gibberish_ratio > 0.25
            or (
                not has_native_ledger_rows
                and (
                    readable_chars < 650
                    or (img_coverage >= 0.65 and len(re.findall(r"\b\d{1,2}[-/]\d{1,2}[-/]\d{2,4}\b", raw_txt)) < 3)
                )
            )
        ):
            route = "ocr"
            reason = "fake_digital_or_scanned_image"
            if readable_chars > 0:
                warnings.append("Large scanned page image with sparse/stamp or garbled text layer; routed to OCR.")
        elif readable_chars < 20 and drawing_count > 150:
            route = "ocr"
            reason = "vector_drawn_text"
            warnings.append(f"High vector drawing count ({drawing_count}) with near-zero text; routed to OCR.")
        elif readable_chars < 40 and img_coverage > 0.15:
            route = "ocr"
            reason = "scanned_page"
        elif readable_chars == 0 and img_coverage <= 0.02 and drawing_count <= 10:
            route = "digital"
            reason = "blank_page"

        # Hidden content: AcroForm widgets
        try:
            for w in page.widgets() or []:
                fname = getattr(w, "field_name", "") or ""
                fval = getattr(w, "field_value", "")
                ftype = getattr(w, "field_type_string", "") or ""
                if fname or fval:
                    forms_out.append({
                        "page": pno,
                        "field_name": str(fname),
                        "field_type": str(ftype),
                        "value": "" if fval is None else str(fval),
                    })
        except Exception:
            pass

        # Hidden content: Annotations
        try:
            for a in page.annots() or []:
                atype = a.type[1] if a.type and len(a.type) > 1 else str(a.type)
                info = a.info or {}
                content = (info.get("content") or "").strip()
                title = (info.get("title") or "").strip()
                if content or atype in ("Text", "FreeText", "Stamp", "Highlight", "Popup"):
                    annots_out.append({
                        "page": pno,
                        "type": str(atype),
                        "title": title,
                        "content": content,
                    })
        except Exception:
            pass

        page_classifications.append({
            "page": pno,
            "route": route,
            "reason": reason,
            "readable_chars": readable_chars,
            "image_coverage": round(img_coverage, 3),
            "drawing_count": drawing_count,
            "gibberish_ratio": round(gibberish_ratio, 3),
            "rotation": int(getattr(page, "rotation", 0) or 0),
            "legacy_tamil_font": bool(legacy_fonts),
            "legacy_tamil_font_names": legacy_fonts,
            "warnings": warnings,
        })

    toc_out: list[dict[str, Any]] = []
    try:
        for entry in doc.get_toc(simple=True) or []:
            if len(entry) >= 3:
                title = " ".join(str(entry[1]).split())
                if title:
                    toc_out.append({
                        "level": int(entry[0]),
                        "title": title,
                        "page": int(entry[2]),
                    })
    except Exception:
        toc_out = []

    doc.close()
    return {
        "password_required": False,
        "password_status": password_status,
        "used_password": used_password,
        "num_pages": num_pages,
        "has_tamil_unicode": has_tamil_unicode,
        "toc": toc_out,
        "page_classifications": page_classifications,
        "hidden_content": {
            "forms": forms_out,
            "annotations": annots_out,
            "embedded_files": embedded_out,
            "sigflags": sigflags,
        },
    }


# ---------------------------------------------------------------------------
# Digital Page Extraction (pdfplumber)
# ---------------------------------------------------------------------------
def _needs_dedupe(page) -> bool:
    """Detect double-printed fake-bold characters at nearly identical coordinates."""
    chars = getattr(page, "chars", None) or []
    if len(chars) < 20:
        return False
    dups = 0
    sample = chars[:400]
    for i in range(1, len(sample)):
        a, b = sample[i - 1], sample[i]
        if (
            a.get("text") == b.get("text")
            and str(a.get("text") or "").strip()
            and abs(float(a.get("x0", 0)) - float(b.get("x0", 0))) <= 0.6
            and abs(float(a.get("top", 0)) - float(b.get("top", 0))) <= 0.6
        ):
            dups += 1
    return (dups / len(sample)) > 0.08


def _detect_multicolumn_gutters(page) -> list[tuple[float, float]]:
    """
    Detect vertical white gutters separating 2 or 3 narrative columns on non-table pages.
    Returns list of (x0, x1) column crop intervals if multi-column layout is detected, else [].
    """
    words = page.extract_words(keep_blank_chars=False, use_text_flow=False) or []
    if len(words) < 30:
        return []
    pw = float(page.width or 0)
    ph = float(page.height or 0)
    if pw <= 0 or ph <= 0:
        return []

    # Exclude top/bottom 8% header/footer bands when detecting body column gutters
    body_words = [w for w in words if 0.08 * ph <= float(w["top"]) <= 0.92 * ph]
    if len(body_words) < 25:
        return []

    # Group body words into horizontal lines (~4pt tolerance)
    lines_y: dict[int, list[tuple[float, float]]] = {}
    for w in body_words:
        yk = int(round(float(w["top"]) / 5.0))
        lines_y.setdefault(yk, []).append((float(w["x0"]), float(w["x1"])))
    if len(lines_y) < 8:
        return []

    # Scan candidate vertical cut positions across central 15%..85% of page width
    step = 4.0
    n_lines = len(lines_y)
    xs: list[float] = []
    x = 0.15 * pw
    while x <= 0.85 * pw:
        # Count lines where a word crosses x
        crossing = sum(1 for spans in lines_y.values() if any(a - 1.0 <= x <= b + 1.0 for a, b in spans))
        if crossing <= max(1, int(0.15 * n_lines)):
            xs.append(x)
        x += step

    if not xs:
        return []

    # Collapse contiguous free-x positions into gutter intervals
    gutters: list[tuple[float, float]] = []
    g_start = xs[0]
    g_prev = xs[0]
    for cur in xs[1:]:
        if cur - g_prev <= step + 0.5:
            g_prev = cur
        else:
            if (g_prev - g_start) >= 10.0:
                gutters.append((g_start, g_prev))
            g_start = cur
            g_prev = cur
    if (g_prev - g_start) >= 10.0:
        gutters.append((g_start, g_prev))

    if not gutters or len(gutters) > 2:
        return []

    # Build column bounds and verify each column has substantial text (>=15% of body words)
    cuts = [0.0] + [(a + b) / 2.0 for a, b in gutters] + [pw]
    col_bounds = [(cuts[i], cuts[i + 1]) for i in range(len(cuts) - 1)]
    counts = [
        sum(1 for w in body_words if x0 <= (float(w["x0"]) + float(w["x1"])) / 2.0 < x1)
        for x0, x1 in col_bounds
    ]
    if all(c >= max(8, int(0.15 * len(body_words))) for c in counts):
        return col_bounds
    return []


def _extract_clean_table_from_obj(tbl_obj) -> tuple[list[list[str]], list[float]]:
    """
    Use pdfplumber Table object's extract() + cell bboxes to cleanly handle merged cells
    (None = merged continuation, '' = empty cell) and return normalized rows + column X-edges.
    """
    raw_tbl = tbl_obj.extract() or []
    non_empty_rows = [
        row for row in raw_tbl
        if row and any(c is not None and str(c).strip() for c in row)
    ]
    if not non_empty_rows:
        return [], []

    max_cols = max(len(r) for r in non_empty_rows)
    keep_cols = [
        ci for ci in range(max_cols)
        if any(ci < len(r) and r[ci] is not None for r in non_empty_rows)
    ]
    if not keep_cols:
        return [], []

    rows = [
        [
            (
                _clean_text_quality(" ".join(str(r[ci]).split()))
                if (ci < len(r) and r[ci] is not None)
                else ""
            )
            for ci in keep_cols
        ]
        for r in non_empty_rows
    ]

    # Collect sorted unique column left/right X-edges from table cells
    x_edges: list[float] = []
    try:
        edge_set: set[float] = set()
        for cell in tbl_obj.cells or []:
            if cell and len(cell) >= 4:
                edge_set.add(round(float(cell[0]), 1))
                edge_set.add(round(float(cell[2]), 1))
        # Deduplicate edges within 2pt
        for ex in sorted(edge_set):
            if not x_edges or (ex - x_edges[-1]) > 2.0:
                x_edges.append(ex)
    except Exception:
        x_edges = []

    return rows, x_edges


def _score_table_candidate(rows: list[list[str]], is_borderless: bool) -> float:
    if len(rows) < 2:
        return 0.0
    col_cnt = max(len(r) for r in rows)
    if col_cnt < 2:
        return 0.0
    total_cells = len(rows) * col_cnt
    non_empty = sum(1 for r in rows for c in r if c.strip())
    density = non_empty / max(total_cells, 1)
    if density < 0.25:
        return 0.0
    if is_borderless:
        # Strict check for text/text borderless tables so prose paragraphs aren't misclassified
        if len(rows) < 3 or col_cnt < 2 or density < 0.45:
            return 0.0
        avg_cell_len = sum(len(c) for r in rows for c in r if c.strip()) / max(non_empty, 1)
        if avg_cell_len > 55:
            return 0.0
    return (len(rows) * min(col_cnt, 12)) * (0.4 + 0.6 * density)


def _extract_tables_cascade(
    page,
) -> list[tuple[list[list[str]], list[float], str, tuple[float, float, float, float]]]:
    """
    Official pdfplumber table strategy cascade:
      1. lines / lines
      2. lines_strict / lines_strict
      3. vertical: text, horizontal: lines
      4. text / text (borderless, strictly scored)
    Stops early when a bordered strategy produces clean high-quality tables.
    Returns (rows, x_edges, strategy_name, bbox) sorted top-to-bottom on the page.
    """
    strategies = [
        ("lines", {"vertical_strategy": "lines", "horizontal_strategy": "lines"}, False),
        ("lines_strict", {"vertical_strategy": "lines_strict", "horizontal_strategy": "lines_strict"}, False),
        ("text_lines", {"vertical_strategy": "text", "horizontal_strategy": "lines"}, False),
        ("text_text", {"vertical_strategy": "text", "horizontal_strategy": "text"}, True),
    ]

    best_score = 0.0
    best_results: list[tuple[list[list[str]], list[float], str, tuple[float, float, float, float]]] = []

    for name, settings, is_borderless in strategies:
        try:
            tbl_objs = page.find_tables(table_settings=settings) or []
        except Exception:
            continue
        parsed: list[tuple[list[list[str]], list[float], str, tuple[float, float, float, float]]] = []
        total_score = 0.0
        for tobj in tbl_objs:
            rows, x_edges = _extract_clean_table_from_obj(tobj)
            sc = _score_table_candidate(rows, is_borderless=is_borderless)
            if sc > 0:
                raw_bb = getattr(tobj, "bbox", None) or (0.0, 0.0, float(page.width), float(page.height))
                bbox = (float(raw_bb[0]), float(raw_bb[1]), float(raw_bb[2]), float(raw_bb[3]))
                parsed.append((rows, x_edges, name, bbox))
                total_score += sc
        if total_score > best_score:
            best_score = total_score
            best_results = parsed
        # Fast-path: if bordered lines / lines_strict yielded solid tables, don't waste time on borderless heuristics
        if not is_borderless and name in ("lines", "lines_strict") and best_results and best_score >= 8.0:
            break

    best_results.sort(key=lambda item: (item[3][1], item[3][0]))
    return best_results


def _extract_outside_table_lines(
    page,
    table_bboxes: list[tuple[float, float, float, float]],
) -> list[tuple[float, float, str]]:
    """
    Official pdfplumber bbox-filter pattern: extract text lines whose character centers
    lie strictly outside all detected table bounding boxes, sorted top-to-bottom.
    Returns list of (top, bottom, cleaned_text).
    """
    if not table_bboxes:
        return []

    def _outside_tables(obj: dict[str, Any]) -> bool:
        if obj.get("object_type") != "char":
            return True
        cx = (float(obj.get("x0", 0.0)) + float(obj.get("x1", 0.0))) * 0.5
        cy = (float(obj.get("top", 0.0)) + float(obj.get("bottom", 0.0))) * 0.5
        return not any(
            (x0 - 1.0) <= cx <= (x1 + 1.0) and (top - 1.0) <= cy <= (bottom + 1.0)
            for x0, top, x1, bottom in table_bboxes
        )

    out: list[tuple[float, float, str]] = []
    try:
        filtered = page.filter(_outside_tables)
        for ln in filtered.extract_text_lines(return_chars=False) or []:
            t = _clean_text_quality(" ".join(str(ln.get("text") or "").split()))
            if t:
                out.append((float(ln.get("top", 0.0)), float(ln.get("bottom", 0.0)), t))
    except Exception:
        return []
    out.sort(key=lambda item: item[0])
    return out


def _extract_digital_pages(
    pdf_path: Path,
    page_numbers: list[int],
    password: str | None,
) -> tuple[dict[int, str], dict[int, str], list[dict[str, Any]]]:
    """Extract text & tables from selected 1-based digital pages using pdfplumber."""
    import pdfplumber

    page_md: dict[int, str] = {}
    page_headers: dict[int, str] = {}
    tables_out: list[dict[str, Any]] = []

    open_kwargs: dict[str, Any] = {}
    if password is not None:
        open_kwargs["password"] = password

    with pdfplumber.open(str(pdf_path), **open_kwargs) as pdf:
        for pno in page_numbers:
            raw_page = pdf.pages[pno - 1]
            work_page = raw_page
            try:
                if _needs_dedupe(raw_page):
                    work_page = raw_page.dedupe_chars(tolerance=1)

                # Extract tables via automatic strategy cascade (with bboxes, sorted top-to-bottom)
                extracted_tbls = _extract_tables_cascade(work_page)

                # Extract narrative text (with multi-column gutter detection when page has no tables)
                txt = ""
                if not extracted_tbls:
                    gutters = _detect_multicolumn_gutters(work_page)
                    if gutters:
                        col_texts: list[str] = []
                        ph = float(work_page.height)
                        for x0, x1 in gutters:
                            cropped = work_page.crop((x0, 0.0, x1, ph))
                            ct = _clean_text_quality((cropped.extract_text() or "").strip())
                            if ct:
                                col_texts.append(ct)
                        txt = "\n\n".join(col_texts)

                if not txt:
                    txt = _clean_text_quality((work_page.extract_text() or "").strip())

                # Extract non-table lines for clean page headers & exact per-table headings
                table_bboxes = [item[3] for item in extracted_tbls]
                outside_lines = _extract_outside_table_lines(work_page, table_bboxes)

                if outside_lines:
                    first_tbl_top = table_bboxes[0][1]
                    above_first = [t for top, _bot, t in outside_lines if top < first_tbl_top + 2.0]
                    hdr_src = above_first[:3] if above_first else [t for _top, _bot, t in outside_lines[:3]]
                    hdr = " | ".join(hdr_src)[:220]
                else:
                    lines = [l.strip() for l in txt.splitlines() if l.strip()]
                    hdr = " | ".join(lines[:3])[:220]

                page_headers[pno] = hdr
                page_md[pno] = f"## Page {pno}\n\n{txt}"

                prev_bottom = -1.0
                for rows, x_edges, strat_name, bbox in extracted_tbls:
                    cur_top, cur_bottom = bbox[1], bbox[3]
                    above_cur = [
                        t
                        for l_top, l_bot, t in outside_lines
                        if (l_top >= prev_bottom - 2.0) and (l_bot <= cur_top + 4.0 or l_top < cur_top + 2.0)
                    ]
                    # Keep the closest heading lines immediately above this table (avoid unrelated prose far above)
                    table_heading = " | ".join(above_cur[-3:])[:220] if above_cur else ""
                    sec_ctx = table_heading or hdr
                    tables_out.append({
                        "table_index": 0,  # assigned globally later
                        "page": pno,
                        "page_header": hdr,
                        "table_heading": table_heading,
                        "section_context": sec_ctx,
                        "table_bbox": [round(v, 1) for v in bbox],
                        "row_count": len(rows),
                        "col_count": max(len(r) for r in rows),
                        "headers": rows[0],
                        "rows": rows,
                        "col_x_edges": x_edges,
                        "extraction_strategy": strat_name,
                    })
                    prev_bottom = max(prev_bottom, cur_bottom)
            finally:
                # Explicitly flush cache & close page to prevent RAM leaks on 400+ page PDFs
                try:
                    if work_page is not raw_page:
                        work_page.flush_cache()
                except Exception:
                    pass
                try:
                    raw_page.flush_cache()
                    raw_page.close()
                except Exception:
                    pass

    return page_md, page_headers, tables_out


# ---------------------------------------------------------------------------
# Multi-page Table Stitching via Column X-Edge Alignment
# ---------------------------------------------------------------------------
def _edges_align(edges_a: list[float], edges_b: list[float]) -> bool:
    if not edges_a or not edges_b or len(edges_a) != len(edges_b):
        return False
    diffs = [abs(a - b) for a, b in zip(edges_a, edges_b)]
    return (sum(diffs) / len(diffs)) <= 6.0 and max(diffs) <= 12.0


def _stitch_multipage_tables(tables: list[dict[str, Any]]) -> None:
    """
    Assign sequential table_index and mark multi-page continuation tables when
    consecutive pages share identical column count and aligned column X-edges.
    """
    tables.sort(key=lambda t: (int(t.get("page", 0)), int(t.get("_orig_order", 0))))
    for idx, t in enumerate(tables, start=1):
        t.pop("_orig_order", None)
        t["table_index"] = idx

    # Track last table on each page
    last_on_page: dict[int, dict[str, Any]] = {}
    first_on_page_seen: set[int] = set()
    for t in tables:
        pno = int(t.get("page", 0))
        if pno > 1 and pno not in first_on_page_seen:
            first_on_page_seen.add(pno)
            prev_t = last_on_page.get(pno - 1)
            if prev_t is not None and int(prev_t.get("col_count", 0)) == int(t.get("col_count", 0)):
                if _edges_align(prev_t.get("col_x_edges") or [], t.get("col_x_edges") or []):
                    root_idx = prev_t.get("continues_table_index") or prev_t["table_index"]
                    t["continues_table_index"] = root_idx
                    t["is_continuation_table"] = True
        last_on_page[pno] = t


# ---------------------------------------------------------------------------
# Scanned Page & Image Helpers (Giant-Page Cap, Auto-Orientation, Smart UVDoc)
# ---------------------------------------------------------------------------
def _find_uvdoc_model() -> Path | None:
    cache_root = Path(os.environ.get("XDG_CACHE_HOME") or (Path.home() / ".cache"))
    candidates = [
        cache_root / "rapid_doc" / "models" / "uvdoc.onnx",
        Path.home() / ".cache" / "rapid_doc" / "models" / "uvdoc.onnx",
    ]
    for p in candidates:
        if p.exists():
            return p
    return None


def _cap_image_dimensions(bgr, max_dim: int = 3000):
    import cv2

    h, w = bgr.shape[:2]
    m = max(h, w)
    if m <= max_dim:
        return bgr
    scale = max_dim / float(m)
    return cv2.resize(bgr, (max(1, int(w * scale)), max(1, int(h * scale))), interpolation=cv2.INTER_AREA)


def _detect_orientation_degrees(bgr) -> int:
    """Detect 90/180/270-degree page rotation using Tesseract OSD (--psm 0) when installed."""
    if not shutil.which("tesseract"):
        return 0
    import cv2

    # Downscale to ~1600px max for fast OSD
    small = _cap_image_dimensions(bgr, max_dim=1600)
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
        tmp_png = Path(tf.name)
    try:
        cv2.imwrite(str(tmp_png), small)
        proc = subprocess.run(
            ["tesseract", str(tmp_png), "stdout", "--psm", "0"],
            capture_output=True,
            text=True,
            timeout=15,
        )
        out = (proc.stdout or "") + "\n" + (proc.stderr or "")
        m_rot = re.search(r"Rotate:\s*(\d+)", out)
        m_conf = re.search(r"Orientation confidence:\s*([0-9.]+)", out)
        if m_rot and m_conf:
            rot = int(m_rot.group(1))
            conf = float(m_conf.group(1))
            if rot in (90, 180, 270) and conf >= 2.0:
                return rot
    except Exception:
        pass
    finally:
        try:
            tmp_png.unlink(missing_ok=True)
        except Exception:
            pass
    return 0


def _rotate_bgr(bgr, deg_cw: int):
    import cv2

    if deg_cw == 90:
        return cv2.rotate(bgr, cv2.ROTATE_90_CLOCKWISE)
    if deg_cw == 180:
        return cv2.rotate(bgr, cv2.ROTATE_180)
    if deg_cw == 270:
        return cv2.rotate(bgr, cv2.ROTATE_90_COUNTERCLOCKWISE)
    return bgr


def _page_needs_uvdoc(bgr) -> bool:
    """
    Universal warp/camera-photo detector for --unwarp auto:
    Returns True ONLY when the page shows dark camera border/background,
    strong illumination gradient, or noticeable skew (>1.8 deg), so crisp flat
    scanner PDFs are never needlessly blurred by UVDoc.
    """
    import cv2
    import numpy as np

    small = _cap_image_dimensions(bgr, max_dim=1000)
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    h, w = gray.shape

    # 1. Dark camera background border check (outer 3% rim darker than center)
    rim = max(4, int(0.03 * min(h, w)))
    border_pixels = np.concatenate([
        gray[:rim, :].ravel(),
        gray[-rim:, :].ravel(),
        gray[:, :rim].ravel(),
        gray[:, -rim:].ravel(),
    ])
    center_med = float(np.median(gray[rim:-rim, rim:-rim]))
    border_dark_frac = float(np.mean(border_pixels < min(160.0, center_med - 35.0)))
    if border_dark_frac > 0.15:
        return True

    # 2. Photographed paper tint or illumination gradient (camera scan vs crisp white flatbed scan)
    if center_med < 235.0:
        return True
    q1 = float(np.median(gray[: h // 2, : w // 2]))
    q2 = float(np.median(gray[: h // 2, w // 2 :]))
    q3 = float(np.median(gray[h // 2 :, : w // 2]))
    q4 = float(np.median(gray[h // 2 :, w // 2 :]))
    if (max(q1, q2, q3, q4) - min(q1, q2, q3, q4)) > 15.0:
        return True

    # 3. Skew angle via Hough lines on edges (>0.8 deg skew indicates photographed/tilted scan)
    edges = cv2.Canny(gray, 50, 150)
    lines = cv2.HoughLinesP(edges, 1, np.pi / 180.0, threshold=80, minLineLength=max(40, w // 6), maxLineGap=10)
    if lines is not None and len(lines) >= 5:
        angles = []
        for ln in lines[:80]:
            x1, y1, x2, y2 = ln.reshape(-1)[:4]
            ang = abs(float(np.degrees(np.arctan2(y2 - y1, x2 - x1))))
            if ang > 45:
                ang = abs(90.0 - ang)
            angles.append(ang)
        if angles and float(np.median(angles)) > 0.8:
            return True

    return False


def _preprocess_scanned_range_to_pdf(
    pdf_path: Path,
    page_numbers: list[int],
    password: str | None,
    out_pdf_path: Path,
    unwarp_mode: str,
    batch_size: int = 16,
) -> tuple[bool, int, dict[int, int]]:
    """
    Render selected 1-based scanned pages with giant-page pixel cap (<=3000px),
    auto-orient 90/180/270 deg rotations, and optionally run UVDoc in bounded batches.
    Returns (wrote_preprocessed_pdf, uvdoc_pages_count, rotated_map).
    """
    import cv2
    import numpy as np
    import pymupdf
    from PIL import Image

    model_path = _find_uvdoc_model() if unwarp_mode != "never" else None
    uvdoc_sess = None
    uvdoc_inp = None

    def _get_uvdoc():
        nonlocal uvdoc_sess, uvdoc_inp
        if uvdoc_sess is None and model_path is not None:
            import onnxruntime as ort

            so = ort.SessionOptions()
            so.intra_op_num_threads = _MAX_THREADS
            so.inter_op_num_threads = 1
            uvdoc_sess = ort.InferenceSession(str(model_path), sess_options=so, providers=["CPUExecutionProvider"])
            uvdoc_inp = uvdoc_sess.get_inputs()[0].name
        return uvdoc_sess, uvdoc_inp

    doc = pymupdf.open(str(pdf_path))
    if doc.is_encrypted:
        doc.authenticate(password or "")

    uvdoc_count = 0
    rotated_map: dict[int, int] = {}
    any_modified = False

    # First pass in batches: render, inspect orientation & warp; save processed pages to a fresh PDF via pymupdf
    out_doc = pymupdf.open()
    try:
        for b_start in range(0, len(page_numbers), batch_size):
            batch = page_numbers[b_start : b_start + batch_size]
            for pno in batch:
                page = doc[pno - 1]
                rect = page.rect
                max_pt = max(float(rect.width), float(rect.height), 1.0)
                # Preserve native pixel resolution on single-image scanned pages (never upscale & blur);
                # otherwise target ~200 DPI while capping rendered max dimension <= 2800px for bounded RAM.
                imgs = page.get_images(full=True)
                if len(imgs) == 1 and imgs[0][2] > 0 and imgs[0][3] > 0:
                    native_max = min(2800.0, float(max(imgs[0][2], imgs[0][3])))
                    scale = min(200.0 / 72.0, native_max / max_pt)
                else:
                    scale = min(200.0 / 72.0, 2800.0 / max_pt)
                pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
                rgb = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
                bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
                bgr = _cap_image_dimensions(bgr, max_dim=3000)

                rot = _detect_orientation_degrees(bgr)
                if rot:
                    bgr = _rotate_bgr(bgr, rot)
                    rotated_map[pno] = rot
                    any_modified = True

                do_uvdoc = (unwarp_mode == "always") or (unwarp_mode == "auto" and _page_needs_uvdoc(bgr))
                if do_uvdoc and model_path is not None:
                    try:
                        sess, inp_name = _get_uvdoc()
                        if sess is not None:
                            x = (bgr.astype(np.float32) / 255.0).transpose(2, 0, 1)[None, ...]
                            out = sess.run(None, {inp_name: x})[0]
                            bgr = np.clip(out[0].transpose(1, 2, 0) * 255.0, 0, 255).astype(np.uint8)
                            uvdoc_count += 1
                            any_modified = True
                    except Exception:
                        pass

                # Encode processed image as lossless PNG into output PDF page (avoids JPEG ringing on small digits)
                rgb_final = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
                pil_img = Image.fromarray(rgb_final)
                img_w, img_h = pil_img.size
                with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
                    tmp_png = Path(tf.name)
                try:
                    pil_img.save(str(tmp_png), "PNG")
                    p_new = out_doc.new_page(width=img_w * 72.0 / 200.0, height=img_h * 72.0 / 200.0)
                    p_new.insert_image(p_new.rect, filename=str(tmp_png))
                finally:
                    tmp_png.unlink(missing_ok=True)
            gc.collect()

        if any_modified or len(page_numbers) < len(doc):
            out_doc.save(str(out_pdf_path), deflate=True)
            return True, uvdoc_count, rotated_map
        return False, 0, rotated_map
    finally:
        out_doc.close()
        doc.close()
        gc.collect()


# ---------------------------------------------------------------------------
# RapidDoc & RapidOCR Extraction + Per-Page Confidence Scoring
# ---------------------------------------------------------------------------
def _extract_confidences_from_middle_json(middle_json: Any, page_map: dict[int, int]) -> dict[int, float]:
    """Extract average OCR confidence score per real 1-based page from RapidDoc middle_json."""
    scores_by_page: dict[int, list[float]] = {}

    def _walk(obj: Any, cur_pidx: int | None):
        if isinstance(obj, dict):
            pidx = obj.get("page_idx", cur_pidx)
            if "score" in obj and isinstance(obj["score"], (int, float)) and pidx is not None:
                sc = float(obj["score"])
                if 0.0 <= sc <= 1.0:
                    scores_by_page.setdefault(int(pidx), []).append(sc)
            for v in obj.values():
                if isinstance(v, (dict, list)):
                    _walk(v, pidx)
        elif isinstance(obj, list):
            for item in obj:
                if isinstance(item, (dict, list)):
                    _walk(item, cur_pidx)

    if isinstance(middle_json, dict) and "pdf_info" in middle_json:
        for idx, pinfo in enumerate(middle_json.get("pdf_info") or []):
            _walk(pinfo, int(pinfo.get("page_idx", idx)) if isinstance(pinfo, dict) else idx)
    else:
        _walk(middle_json, 0)

    out: dict[int, float] = {}
    for pidx, vals in scores_by_page.items():
        real_pno = page_map.get(pidx, pidx + 1)
        if vals:
            out[real_pno] = round(sum(vals) / len(vals), 4)
    return out


def _build_from_content_list(content_list: list, page_map: dict[int, int] | None = None):
    """Build page-header-preserved Markdown and structured tables from RapidDoc content_list."""
    page_discarded: dict[int, list[str]] = {}
    for blk in content_list:
        if not isinstance(blk, dict):
            continue
        raw_pidx = int(blk.get("page_idx", 0))
        pno = page_map.get(raw_pidx, raw_pidx + 1) if page_map else (raw_pidx + 1)
        if blk.get("type") == "discarded":
            txt = _clean_text_quality(" ".join(str(blk.get("text") or "").split()))
            if txt:
                page_discarded.setdefault(pno, []).append(txt)

    page_header_map = {
        pno: " | ".join(dict.fromkeys(parts))[:220]
        for pno, parts in page_discarded.items()
    }

    page_md_parts: dict[int, list[str]] = {}
    tables_out: list[dict[str, Any]] = []
    last_text_by_page: dict[int, str] = {}

    for blk in content_list:
        if not isinstance(blk, dict):
            continue
        raw_pidx = int(blk.get("page_idx", 0))
        pno = page_map.get(raw_pidx, raw_pidx + 1) if page_map else (raw_pidx + 1)
        btype = blk.get("type", "")

        if pno not in page_md_parts:
            hdr = page_header_map.get(pno, "")
            if hdr:
                page_md_parts[pno] = [f"## Page {pno}\n[Page Header: {hdr}]"]
            else:
                page_md_parts[pno] = [f"## Page {pno}"]

        if btype == "discarded":
            continue
        elif btype == "table":
            html = blk.get("table_body") or ""
            rows = _parse_html_table(html)
            if rows:
                hdr = page_header_map.get(pno, "")
                near_txt = last_text_by_page.get(pno, "")
                ctx = " | ".join(x for x in (hdr, near_txt) if x)[:240]
                tables_out.append({
                    "table_index": 0,
                    "page": pno,
                    "page_header": hdr,
                    "section_context": ctx,
                    "row_count": len(rows),
                    "col_count": max(len(r) for r in rows),
                    "headers": rows[0],
                    "rows": rows,
                    "extraction_strategy": "rapiddoc_html",
                })
                page_md_parts[pno].append(html)
        else:
            txt = _clean_text_quality(" ".join(str(blk.get("text") or "").split()))
            if txt:
                last_text_by_page[pno] = txt[:160]
                page_md_parts[pno].append(txt)

    page_md = {pno: "\n\n".join(parts) for pno, parts in page_md_parts.items()}
    return page_md, tables_out, page_header_map


_COLLAPSED_DATE_RE = re.compile(
    r"\b(?:\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4}|\d{4}[/\-.]\d{1,2}[/\-.]\d{1,2}|\d{1,2}[-\s](?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*[-\s]\d{2,4})\b",
    re.I,
)
_COLLAPSED_AMT_RE = re.compile(r"(?<![A-Za-z0-9])\d{1,3}(?:[,\.]\d{2,3})*\.\d{2}(?![A-Za-z0-9])")


_ALPHA_WORD_RE = re.compile(r"[A-Za-z]{3,}")


def _table_has_collapsed_rows(rows: list[list[str]]) -> bool:
    """Universal detector for SLANet/HTML borderless-table row collapse:
    inspects compact numeric/date cells (excluding long prose/narration cells with >=4 alpha words)
    and returns True when either:
      (a) any compact cell packs >=3 stacked dates or >=3 stacked monetary amounts, OR
      (b) >=25% of rows (and at least 2 rows) pack >=2 stacked monetary amounts in a compact cell."""
    if not rows:
        return False
    multi_amt_rows = 0
    for r in rows:
        row_has_multi_amt = False
        for cell in r:
            s = str(cell or "").strip()
            if len(s) < 10:
                continue
            # Skip wide prose/narration cells so multi-amount descriptions never false-trigger
            if len(_ALPHA_WORD_RE.findall(s)) >= 4:
                continue
            n_dates = len(_COLLAPSED_DATE_RE.findall(s))
            n_amts = len(_COLLAPSED_AMT_RE.findall(s))
            if n_dates >= 3 or n_amts >= 3:
                return True
            if n_amts >= 2:
                row_has_multi_amt = True
        if row_has_multi_amt:
            multi_amt_rows += 1
    return multi_amt_rows >= 2 and (multi_amt_rows / max(len(rows), 1)) >= 0.25


def _reconstruct_table_from_rapidocr_boxes(
    boxes: Any,
    txts: Any,
    scores: Any,
) -> list[list[str]]:
    """Universal geometry-only table-row reconstructor from RapidOCR bounding boxes
    (per OCRmyPDF rapidocr_ocr baseline-slope deskew + Y-band clustering and
    TableVision vertical X-projection column comb discovery). Zero bank/template rules."""
    import statistics
    import numpy as np

    if boxes is None or txts is None:
        return []
    items: list[dict[str, Any]] = []
    slopes: list[float] = []
    sc_list = list(scores) if scores is not None else [1.0] * len(txts)
    for b, t, s in zip(boxes, txts, sc_list):
        txt = _clean_text_quality(str(t or "").strip())
        if not txt:
            continue
        xs = [float(p[0]) for p in b]
        ys = [float(p[1]) for p in b]
        x0, x1 = min(xs), max(xs)
        y0, y1 = min(ys), max(ys)
        w = max(x1 - x0, 1.0)
        h = max(y1 - y0, 1.0)
        if w > 3.0 * h and len(b) == 4:
            dx = float(b[1][0]) - float(b[0][0])
            dy = float(b[1][1]) - float(b[0][1])
            if abs(dx) > 40.0 and abs(dy / dx) < 0.15:
                slopes.append(dy / dx)
        items.append({
            "x0": x0,
            "x1": x1,
            "xm": (x0 + x1) / 2.0,
            "y0": y0,
            "y1": y1,
            "ym": (y0 + y1) / 2.0,
            "h": h,
            "w": w,
            "t": txt,
            "s": float(s),
        })
    if len(items) < 6:
        return []

    slope = statistics.median(slopes) if len(slopes) >= 5 else 0.0
    for it in items:
        it["yd"] = it["ym"] - slope * it["xm"]

    med_h = statistics.median(it["h"] for it in items)
    items.sort(key=lambda it: (it["yd"], it["x0"]))
    lines: list[list[dict[str, Any]]] = []
    for it in items:
        best_band = None
        best_dy = 1e9
        for band in lines[-3:]:
            b_yd = statistics.mean(x["yd"] for x in band)
            dy = abs(it["yd"] - b_yd)
            horiz_overlap = any(
                min(it["x1"], x["x1"]) - max(it["x0"], x["x0"]) > 0.3 * min(it["w"], x["w"])
                for x in band
            )
            if not horiz_overlap and dy <= 0.65 * med_h and dy < best_dy:
                best_dy = dy
                best_band = band
        if best_band is not None:
            best_band.append(it)
        else:
            lines.append([it])
    for band in lines:
        band.sort(key=lambda it: it["x0"])

    def _has_amt(txt: str) -> bool:
        return bool(_COLLAPSED_AMT_RE.search(txt))

    def _has_dt(txt: str) -> bool:
        return bool(_COLLAPSED_DATE_RE.search(txt) or re.search(r"\b\d{2}/\d{4}\b", txt))

    def _is_anchor_line(band: list[dict[str, Any]]) -> bool:
        if len(band) < 3:
            return False
        has_num = any(_has_amt(x["t"]) for x in band)
        has_dt = any(_has_dt(x["t"]) for x in band)
        return has_num or (has_dt and len(band) >= 3)

    anchor_indices = [idx for idx, b in enumerate(lines) if _is_anchor_line(b)]
    if len(anchor_indices) < 3:
        return []
    t_start, t_end = anchor_indices[0], anchor_indices[-1]
    if t_start > 0 and len(lines[t_start - 1]) >= 3:
        gap = lines[t_start][0]["yd"] - lines[t_start - 1][0]["yd"]
        if gap < 3.0 * med_h:
            t_start -= 1
    table_lines = lines[t_start : t_end + 1]

    max_x = int(max(c["x1"] for b in table_lines for c in b)) + 10
    hist = np.zeros(max_x, dtype=np.int32)
    n_anchors = len(anchor_indices)
    for idx in anchor_indices:
        for cell in lines[idx]:
            lo = max(0, int(cell["x0"]) + 2)
            hi = min(max_x, int(cell["x1"]) - 2)
            if hi > lo:
                hist[lo:hi] += 1

    def _cols_from_hist(thresh: int) -> list[tuple[int, int]]:
        out: list[tuple[int, int]] = []
        in_c = False
        st = 0
        for x in range(max_x):
            if hist[x] >= thresh and not in_c:
                in_c = True
                st = x
            elif hist[x] < thresh and in_c:
                in_c = False
                if x - st >= 10:
                    out.append((st, x))
        if in_c and max_x - st >= 10:
            out.append((st, max_x))
        return out

    col_spans = _cols_from_hist(1)
    if len(col_spans) < 4 and n_anchors >= 4:
        c2 = _cols_from_hist(2)
        if len(c2) > len(col_spans):
            col_spans = c2
    if len(col_spans) < 3:
        return []

    def _assign_col(cell: dict[str, Any]) -> int:
        cm = cell["xm"]
        best_c, best_ov = 0, -1.0
        for ci, (cx0, cx1) in enumerate(col_spans):
            ov = min(cell["x1"], cx1) - max(cell["x0"], cx0)
            if ov > best_ov:
                best_ov = ov
                best_c = ci
        if best_ov > 0:
            return best_c
        return min(range(len(col_spans)), key=lambda ci: abs(cm - (col_spans[ci][0] + col_spans[ci][1]) / 2.0))

    raw_rows: list[tuple[bool, list[str]]] = []
    anchor_set = set(anchor_indices)
    for rel_i, band in enumerate(table_lines):
        abs_i = t_start + rel_i
        is_anc = abs_i in anchor_set
        grid_row = [""] * len(col_spans)
        for cell in band:
            ci = _assign_col(cell)
            grid_row[ci] = (grid_row[ci] + " " + cell["t"]).strip() if grid_row[ci] else cell["t"]
        if is_anc or not raw_rows:
            raw_rows.append((is_anc, grid_row))
        else:
            prev_row = raw_rows[-1][1]
            for ci, val in enumerate(grid_row):
                if val:
                    prev_row[ci] = (prev_row[ci] + " " + val).strip() if prev_row[ci] else val

    # Universal residual-curl repair: if an anchor row has date/text ONLY (zero amounts in numeric tail)
    # and the immediately following row has amounts ONLY (zero leading date), merge them into one row.
    merged_rows: list[list[str]] = []
    idx_r = 0
    while idx_r < len(raw_rows):
        cur = list(raw_rows[idx_r][1])
        cur_has_amt = any(_has_amt(c) for c in cur[1:])
        cur_has_dt = _has_dt(cur[0]) or (len(cur) > 1 and _has_dt(cur[1]))
        if idx_r + 1 < len(raw_rows) and cur_has_dt and not cur_has_amt:
            nxt = raw_rows[idx_r + 1][1]
            nxt_has_amt = any(_has_amt(c) for c in nxt[1:])
            nxt_has_dt = _has_dt(nxt[0])
            if nxt_has_amt and not nxt_has_dt:
                for ci, val in enumerate(nxt):
                    if val:
                        cur[ci] = (cur[ci] + " " + val).strip() if cur[ci] else val
                merged_rows.append(cur)
                idx_r += 2
                continue
        merged_rows.append(cur)
        idx_r += 1

    return merged_rows


def _run_rapidocr_on_bgr(bgr, lang: str) -> tuple[str, float | None, list[str]]:
    """Run RapidOCR on a BGR image with thread cap and faint-text threshold 0.3."""
    from rapidocr import LangRec, RapidOCR

    warnings: list[str] = []
    params: dict[str, Any] = {
        "Global.text_score": 0.3,
        "EngineConfig.onnxruntime.intra_op_num_threads": _MAX_THREADS,
        "EngineConfig.onnxruntime.inter_op_num_threads": 1,
    }
    if lang == "ta":
        params["Rec.lang_type"] = LangRec.TA
    elif lang == "en":
        params["Rec.lang_type"] = LangRec.EN
    elif lang == "ch":
        params["Rec.lang_type"] = LangRec.CH

    try:
        engine = RapidOCR(params=params)
        res = engine(bgr)
    except Exception as exc:
        # Offline fallback if language-specific model weights aren't cached
        warnings.append(f"RapidOCR lang={lang} unavailable offline ({type(exc).__name__}); fell back to default model.")
        fallback_params = {
            "Global.text_score": 0.3,
            "EngineConfig.onnxruntime.intra_op_num_threads": _MAX_THREADS,
            "EngineConfig.onnxruntime.inter_op_num_threads": 1,
        }
        engine = RapidOCR(params=fallback_params)
        res = engine(bgr)

    txts = getattr(res, "txts", None) or []
    scores = getattr(res, "scores", None) or []
    lines = [_clean_text_quality(str(t).strip()) for t in txts if str(t).strip()]
    avg_conf = round(sum(float(s) for s in scores) / len(scores), 4) if scores else None
    return "\n".join(lines), avg_conf, warnings


def _extract_tamil_ocr_pages(
    pdf_path: Path,
    page_numbers: list[int],
    password: str | None,
) -> tuple[dict[int, str], dict[int, str], dict[int, float | None], dict[int, list[str]]]:
    """OCR Tamil / legacy-Tamil-font pages using RapidOCR LangRec.TA (or Tesseract tam if available)."""
    import cv2
    import numpy as np
    import pymupdf

    page_md: dict[int, str] = {}
    page_headers: dict[int, str] = {}
    page_confs: dict[int, float | None] = {}
    page_warnings: dict[int, list[str]] = {}

    doc = pymupdf.open(str(pdf_path))
    if doc.is_encrypted:
        doc.authenticate(password or "")
    try:
        for pno in page_numbers:
            page = doc[pno - 1]
            max_pt = max(float(page.rect.width), float(page.rect.height), 1.0)
            scale = min(220.0 / 72.0, 2800.0 / max_pt)
            pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
            rgb = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
            bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
            rot = _detect_orientation_degrees(bgr)
            if rot:
                bgr = _rotate_bgr(bgr, rot)
            txt, conf, warns = _run_rapidocr_on_bgr(bgr, lang="ta")
            lines = [l.strip() for l in txt.splitlines() if l.strip()]
            hdr = " | ".join(lines[:3])[:220]
            page_headers[pno] = hdr
            page_md[pno] = f"## Page {pno}\n\n{txt}"
            page_confs[pno] = conf
            page_warnings[pno] = warns
    finally:
        doc.close()
        gc.collect()

    return page_md, page_headers, page_confs, page_warnings


def _contiguous_ranges(pages: list[int]) -> list[list[int]]:
    if not pages:
        return []
    sp = sorted(set(pages))
    ranges: list[list[int]] = [[sp[0]]]
    for p in sp[1:]:
        if p == ranges[-1][-1] + 1:
            ranges[-1].append(p)
        else:
            ranges.append([p])
    return ranges


def _extract_scanned_rapiddoc_pages(
    pdf_path: Path,
    page_numbers: list[int],
    password: str | None,
    out_dir: Path,
    unwarp_mode: str,
    lang: str,
    total_pdf_pages: int,
) -> tuple[dict[int, str], list[dict[str, Any]], dict[int, str], dict[int, float | None], int, dict[int, int]]:
    """Run RapidDoc (with smart UVDoc + auto-orientation + confidence extraction) on selected scanned pages."""
    raw_dir = out_dir / "rapiddoc_raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    log_path = out_dir / "extract.log"

    all_page_md: dict[int, str] = {}
    all_tables: list[dict[str, Any]] = []
    all_headers: dict[int, str] = {}
    all_confs: dict[int, float | None] = {}
    total_uvdoc_pages = 0
    all_rotated: dict[int, int] = {}

    eff_lang = "ch" if lang == "ch" else "en"
    ranges = _contiguous_ranges(page_numbers)

    for r_idx, rng in enumerate(ranges):
        with tempfile.TemporaryDirectory(prefix="scan_prep_") as tmp_dir:
            prep_pdf = Path(tmp_dir) / f"{pdf_path.stem}_r{r_idx}.pdf"
            wrote_prep, uv_cnt, rot_map = _preprocess_scanned_range_to_pdf(
                pdf_path=pdf_path,
                page_numbers=rng,
                password=password,
                out_pdf_path=prep_pdf,
                unwarp_mode=unwarp_mode,
                batch_size=16,
            )
            total_uvdoc_pages += uv_cnt
            all_rotated.update(rot_map)

            if wrote_prep:
                target_pdf = prep_pdf
                start_id = 0
                end_id = len(rng) - 1
                page_map = {i: pno for i, pno in enumerate(rng)}
            else:
                target_pdf = pdf_path
                start_id = rng[0] - 1
                end_id = rng[-1] - 1
                page_map = {pno - 1: pno for pno in rng}

            range_raw_dir = raw_dir / f"range_{r_idx}"
            range_raw_dir.mkdir(parents=True, exist_ok=True)

            sys.stdout.flush()
            sys.stderr.flush()
            saved_out = os.dup(1)
            saved_err = os.dup(2)
            try:
                with log_path.open("ab") as lf:
                    os.dup2(lf.fileno(), 1)
                    os.dup2(lf.fileno(), 2)
                    from rapid_doc_rust import RapidDoc

                    # Instantiate RapidDoc ONCE per range (loads ONNX models once) and invoke
                    # per page via the official start_page_id/end_page_id API so cross-page
                    # table merging never collapses pages 5-11 onto page 4 and every page keeps
                    # its own exact table rows, OCR text, and page citation (FR-6 / FR-7).
                    engine = RapidDoc(
                        formula_enable=False,
                        lang=eff_lang,
                        pdf_pages_batch=1,
                    )
                    per_page_results = []
                    for local_pid in range(start_id, end_id + 1):
                        real_pno = page_map.get(local_pid, local_pid + 1)
                        p_raw_dir = range_raw_dir / f"p{real_pno}"
                        p_raw_dir.mkdir(parents=True, exist_ok=True)
                        p_res = engine(
                            str(target_pdf),
                            output_dir=str(p_raw_dir),
                            start_page_id=local_pid,
                            end_page_id=local_pid,
                            f_dump_content_list=True,
                            f_dump_middle_json=True,
                        )
                        per_page_results.append((local_pid, real_pno, p_raw_dir, p_res))
            except Exception:
                os.dup2(saved_out, 1)
                os.dup2(saved_err, 2)
                os.close(saved_out)
                os.close(saved_err)
                if log_path.exists():
                    tail = "\n".join(log_path.read_text(errors="ignore").splitlines()[-25:])
                    print(f"RapidDoc log tail:\n{tail}", file=sys.stderr)
                raise
            else:
                os.dup2(saved_out, 1)
                os.dup2(saved_err, 2)
                os.close(saved_out)
                os.close(saved_err)

            grid_ocr_engine = None
            target_pdf_doc = None
            try:
                for local_pid, real_pno, p_raw_dir, p_res in per_page_results:
                    single_page_map = {0: real_pno, local_pid: real_pno}
                    item = p_res[0] if isinstance(p_res, list) else p_res
                    content_list = getattr(item, "content_list_json", None)
                    if not content_list:
                        cfiles = sorted(p_raw_dir.rglob("*_content_list.json"))
                        if cfiles:
                            content_list = json.loads(cfiles[0].read_text(encoding="utf-8"))

                    middle_json = getattr(item, "middle_json", None)
                    if not middle_json:
                        mfiles = sorted(p_raw_dir.rglob("*_middle.json"))
                        if mfiles:
                            middle_json = json.loads(mfiles[0].read_text(encoding="utf-8"))

                    if middle_json:
                        confs = _extract_confidences_from_middle_json(middle_json, single_page_map)
                        all_confs.update(confs)

                    page_tbls: list[dict[str, Any]] = []
                    if content_list:
                        pmd, tbls, phdrs = _build_from_content_list(content_list, page_map=single_page_map)
                        all_page_md.update(pmd)
                        page_tbls.extend(tbls)
                        all_headers.update(phdrs)
                    else:
                        md = getattr(item, "markdown", None)
                        if callable(md):
                            md = md()
                        md = _clean_text_quality(md or "")
                        all_page_md[real_pno] = f"## Page {real_pno}\n\n{md}"
                        for m in re.finditer(r"<table\b.*?</table>", md, flags=re.S | re.I):
                            rows = _parse_html_table(m.group(0))
                            if rows:
                                page_tbls.append({
                                    "table_index": 0,
                                    "page": real_pno,
                                    "page_header": "",
                                    "section_context": "",
                                    "row_count": len(rows),
                                    "col_count": max(len(r) for r in rows),
                                    "headers": rows[0],
                                    "rows": rows,
                                    "extraction_strategy": "rapiddoc_md_fallback",
                                })

                    # Universal borderless/collapsed table recovery (OCRmyPDF + TableVision box geometry):
                    # Trigger ONLY when RapidDoc collapsed rows into multi-date/multi-amount cells OR missed
                    # a multi-column numeric table on this scanned page.
                    has_collapsed = any(_table_has_collapsed_rows(t.get("rows") or []) for t in page_tbls)
                    has_solid_multi_row_tbl = any(
                        (not _table_has_collapsed_rows(t.get("rows") or []))
                        and int(t.get("row_count") or 0) >= 4
                        and int(t.get("col_count") or 0) >= 3
                        for t in page_tbls
                    )
                    if has_collapsed or not has_solid_multi_row_tbl:
                        try:
                            import cv2
                            import numpy as np
                            import pymupdf
                            from rapidocr import RapidOCR

                            if target_pdf_doc is None:
                                target_pdf_doc = pymupdf.open(str(target_pdf))
                            if grid_ocr_engine is None:
                                grid_ocr_engine = RapidOCR(params={
                                    "Global.text_score": 0.3,
                                    "EngineConfig.onnxruntime.intra_op_num_threads": _MAX_THREADS,
                                    "EngineConfig.onnxruntime.inter_op_num_threads": 1,
                                })
                            pg_obj = target_pdf_doc[local_pid]
                            max_pt = max(float(pg_obj.rect.width), float(pg_obj.rect.height), 1.0)
                            sc = min(200.0 / 72.0, 2600.0 / max_pt)
                            pix = pg_obj.get_pixmap(matrix=pymupdf.Matrix(sc, sc), alpha=False)
                            rgb = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
                            bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
                            g_res = grid_ocr_engine(bgr)
                            grid_rows = _reconstruct_table_from_rapidocr_boxes(
                                getattr(g_res, "boxes", None),
                                getattr(g_res, "txts", None),
                                getattr(g_res, "scores", None),
                            )
                            if len(grid_rows) >= 3 and max(len(r) for r in grid_rows) >= 3:
                                collapsed_tbls = [t for t in page_tbls if _table_has_collapsed_rows(t.get("rows") or [])]
                                orig_max_rows = max((int(t.get("row_count") or 0) for t in collapsed_tbls), default=0)
                                orig_max_cols = max((int(t.get("col_count") or 0) for t in collapsed_tbls), default=0)
                                grid_cols = max(len(r) for r in grid_rows)
                                # Monotonic quality gate: only replace collapsed SLANet tables when RapidOCR box-grid
                                # strictly recovers MORE uncollapsed rows AND does not degrade column separation
                                # on an already-multi-row table (e.g. losing separate Debit/Credit columns).
                                improves_collapsed = (
                                    has_collapsed
                                    and len(grid_rows) >= max(orig_max_rows + 3, int(orig_max_rows * 1.25))
                                    and (not _table_has_collapsed_rows(grid_rows))
                                    and not (orig_max_rows >= 10 and grid_cols < orig_max_cols)
                                )
                                fills_missing_table = (not has_solid_multi_row_tbl) and (not has_collapsed)
                                if improves_collapsed or fills_missing_table:
                                    hdr_ctx = all_headers.get(real_pno, "")
                                    sec_ctx = next(
                                        (t.get("section_context") for t in collapsed_tbls if t.get("section_context")),
                                        hdr_ctx,
                                    )
                                    # Replace collapsed tables on this page; keep non-collapsed tables (e.g. summary boxes)
                                    kept = [t for t in page_tbls if not _table_has_collapsed_rows(t.get("rows") or [])]
                                    kept.append({
                                        "table_index": 0,
                                        "page": real_pno,
                                        "page_header": hdr_ctx,
                                        "section_context": sec_ctx or hdr_ctx,
                                        "row_count": len(grid_rows),
                                        "col_count": grid_cols,
                                        "headers": grid_rows[0],
                                        "rows": grid_rows,
                                        "extraction_strategy": "rapidocr_box_grid",
                                    })
                                    page_tbls = kept
                        except Exception:
                            pass

                    all_tables.extend(page_tbls)
            finally:
                if target_pdf_doc is not None:
                    try:
                        target_pdf_doc.close()
                    except Exception:
                        pass
        gc.collect()

    return all_page_md, all_tables, all_headers, all_confs, total_uvdoc_pages, all_rotated


# ---------------------------------------------------------------------------
# Standalone Image Extraction
# ---------------------------------------------------------------------------
def _extract_standalone_image(
    img_path: Path,
    out_dir: Path,
    unwarp_mode: str,
    lang: str,
) -> tuple[str, list[dict[str, Any]], dict[int, str], dict[str, Any]]:
    import cv2
    import pymupdf
    from PIL import Image

    bgr = cv2.imread(str(img_path))
    if bgr is None:
        raise RuntimeError(f"Could not read image file: {img_path}")
    bgr = _cap_image_dimensions(bgr, max_dim=3000)

    rot = _detect_orientation_degrees(bgr)
    if rot:
        bgr = _rotate_bgr(bgr, rot)

    eff_lang = "en" if lang == "auto" else lang
    tables_out: list[dict[str, Any]] = []
    warnings: list[str] = []

    # Run RapidOCR for exact line confidence scores & Tamil support
    ocr_text, ocr_conf, ocr_warns = _run_rapidocr_on_bgr(bgr, lang=eff_lang)
    warnings.extend(ocr_warns)

    # Also attempt RapidDoc on a 1-page PDF wrapper when non-Tamil so structured tables are captured
    md_text = f"## Page 1\n\n{ocr_text}"
    page_headers: dict[int, str] = {1: " | ".join([l.strip() for l in ocr_text.splitlines() if l.strip()][:3])[:220]}
    if eff_lang != "ta":
        with tempfile.TemporaryDirectory(prefix="img_pdf_") as tmp_dir:
            tmp_pdf = Path(tmp_dir) / f"{img_path.stem}.pdf"
            tmp_png = Path(tmp_dir) / "page.png"
            rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
            pil_img = Image.fromarray(rgb)
            pil_img.save(str(tmp_png), "PNG")
            doc = pymupdf.open()
            p = doc.new_page(width=pil_img.width * 72.0 / 200.0, height=pil_img.height * 72.0 / 200.0)
            p.insert_image(p.rect, filename=str(tmp_png))
            doc.save(str(tmp_pdf))
            doc.close()
            try:
                pmd, tbls, phdrs, confs, _, _ = _extract_scanned_rapiddoc_pages(
                    pdf_path=tmp_pdf,
                    page_numbers=[1],
                    password=None,
                    out_dir=out_dir,
                    unwarp_mode=unwarp_mode,
                    lang=eff_lang,
                    total_pdf_pages=1,
                )
                if tbls:
                    tables_out = tbls
                    _stitch_multipage_tables(tables_out)
                if pmd.get(1) and len(pmd[1]) >= len(md_text) * 0.7:
                    md_text = pmd[1]
                if phdrs.get(1):
                    page_headers[1] = phdrs[1]
                if ocr_conf is None and confs.get(1) is not None:
                    ocr_conf = confs[1]
            except Exception as exc:
                warnings.append(f"RapidDoc layout pass skipped ({type(exc).__name__}); used RapidOCR text.")

    low_conf = (ocr_conf is not None and ocr_conf < 0.70)
    if low_conf:
        warnings.append(f"Low OCR confidence ({ocr_conf:.2f} < 0.70); verify critical values visually.")

    metadata = {
        "source_file": str(img_path),
        "source_type": "image",
        "mode": f"image_ocr_{eff_lang}",
        "num_pages": 1,
        "password_status": "none",
        "lang": eff_lang,
        "page_stats": [{
            "page": 1,
            "mode": "ocr",
            "reason": "standalone_image",
            "confidence": ocr_conf,
            "low_confidence": low_conf,
            "rotated_degrees": rot,
            "legacy_tamil_font": False,
            "warnings": warnings,
        }],
        "hidden_content": {
            "forms": [],
            "annotations": [],
            "embedded_files": [],
            "sigflags": 0,
        },
    }
    return md_text, tables_out, page_headers, metadata


# ---------------------------------------------------------------------------
# Main CLI
# ---------------------------------------------------------------------------
def _format_hidden_content_md(hidden: dict[str, Any]) -> str:
    parts: list[str] = []
    forms = hidden.get("forms") or []
    annots = hidden.get("annotations") or []
    emb = hidden.get("embedded_files") or []
    sigflags = hidden.get("sigflags") or 0

    if not (forms or annots or emb or sigflags):
        return ""

    parts.append("## Hidden PDF Content")
    if sigflags:
        parts.append(f"- Digital Signature Flags: `{sigflags}` (document contains signature metadata)")
    if forms:
        parts.append("### AcroForm Fields")
        for f in forms[:200]:
            parts.append(f"- Page {f['page']} | `{f['field_name']}` ({f['field_type']}): {f['value']}")
    if annots:
        parts.append("### Annotations & Comments")
        for a in annots[:200]:
            title = f" ({a['title']})" if a.get("title") else ""
            parts.append(f"- Page {a['page']} | [{a['type']}{title}]: {a['content']}")
    if emb:
        parts.append("### Embedded Portfolio Files")
        for e in emb:
            parts.append(f"- `{e['name']}` ({e['size']} bytes) -> `{e['saved_path']}`")
    return "\n".join(parts)


def _build_pages_fts_db(
    out_dir: Path,
    page_md: dict[int, str],
    page_headers: dict[int, str],
    num_pages: int,
) -> Path | None:
    """
    Build an offline SQLite FTS5 full-document exact-token search index (`pages.db`)
    so any code, identifier, or phrase can be verified across all pages in milliseconds.
    Uses SQLite FTS5 default unicode61 tokenizer (exact whole-token lookup, not substring).
    """
    db_path = out_dir / "pages.db"
    if db_path.exists():
        try:
            db_path.unlink()
        except Exception:
            pass
    try:
        conn = sqlite3.connect(str(db_path))
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("CREATE TABLE pages (page INTEGER PRIMARY KEY, header TEXT, content TEXT)")
        has_fts5 = True
        try:
            conn.execute(
                "CREATE VIRTUAL TABLE pages_fts USING fts5("
                "page UNINDEXED, header, content, tokenize='unicode61')"
            )
        except sqlite3.OperationalError:
            has_fts5 = False

        rows = []
        for pno in range(1, num_pages + 1):
            hdr = page_headers.get(pno, "") or ""
            body = page_md.get(pno, "") or ""
            rows.append((pno, hdr, body))

        conn.executemany("INSERT INTO pages (page, header, content) VALUES (?, ?, ?)", rows)
        if has_fts5:
            conn.executemany("INSERT INTO pages_fts (page, header, content) VALUES (?, ?, ?)", rows)
        conn.commit()
        conn.close()
        return db_path if has_fts5 else None
    except Exception:
        return None


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Universal offline PDF & Image extractor (digital + scanned + mixed)."
    )
    parser.add_argument("input_path", help="Input PDF or image file")
    parser.add_argument("output_dir", nargs="?", default=None, help="Output directory (optional)")
    parser.add_argument("--password", default=None, help="Password for encrypted PDFs")
    parser.add_argument(
        "--unwarp",
        choices=("auto", "always", "never"),
        default="auto",
        help="UVDoc page unwarping mode for scanned pages (default: auto)",
    )
    parser.add_argument(
        "--lang",
        choices=("auto", "en", "ta", "ch"),
        default="auto",
        help="OCR language hint (default: auto -> en, switches to ta on Tamil/legacy Tamil fonts)",
    )
    parser.add_argument(
        "--no-ocr",
        action="store_true",
        help="Strict FR-6.2 gate: refuse to invoke OCR on any scanned page (digital pages only).",
    )
    args = parser.parse_args()

    in_path = Path(args.input_path).resolve()
    if not in_path.exists():
        print(f"Error: file not found: {in_path}", file=sys.stderr)
        sys.exit(1)

    if args.output_dir:
        out_dir = Path(args.output_dir).resolve()
    else:
        default_name = f"{in_path.stem}_extracted"
        if os.access(Path.cwd(), os.W_OK):
            out_dir = Path.cwd() / default_name
        elif (Path.cwd() / "work").is_dir() and os.access(Path.cwd() / "work", os.W_OK):
            out_dir = Path.cwd() / "work" / default_name
        else:
            out_dir = Path(tempfile.gettempdir()) / default_name
    out_dir.mkdir(parents=True, exist_ok=True)

    toc_entries: list[dict[str, Any]] = []
    if in_path.suffix.lower() in IMAGE_EXTS:
        md, tables, page_headers, metadata = _extract_standalone_image(
            img_path=in_path,
            out_dir=out_dir,
            unwarp_mode=args.unwarp,
            lang=args.lang,
        )
        num_pages = 1
        mode = metadata["mode"]
        page_md = {1: md}
    else:
        inspect_res = _inspect_pdf_pages_and_hidden(in_path, args.password, out_dir)
        if inspect_res.get("password_required"):
            meta_err = {
                "source_file": str(in_path),
                "source_type": "pdf",
                "password_required": True,
                "password_status": "password_required",
                "error": "PDF is encrypted and requires a user password (--password).",
            }
            (out_dir / "metadata.json").write_text(json.dumps(meta_err, indent=2), encoding="utf-8")
            print(f"PDF: {in_path.name} | STATUS=PASSWORD_REQUIRED (provide --password <pw>)", file=sys.stderr)
            sys.exit(3)

        num_pages = int(inspect_res["num_pages"])
        used_password = inspect_res.get("used_password")
        classifications = inspect_res["page_classifications"]
        hidden = inspect_res["hidden_content"]
        toc_entries = inspect_res.get("toc") or []

        digital_pages = [c["page"] for c in classifications if c["route"] == "digital"]
        tamil_ocr_pages = [
            c["page"]
            for c in classifications
            if c["route"] == "ocr" and (c["legacy_tamil_font"] or args.lang == "ta")
        ]
        rapiddoc_ocr_pages = [
            c["page"]
            for c in classifications
            if c["route"] == "ocr" and c["page"] not in set(tamil_ocr_pages)
        ]

        page_md: dict[int, str] = {}
        page_headers: dict[int, str] = {}
        all_tables: list[dict[str, Any]] = []
        ocr_confs: dict[int, float | None] = {}
        extra_warnings: dict[int, list[str]] = {}
        uvdoc_pages = 0
        rotated_pages: dict[int, int] = {}

        if digital_pages:
            d_md, d_hdrs, d_tbls = _extract_digital_pages(in_path, digital_pages, used_password)
            page_md.update(d_md)
            page_headers.update(d_hdrs)
            all_tables.extend(d_tbls)

        skipped_ocr_pages: list[int] = []
        if args.no_ocr and (rapiddoc_ocr_pages or tamil_ocr_pages):
            skipped_ocr_pages = sorted(set(rapiddoc_ocr_pages + tamil_ocr_pages))
            for pno in skipped_ocr_pages:
                page_md[pno] = "[OCR_BLOCKED_PENDING_IO_CONFIRMATION]"
                extra_warnings.setdefault(pno, []).append("Scanned page skipped because --no-ocr is active (FR-6.2)")
            rapiddoc_ocr_pages = []
            tamil_ocr_pages = []

        if rapiddoc_ocr_pages:
            eff_lang = "ch" if args.lang == "ch" else "en"
            s_md, s_tbls, s_hdrs, s_confs, uvdoc_pages, rotated_pages = _extract_scanned_rapiddoc_pages(
                pdf_path=in_path,
                page_numbers=rapiddoc_ocr_pages,
                password=used_password,
                out_dir=out_dir,
                unwarp_mode=args.unwarp,
                lang=eff_lang,
                total_pdf_pages=num_pages,
            )
            page_md.update(s_md)
            page_headers.update(s_hdrs)
            all_tables.extend(s_tbls)
            ocr_confs.update(s_confs)

        if tamil_ocr_pages:
            t_md, t_hdrs, t_confs, t_warns = _extract_tamil_ocr_pages(in_path, tamil_ocr_pages, used_password)
            page_md.update(t_md)
            page_headers.update(t_hdrs)
            ocr_confs.update(t_confs)
            for pno, wl in t_warns.items():
                extra_warnings.setdefault(pno, []).extend(wl)

        # Stitch multi-page tables & assign sequential table_index
        for orig_i, t in enumerate(all_tables):
            t["_orig_order"] = orig_i
        _stitch_multipage_tables(all_tables)
        tables = all_tables

        # Combine markdown in strict page order + hidden content section
        md_chunks = [page_md.get(pno, f"## Page {pno}") for pno in range(1, num_pages + 1)]
        hidden_md = _format_hidden_content_md(hidden)
        if hidden_md:
            md_chunks.append(hidden_md)
        md = "\n\n".join(md_chunks)

        # Determine overall mode string
        has_dig = bool(digital_pages)
        has_ocr = bool(rapiddoc_ocr_pages or tamil_ocr_pages)
        if has_dig and has_ocr:
            mode = "mixed_digital_ocr"
        elif has_dig:
            mode = "digital"
        else:
            mode = "scanned_uvdoc_rapiddoc" if uvdoc_pages > 0 else "scanned_rapiddoc"

        page_stats = []
        for c in classifications:
            pno = c["page"]
            conf = ocr_confs.get(pno)
            warns = list(c["warnings"]) + extra_warnings.get(pno, [])
            low_conf = (conf is not None and conf < 0.70)
            if low_conf:
                warns.append(f"Low OCR confidence ({conf:.2f} < 0.70).")
            page_stats.append({
                "page": pno,
                "mode": c["route"],
                "reason": c["reason"],
                "confidence": conf,
                "low_confidence": low_conf,
                "rotated_degrees": rotated_pages.get(pno, c["rotation"]),
                "legacy_tamil_font": c["legacy_tamil_font"],
                "warnings": warns,
            })

        metadata = {
            "source_file": str(in_path),
            "source_type": "pdf",
            "mode": mode,
            "num_pages": num_pages,
            "digital_pages": len(digital_pages),
            "ocr_pages": len(rapiddoc_ocr_pages) + len(tamil_ocr_pages),
            "skipped_ocr_pages": skipped_ocr_pages,
            "uvdoc_unwarped_pages": uvdoc_pages,
            "password_status": inspect_res["password_status"],
            "lang": args.lang,
            "toc": toc_entries,
            "page_stats": page_stats,
            "hidden_content": hidden,
        }

    # Build full-document SQLite FTS5 exact-token search index (`pages.db`)
    pages_db_path = _build_pages_fts_db(out_dir, page_md, page_headers, num_pages)

    # Pre-compute full table schema groups for metadata.json and compact stdout summary
    schema_groups: dict[tuple, list[dict]] = {}
    for t in tables:
        sig = (t["col_count"], tuple(c.strip() for c in t["headers"][:12]))
        schema_groups.setdefault(sig, []).append(t)
    metadata["table_schema_groups"] = [
        {
            "group_index": gi,
            "table_count": len(grp),
            "pages": [x["page"] for x in grp],
            "total_rows": sum(x["row_count"] for x in grp),
            "cols": sig[0],
            "headers": grp[0]["headers"],
            "sections": [
                {"table_index": x["table_index"], "page": x["page"], "section_context": x.get("section_context", "")}
                for x in grp[:30]
            ],
        }
        for gi, (sig, grp) in enumerate(schema_groups.items(), start=1)
    ]

    # Auto-render crisp upright page images for scanned/OCR PDFs (<= 20 pages)
    # so the agent can selectively cross-check Image + Extracted Text on blank/mismatched rows without extra steps.
    is_pdf = metadata.get("source_type") == "pdf"
    rendered_pages: list[dict] = []
    if is_pdf and metadata.get("ocr_pages", 0) > 0 and num_pages <= 20:
        try:
            script_dir_tmp = Path(__file__).resolve().parent
            if str(script_dir_tmp) not in sys.path:
                sys.path.insert(0, str(script_dir_tmp))
            from render_pages import render_pdf_pages
            rendered_pages = render_pdf_pages(
                in_path,
                out_dir / "pages",
                pages=list(range(1, num_pages + 1)),
                max_edge=1568,
                dpi=180,
                fmt="jpg",
                quality=92,
                password=inspect_res.get("used_password"),
            )
            metadata["rendered_pages"] = rendered_pages
        except Exception as exc:
            metadata["rendered_pages_error"] = str(exc)

    md_path = out_dir / "document.md"
    txt_path = out_dir / "extracted.txt"
    tables_path = out_dir / "tables.json"
    meta_path = out_dir / "metadata.json"

    md_path.write_text(md, encoding="utf-8")
    txt_path.write_text(md, encoding="utf-8")
    tables_path.write_text(json.dumps(tables, indent=2, ensure_ascii=False), encoding="utf-8")
    meta_path.write_text(json.dumps(metadata, indent=2, ensure_ascii=False), encoding="utf-8")

    summary_line = f"PDF: {in_path.name} | pages={num_pages} | mode={mode} | tables={len(tables)} | dir={out_dir}"
    print(summary_line)
    pages_img_note = f" | pages/ ({len(rendered_pages)} page images for visual cross-check)" if rendered_pages else ""
    print(f"Files: tables.json | document.md ({len(md)} chars) | metadata.json" + (" | pages.db (FTS5)" if pages_db_path is not None else "") + pages_img_note)

    # Surface any low-confidence or legacy-font warnings clearly
    low_pages = [ps["page"] for ps in metadata.get("page_stats", []) if ps.get("low_confidence")]
    if low_pages:
        print(f"WARNING: Low OCR confidence (<0.70) on pages {low_pages[:20]} — inspect metadata.json and verify critical numbers.")

    script_dir = Path(__file__).resolve().parent
    search_script = script_dir / "search_pdf.py"
    reconcile_script = script_dir / "reconcile_docs.py"
    verify_script = script_dir / "verify_ledger.py"
    inspect_script = script_dir / "inspect_tables.py"
    render_script = script_dir / "render_pages.py"
    helpers = []
    if search_script.exists():
        helpers.append(f"lookup: python3 {search_script} lookup {out_dir} <TOKEN...>")
    if reconcile_script.exists():
        helpers.append(f"reconcile: python3 {reconcile_script} --ref <ref_dir> --targets <dir1> <dir2>...")
    if inspect_script.exists():
        helpers.append(f"profile: python3 {inspect_script} {tables_path}")
    if verify_script.exists():
        helpers.append(f"ledger: python3 {verify_script} {tables_path}")
    if render_script.exists() and is_pdf:
        helpers.append(f"render: python3 {render_script} {in_path} {out_dir}/pages --pages <1,2>")
    if helpers:
        print("Tools: " + " | ".join(helpers))

    if toc_entries:
        print(f"\n--- BOOKMARKS / TOC ({len(toc_entries)} entries) ---")
        for item in toc_entries[:15]:
            indent = "  " * max(0, int(item["level"]) - 1)
            print(f"{indent}p.{item['page']:02d}: {item['title'][:90]}")
        if len(toc_entries) > 15:
            print(f"... ({len(toc_entries) - 15} more in metadata.json)")

    if page_headers:
        sorted_pages = sorted(page_headers)
        if len(sorted_pages) <= 10:
            print("\n--- PAGE HEADERS ---")
            for pno in sorted_pages:
                print(f"p.{pno:02d}: {page_headers[pno][:110]}")
        else:
            groups = []
            for pno in sorted_pages:
                h = page_headers[pno][:110]
                if groups and groups[-1][2] == h and groups[-1][1] == pno - 1:
                    groups[-1][1] = pno
                else:
                    groups.append([pno, pno, h])
            print(f"\n--- PAGE HEADERS ({len(sorted_pages)} pages; first {min(10, len(groups))} ranges) ---")
            for start_p, end_p, h in groups[:10]:
                rng = f"p.{start_p:02d}" if start_p == end_p else f"p.{start_p:02d}-{end_p:02d}"
                print(f"{rng}: {h}")
            if len(groups) > 10:
                print(f"... ({len(groups) - 10} more ranges; use search_pdf.py lookup or sections)")

    if tables:
        if len(tables) <= 15:
            print("\n--- TABLES INDEX ---")
            for t in tables:
                ctx = (t.get("table_heading") or t.get("section_context") or "")[:70]
                hdr = " | ".join(c for c in t["headers"] if c)[:95]
                first_row = " | ".join(c for c in t["rows"][1] if c)[:85] if len(t["rows"]) > 1 else ""
                last_row = " | ".join(c for c in t["rows"][-1] if c)[:85] if len(t["rows"]) > 1 else ""
                cont = f" [cont T{t['continues_table_index']}]" if t.get("continues_table_index") else ""
                print(f"T{t['table_index']:02d} (p.{t['page']:02d}, {t['row_count']}x{t['col_count']}){cont} | {ctx}")
                print(f"  hdr: {hdr}")
                if first_row:
                    print(f"  r1 : {first_row}")
                if last_row and last_row != first_row:
                    print(f"  end: {last_row}")
        else:
            MAX_GROUPS_PRINT = 10
            print(f"\n--- GROUPED TABLES SUMMARY ({len(tables)} tables, {len(schema_groups)} schemas; top {min(MAX_GROUPS_PRINT, len(schema_groups))}) ---")
            for g_idx, (sig, grp) in enumerate(list(schema_groups.items())[:MAX_GROUPS_PRINT], start=1):
                pages = [x["page"] for x in grp]
                tot_rows = sum(x["row_count"] for x in grp)
                sample = grp[0]
                hdr = " | ".join(c for c in sample["headers"] if c)[:100]
                print(f"G{g_idx}: {len(grp)} tables | p.{min(pages)}-{max(pages)} | rows={tot_rows} | cols={sig[0]} | hdr: {hdr}")
                if len(grp) <= 12:
                    sec_preview = "; ".join(
                        f"T{x['table_index']}(p.{x['page']}: {(x.get('table_heading') or x.get('section_context') or '')[:32]})"
                        for x in grp
                    )
                    print(f"  tables: {sec_preview}")
            if len(schema_groups) > MAX_GROUPS_PRINT:
                print(f"... ({len(schema_groups) - MAX_GROUPS_PRINT} more schemas in tables.json; use search_pdf.py sections/lookup)")

    # Repeat compact summary footer so piped `tail` commands still preserve pages/dir metadata.
    print(summary_line)


if __name__ == "__main__":
    main()
