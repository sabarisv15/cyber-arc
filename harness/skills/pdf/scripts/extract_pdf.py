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
  official PaddleOCR-VL-1.8 (109 languages incl. English + Tamil + tables + math) with Tier-3
  Vision LLM rescue and backend diagnostics in metadata.json. Fixed routing
  scores for generative models are not calibrated character confidences.
"""

from __future__ import annotations

import os

# Cap BLAS / OpenMP / ONNXRuntime CPU threads BEFORE importing numeric/ML libraries
# so OCR never starves concurrent local LLM inference and parallel workers never contend.
_MAX_THREADS = min(4, os.cpu_count() or 4)
os.environ.setdefault("OMP_THREAD_LIMIT", "1")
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
from urllib.error import HTTPError

# In the installed skills tree the runtime lives by extract_pdf.py; a flat
# offline deployment keeps all four files together.
_ocr_dir = Path(__file__).resolve().parent
if not (_ocr_dir / "ocr_runtime.py").is_file():
    _ocr_dir = _ocr_dir.parents[1] / "pdf" / "scripts"
if str(_ocr_dir) not in sys.path:
    sys.path.insert(0, str(_ocr_dir))
import ocr_runtime as _ocr


IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".webp"}

MATH_PDF_FONT_PREFIXES = (
    "cmmi",
    "cmsy",
    "cmex",
    "msam",
    "msbm",
    "lmmath",
    "stix",
    "cambriamath",
    "mtextra",
    "euclidmath",
    "mathjax",
    "txsy",
    "pxsy",
    "eufm",
    "eurm",
    "wasy",
)


def _has_math_pdf_font(fonts: list) -> list[str]:
    found: list[str] = []
    for f in fonts or []:
        fname = str(f[3] if len(f) > 3 else "").lower()
        base = fname.split("+", 1)[-1]
        if any(base.startswith(pfx) or pfx in base for pfx in MATH_PDF_FONT_PREFIXES):
            found.append(str(f[3] if len(f) > 3 else fname))
    return sorted(set(found))


def _ocr_worker_count(n_items: int) -> int:
    env_w = os.environ.get("CYBERARC_OCR_WORKERS", "").strip()
    if env_w.isdigit() and int(env_w) >= 1:
        return max(1, min(int(env_w), n_items))
    cpus = os.cpu_count() or 2
    default_w = max(1, min(6, cpus // 2 if cpus >= 4 else 1))
    return max(1, min(default_w, n_items))


def _vlm_fallback_ocr_bgr(bgr) -> tuple[str, float | None]:
    """Optional universal low-confidence Vision LLM fallback (e.g. local Muse Glimmer 1.5 Q8_0).

    Activates ONLY when CYBERARC_VLM_FALLBACK_URL is set and reachable.
    """
    vlm_url = os.environ.get("CYBERARC_VLM_FALLBACK_URL", "").strip()
    if not vlm_url:
        return "", None
    _ocr.event("muse", "attempt")
    try:
        import base64
        import cv2
        import urllib.request

        h, w = bgr.shape[:2]
        max_side = int(os.environ.get("CYBERARC_VLM_MAX_DIM", "2048") or "2048")
        send = bgr
        if max(w, h) > max_side:
            sc = max_side / float(max(w, h))
            send = cv2.resize(bgr, (max(1, int(w * sc)), max(1, int(h * sc))), interpolation=cv2.INTER_AREA)
        ok, buf = cv2.imencode(".png", send)
        if not ok:
            raise _ocr.InvalidResponse("image_encode_failed")
        b64 = base64.b64encode(buf.tobytes()).decode("ascii")

        model = os.environ.get("CYBERARC_VLM_FALLBACK_MODEL", "muse-glimmer-1.5").strip()
        api_key = os.environ.get("CYBERARC_VLM_FALLBACK_KEY", "arcnave-local").strip()
        timeout_s = float(os.environ.get("CYBERARC_VLM_TIMEOUT", "90") or "90")

        prompt = (
            "Transcribe every readable word, number, table, and equation on this document page faithfully "
            "in its exact original language (English, Tamil, or mixed) and natural reading order "
            "(top-to-bottom, column-by-column for multi-column pages). "
            "Use standard LaTeX ($...$ inline, $$...$$ display) for math equations. "
            "Format tables as clean HTML <table>...</table> (preserving merged colspan/rowspan cells and every row/value accurately) "
            "or Markdown tables. Omit repeated running page headers, footers, and standalone page numbers. "
            "Output ONLY the transcribed document content with no commentary, code fences, or preamble."
        )
        payload = {
            "model": model,
            "temperature": 0.0,
            "max_tokens": 3072,
            "frequency_penalty": 0.05,
            "reasoning_effort": "low",
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
                        {"type": "text", "text": prompt},
                    ],
                }
            ],
        }
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        content = _ocr.chat(vlm_url, payload, headers, timeout_s)
        content = _clean_text_quality(content)
        if content.startswith("```") and content.endswith("```"):
            inner_lines = content.splitlines()
            if len(inner_lines) >= 3:
                content = "\n".join(inner_lines[1:-1]).strip()
        if not content:
            raise _ocr.InvalidResponse("empty_cleaned_text")
        _ocr.event("muse", "success", chars=len(content))
        return content, 0.88
    except Exception as exc:
        _ocr.error("muse", exc)
        return "", None


# ---------------------------------------------------------------------------
# Tier-2 Primary GPU Engine: Official PaddleOCR 3.8.0 (`PaddleOCR-VL-1.8`)
# Supports persistent local HTTP microservice (CYBERARC_PADDLEOCRVL_SERVICE_URL)
# or direct in-process PaddleOCRVL(pipeline_version="v1.8"). Gracefully falls
# Sole default Tier-2 OCR engine (with optional Tier-3 Vision LLM rescue).
# ---------------------------------------------------------------------------
_PADDLE_IMG_DIV_RE = re.compile(r"<div[^>]*>\s*<img\b[^>]*>\s*</div>", re.I | re.S)
_PADDLE_IMG_TAG_RE = re.compile(r"<img\b[^>]*>", re.I)
_PADDLE_LOCAL_PIPE: Any = None


def _clean_paddle_vl_markdown(md: str) -> str:
    md = _PADDLE_IMG_DIV_RE.sub("", md or "")
    md = _PADDLE_IMG_TAG_RE.sub("", md)
    md = re.sub(r"\n{3,}", "\n\n", md)
    return _clean_text_quality(_literal_inline_typography(md)).strip()


def _literal_inline_typography(md: str) -> str:
    """Render isolated literal glyphs, not equations, display math or code."""
    def render(s):
        s = re.sub(r"(?<![\\$])\$[ \t]*(\d+)[ \t]*\^[ \t]*\{[ \t]*(st|nd|rd|th)[ \t]*\}[ \t]*\$(?!\$)", r"\1\2", s)
        s = re.sub(r"(?<=\d)[ \t]*\$[ \t]*\\pm[ \t]*\$[ \t]*(?=\d)", "±", s)
        return re.sub(r"(?<![\\$])\$[ \t]*(\d+)[ \t]*\\(?:t|d)?frac[ \t]*\{1\}[ \t]*\{2\}[ \t]*\$(?!\$)", r"\1½", s)
    pieces = re.split(r"(\$\$.*?\$\$|\\\[.*?\\\]|\x60+.*?\x60+)", md, flags=re.S)
    return "".join(s if i % 2 else render(s) for i, s in enumerate(pieces))


def _text_has_vlm_degeneration(txt: str) -> bool:
    """Universal VLM repetition / counting-loop / collapse guard across all scripts."""
    s = (txt or "").strip()
    if len(s) < 2:
        return True
    # Strip HTML table/layout tags (e.g. <td></td><td></td>) and decorative table/leader rules
    # (including TOC/form leader dots `......` / `……`) so structured layouts never false-trigger degeneration.
    s_no_tags = re.sub(r"<[^>]+>", " ", s)
    s_clean = re.sub(r"[|\-=_~*.\u2026\s]{6,}", " ", s_no_tags)
    if len(s_clean.strip()) < 2:
        return False
    # 1. Consecutive repeated 4+ char non-whitespace text phrases (classic autoregressive VLM loop)
    if re.search(r"([^\s|\-=_~*.\u2026<>].{3,40}?)\1{5,}", s_clean, flags=re.S):
        return True
    # 2. Autoregressive monotonic integer counting loop (e.g. "13, 14, 15, ..., 849" on stamps/seals)
    for m_run in re.finditer(r"(?:\b\d{1,4}\b[\s,;:/|-]+){24,}\b\d{1,4}\b", s_no_tags):
        nums = [int(x) for x in re.findall(r"\d+", m_run.group(0))]
        inc = 1
        for i in range(1, len(nums)):
            if nums[i] == nums[i - 1] + 1:
                inc += 1
                if inc >= 25:
                    return True
            else:
                inc = 1
    # 3. Severe 3-word shingle collapse across long outputs
    words = s_clean.split()
    if len(words) >= 30:
        shingles = [tuple(words[i : i + 3]) for i in range(len(words) - 2)]
        if shingles and (len(set(shingles)) / float(len(shingles))) < 0.28:
            return True
    return False


def _layout_rejection(body, native_readable, hybrid, structure_missing):
    """Explain the existing completeness guard without recording any content."""
    if not body:
        return "empty"
    if not hybrid and native_readable >= 200 and len(READABLE_CHAR_RE.findall(body)) < int(0.65 * native_readable):
        return "severe_drop"
    if _text_has_vlm_degeneration(body):
        return "degeneration"
    if structure_missing:
        return "missing_structure"
    return None


def _retry_chartless_math(path, pno, password, body, classification, rejection):
    """Try the documented chart-off default once after a failed mixed math/chart parse."""
    if (rejection != "degeneration" or classification.get("reason") != "embedded_math_formulas"
            or "<table" not in body.lower() or body.count("$") < 2):
        return None
    _ocr.event("layout", "chart_retry", page=pno)
    try:
        md, tables, headers, confs, _, _ = _extract_scanned_paddleocr_vl_pages(
            path, [pno], password, "never", preprocess_scanned=False, use_chart_recognition=False)
        candidate = re.sub(r"^##\s*Page\s+\d+\s*", "", md.get(pno, "")).strip()
        if (candidate.count("$") < 2 or
                _layout_rejection(candidate, int(classification.get("readable_chars") or 0), False, False)):
            _ocr.event("layout", "chart_retry_rejected", page=pno)
            return None
        return md, tables, headers, confs
    except Exception:
        _ocr.error("layout_chart_retry")
        return None


_DEFAULT_PADDLEOCRVL_SERVICE_URL = "http://127.0.0.1:8119"


def _paddleocr_vl_service_url() -> str:
    if os.environ.get("CYBERARC_DISABLE_PADDLEOCRVL", "").strip().lower() in ("1", "true", "yes"):
        return ""
    raw = os.environ.get("CYBERARC_PADDLEOCRVL_SERVICE_URL")
    url = (_DEFAULT_PADDLEOCRVL_SERVICE_URL if raw is None else raw).strip().rstrip("/")
    return _ocr.service_url(url)


def _paddleocr_vl_get_local_pipe() -> Any:
    global _PADDLE_LOCAL_PIPE
    if _PADDLE_LOCAL_PIPE is not None:
        return _PADDLE_LOCAL_PIPE
    backend = os.environ.get("CYBERARC_PADDLEOCRVL_BACKEND", "").strip()
    server_url = os.environ.get("CYBERARC_PADDLEOCRVL_URL", "").strip()
    if not backend and not server_url:
        return None
    try:
        from paddleocr import PaddleOCRVL  # type: ignore

        device = os.environ.get("CYBERARC_PADDLEOCRVL_DEVICE", "gpu:0").strip() or "gpu:0"
        model_name = os.environ.get("CYBERARC_PADDLEOCRVL_MODEL", "PaddleOCR-VL-1.8-0.9B").strip()
        conc = int(os.environ.get("CYBERARC_PADDLEOCRVL_CONCURRENCY", "4") or "4")
        kw: dict[str, Any] = {
            "pipeline_version": "v1.8",
            "device": device,
            "use_queues": True,
            "use_layout_deform": True,
        }
        if server_url and backend != "paddle_dynamic":
            kw["vl_rec_backend"] = backend or "llama-cpp-server"
            kw["vl_rec_server_url"] = server_url
            kw["vl_rec_api_model_name"] = model_name
            kw["vl_rec_max_concurrency"] = max(1, conc)
        _PADDLE_LOCAL_PIPE = PaddleOCRVL(**kw)
        return _PADDLE_LOCAL_PIPE
    except Exception:
        _ocr.error("paddleocr_vl_get_local_pipe")
        return None


def _paddleocr_vl_available() -> bool:
    if os.environ.get("CYBERARC_DISABLE_PADDLEOCRVL", "").strip().lower() in ("1", "true", "yes"):
        return False
    if _paddleocr_vl_service_url():
        return True
    return _paddleocr_vl_get_local_pipe() is not None


def _paddleocr_vl_predict(
    *,
    file_path: Path | None = None,
    bgr: Any = None,
    use_layout_detection: bool = True,
    use_layout_deform: bool = True,
    use_ocr_for_image_block: bool | str = "auto",
    use_chart_recognition: bool = False,
    timeout_s: float = 300.0,
    chart_flags: list[bool] | None = None,
) -> list[str]:
    """Run official PaddleOCR-VL-1.8 on a PDF or image and return cleaned Markdown per page."""
    svc_url = _paddleocr_vl_service_url()
    if svc_url:
        import base64
        import urllib.request

        payload: dict[str, Any] = {
            "use_layout_detection": bool(use_layout_detection),
            "use_layout_deform": bool(use_layout_deform),
            "use_chart_recognition": use_chart_recognition,
            "use_ocr_for_image_block": (
                "auto"
                if isinstance(use_ocr_for_image_block, str) and use_ocr_for_image_block.strip().lower() == "auto"
                else bool(use_ocr_for_image_block)
            ),
        }
        if file_path is not None:
            payload["file_path"] = str(file_path.resolve())
        elif bgr is not None:
            import cv2

            ok, buf = cv2.imencode(".png", bgr)
            if not ok:
                raise _ocr.InvalidResponse("image_encode_failed")
            payload["image_b64"] = base64.b64encode(buf.tobytes()).decode("ascii")
        else:
            return []

        pages = _ocr.predict(svc_url, payload, timeout_s)
        if chart_flags is not None:
            chart_flags.extend(any(
                block.get("label") == "chart" and bool(str(block.get("text") or "").strip())
                for layout in page.get("layout_pages") or [] for block in layout.get("items") or []
            ) for page in pages)
        return [_clean_paddle_vl_markdown(str(p.get("markdown") or "")) for p in pages]

    pipe = _paddleocr_vl_get_local_pipe()
    if pipe is None:
        return []
    tmp_file: Path | None = None
    try:
        if file_path is not None:
            target = str(file_path.resolve())
        elif bgr is not None:
            import cv2

            fd, tmp_name = tempfile.mkstemp(prefix="pvl_in_", suffix=".png")
            os.close(fd)
            tmp_file = Path(tmp_name)
            cv2.imwrite(str(tmp_file), bgr)
            target = str(tmp_file)
        else:
            return []
        outs = list(
            pipe.predict(
                target,
                use_layout_detection=bool(use_layout_detection),
                use_layout_deform=bool(use_layout_deform),
                use_chart_recognition=use_chart_recognition,
                use_ocr_for_image_block=(use_ocr_for_image_block is True),
            )
        )
        res_pages: list[str] = []
        for r in outs:
            raw_md = ""
            try:
                m = r.markdown
                if isinstance(m, dict):
                    raw_md = str(m.get("markdown_texts", "") or "")
                elif isinstance(m, str):
                    raw_md = m
            except Exception:
                _ocr.error("paddleocr_vl_predict")
                raw_md = ""
            res_pages.append(_clean_paddle_vl_markdown(raw_md))
        return res_pages
    finally:
        if tmp_file is not None:
            try:
                tmp_file.unlink(missing_ok=True)
            except Exception:
                _ocr.error("paddleocr_vl_predict")


def _extract_scanned_paddleocr_vl_pages(
    pdf_path: Path,
    page_numbers: list[int],
    password: str | None,
    unwarp_mode: str,
    preprocess_scanned: bool = True,
    use_ocr_for_image_block: bool | str = "auto",
    native_rotation: dict[int, int] | None = None,
    use_chart_recognition: bool | None = None,
    confirmed_charts: set[int] | None = None,
) -> tuple[dict[int, str], list[dict[str, Any]], dict[int, str], dict[int, float | None], int, dict[int, int]]:
    """Run official PaddleOCR-VL-1.8 (PP-DocLayoutV4 + 0.9B VLM) on scanned or hard digital-layout pages."""
    import pymupdf

    all_page_md: dict[int, str] = {}
    all_tables: list[dict[str, Any]] = []
    all_headers: dict[int, str] = {}
    all_confs: dict[int, float | None] = {}
    total_uvdoc_pages = 0
    all_rotated: dict[int, int] = {}
    if use_chart_recognition is None:
        use_chart_recognition = not preprocess_scanned

    ranges = _contiguous_ranges(page_numbers)
    for r_idx, rng in enumerate(ranges):
        with tempfile.TemporaryDirectory(prefix="pvl_range_") as tmp_dir:
            tmp_pdf = Path(tmp_dir) / f"{pdf_path.stem}_r{r_idx}.pdf"
            if preprocess_scanned:
                # Official PaddleOCR-VL-1.8 uses native use_layout_deform=True for curved/skewed
                # scans & photos without destructive UVDoc neural resampling (which blurs tiny text).
                # Still run fast orientation check (0/90/180/270 deg) while keeping unwarp_mode="never"
                # unless the caller explicitly forced unwarp_mode="always".
                pvl_unwarp = "always" if unwarp_mode == "always" else "never"
                wrote_prep, uv_cnt, rot_map = _preprocess_scanned_range_to_pdf(
                    pdf_path=pdf_path,
                    page_numbers=rng,
                    password=password,
                    out_pdf_path=tmp_pdf,
                    unwarp_mode=pvl_unwarp,
                    batch_size=16,
                )
                total_uvdoc_pages += uv_cnt
                all_rotated.update(rot_map)
                if not wrote_prep:
                    with pymupdf.open(str(pdf_path)) as src, pymupdf.open() as sub:
                        if src.is_encrypted:
                            src.authenticate(password or "")
                        for pno in rng:
                            sub.insert_pdf(src, from_page=pno - 1, to_page=pno - 1)
                        sub.save(str(tmp_pdf))
            else:
                with pymupdf.open(str(pdf_path)) as src, pymupdf.open() as sub:
                    if src.is_encrypted:
                        src.authenticate(password or "")
                    for pno in rng:
                        sub.insert_pdf(src, from_page=pno - 1, to_page=pno - 1)
                        if native_rotation and pno in native_rotation:
                            sub[-1].set_rotation(native_rotation[pno])
                            all_rotated[pno] = native_rotation[pno]
                    sub.save(str(tmp_pdf))

            timeout_s = max(180.0, float(len(rng)) * 35.0)
            use_deform = bool(preprocess_scanned)
            chart_flags = [] if confirmed_charts is not None else None
            try:
                page_mds = _paddleocr_vl_predict(
                    file_path=tmp_pdf,
                    use_layout_detection=True,
                    use_layout_deform=use_deform,
                    use_chart_recognition=use_chart_recognition,
                    use_ocr_for_image_block=use_ocr_for_image_block,
                    timeout_s=timeout_s,
                    chart_flags=chart_flags,
                )
            except HTTPError as exc:
                # Inference is read-only. A failed multi-page request should not
                # throw away outputs from previous ranges. Isolate each page
                # once; single-page errors still propagate to the CPU fallback.
                if exc.code != 500 or len(rng) < 2:
                    raise
                exc.close()
                _ocr.event("paddle", "batch_isolated", pages=len(rng), http_status=500)
                page_mds = None
            if page_mds is None or len(page_mds) != len(rng):
                if page_mds is not None:
                    _ocr.event("paddle", "page_count_mismatch", expected=len(rng), actual=len(page_mds))
                page_mds = []
                if chart_flags is not None:
                    chart_flags.clear()
                src_p = pymupdf.open(str(tmp_pdf))
                try:
                    for idx_p in range(len(rng)):
                        one_pdf = Path(tmp_dir) / f"one_{idx_p}.pdf"
                        with pymupdf.open() as sub1:
                            sub1.insert_pdf(src_p, from_page=idx_p, to_page=idx_p)
                            sub1.save(str(one_pdf))
                        res1 = _paddleocr_vl_predict(
                            file_path=one_pdf,
                            use_layout_detection=True,
                            use_layout_deform=use_deform,
                            use_chart_recognition=use_chart_recognition,
                            use_ocr_for_image_block=use_ocr_for_image_block,
                            timeout_s=120.0,
                            chart_flags=chart_flags,
                        )
                        if len(res1) != 1:
                            raise _ocr.InvalidResponse("wrong_page_count")
                        page_mds.append(res1[0])
                finally:
                    src_p.close()

            if confirmed_charts is not None and chart_flags and len(chart_flags) == len(rng):
                confirmed_charts.update(p for p, flag in zip(rng, chart_flags) if flag)
            src_rescue_doc = None
            try:
                for local_idx, (pno, md_body) in enumerate(zip(rng, page_mds)):
                    _ocr.page(pno)
                    engine = "paddleocr_vl18"
                    body = (md_body or "").strip()
                    degen = _text_has_vlm_degeneration(body)
                    p_conf: float | None = 0.92 if (body and not degen) else 0.55

                    # Universal VLM degeneration / counting-loop rescue for scanned PDF pages:
                    # Re-OCR ONLY degenerated pages (e.g. stamp/seal counting loop "13, 14, ... 849")
                    # via Tier-3 Vision LLM (Muse Glimmer 1.5) when configured.
                    if preprocess_scanned and degen and os.environ.get("CYBERARC_VLM_FALLBACK_URL", "").strip():
                        try:
                            import cv2
                            import numpy as np

                            if src_rescue_doc is None:
                                src_rescue_doc = pymupdf.open(str(tmp_pdf))
                            pg_r = src_rescue_doc[local_idx]
                            max_pt = max(float(pg_r.rect.width), float(pg_r.rect.height), 1.0)
                            sc = min(250.0 / 72.0, 2400.0 / max_pt)
                            pix = pg_r.get_pixmap(matrix=pymupdf.Matrix(sc, sc), alpha=False)
                            rgb = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
                            bgr_r = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
                            v_txt, v_conf = _vlm_fallback_ocr_bgr(bgr_r)
                            if v_txt.strip() and not _text_has_vlm_degeneration(v_txt):
                                body = v_txt.strip()
                                p_conf = v_conf if v_conf is not None else 0.88
                                engine = "vlm_fallback"
                        except Exception:
                            _ocr.error("extract_scanned_paddleocr_vl_pages")

                    lines = [
                        re.sub(r"<[^>]+>", " ", l).strip()
                        for l in body.splitlines()
                        if l.strip() and not l.strip().lower().startswith(("<table", "<tr", "<td", "<th", "</"))
                    ]
                    lines = [l for l in lines if l]
                    hdr = " | ".join(lines[:3])[:220]
                    all_headers[pno] = hdr
                    all_page_md[pno] = f"## Page {pno}\n\n{body}" if body else f"## Page {pno}"
                    all_confs[pno] = p_conf

                    p_tbls = _parse_vlm_tables(body, pno, hdr)
                    for t in p_tbls:
                        t["extraction_strategy"] = engine
                    _ocr.event("page", "selected" if preprocess_scanned else "candidate", engine=engine)
                    all_tables.extend(p_tbls)
            finally:
                _ocr.page(None)
                if src_rescue_doc is not None:
                    try:
                        src_rescue_doc.close()
                    except Exception:
                        _ocr.error("extract_scanned_paddleocr_vl_pages")

    return all_page_md, all_tables, all_headers, all_confs, total_uvdoc_pages, all_rotated


def _eval_ledger_tables_in_memory(
    tables: list[dict[str, Any]],
    page_md: dict[int, str],
) -> tuple[list[dict[str, Any]], tuple[int, int, float, int]]:
    """Evaluate extracted tables using universal verify_ledger.py arithmetic (B[i] = B[i-1] + Cr - Dr)."""
    script_dir = Path(__file__).resolve().parent
    if str(script_dir) not in sys.path:
        sys.path.insert(0, str(script_dir))
    import verify_ledger as vl  # type: ignore

    sorted_tbls = sorted(tables, key=lambda t: (int(t.get("page", 0)), int(t.get("_orig_order", 0))))
    for idx, t in enumerate(sorted_tbls, start=1):
        t["table_index"] = idx

    sections = vl.segment_tables(sorted_tbls)
    results: list[dict[str, Any]] = []
    with tempfile.NamedTemporaryFile("w", suffix=".md", encoding="utf-8", delete=False) as tf:
        md_all = "\n\n".join(page_md[p] for p in sorted(page_md))
        tf.write(md_all)
        tmp_md_path = Path(tf.name)
    try:
        for sec in sections:
            events, opening, inline_summaries = vl.extract_events_from_tables(sec["tables"])
            if opening is None:
                opening = vl._extract_opening_from_text(tmp_md_path, sec["pages"])
            res = vl._reconcile_with_order_detection(events, opening)
            results.append({
                "section_index": sec["section_index"],
                "label": sec["label"],
                "pages": sec["pages"],
                "table_indices": sec["table_indices"],
                **res,
            })
    finally:
        try:
            tmp_md_path.unlink(missing_ok=True)
        except Exception:
            _ocr.error("eval_ledger_tables_in_memory")

    verifiable = [r for r in results if r.get("status") in ("RECONCILED", "NEEDS_REVIEW")]
    tot_unres = sum(int(r.get("unresolved_count") or 0) for r in verifiable)
    tot_diff = sum(abs(float(r.get("endpoint_diff") or 0.0)) for r in verifiable)
    tot_entries = sum(int(r.get("total_entries") or 0) for r in verifiable)
    tot_needs_rev = sum(1 for r in verifiable if r.get("status") == "NEEDS_REVIEW")
    # Lower score tuple is strictly better: (needs_review_sections, unresolved_rows, round(abs_diff,2), -total_entries)
    return results, (tot_needs_rev, tot_unres, round(tot_diff, 2), -tot_entries)


def _improves_ledger(old, old_score, new, new_score):
    """An apparent improvement obtained by dropping sections or rows is not a rescue."""
    def coverage(results):
        relevant = [r for r in results if r.get("status") in ("RECONCILED", "NEEDS_REVIEW")]
        return sorted((tuple(r.get("pages") or ()), int(r.get("total_entries") or 0)) for r in relevant)

    before, after = coverage(old), coverage(new)
    return bool(before and len(after) == len(before) and new_score < old_score
                and all(a == b and m >= n for (a, n), (b, m) in zip(before, after)))


def _extract_actionable_failing_pages(
    results: list[dict[str, Any]],
    ocr_set: set[int],
) -> tuple[list[int], int]:
    """Return (actionable_failing_pages, multiday_excerpt_gap_count) from verify_ledger results.

    Distinguishes real OCR row errors and contiguous (<=2 day) page-break drops from
    genuine multi-day missing-page excerpt gaps (e.g. court exhibits attaching selected
    non-consecutive months), so Tier-3 never wastes VLM calls on physically absent pages.
    """
    from datetime import date as _dt_date

    script_dir = Path(__file__).resolve().parent
    if str(script_dir) not in sys.path:
        sys.path.insert(0, str(script_dir))
    import verify_ledger as vl  # type: ignore

    failing_pages: list[int] = []
    seen_p: set[int] = set()
    excerpt_gaps = 0

    for r in results:
        if r.get("status") != "NEEDS_REVIEW":
            continue
        sec_pages = [int(p) for p in (r.get("pages") or []) if int(p) in ocr_set]
        txns = r.get("transactions") or []
        page_first_ymd: dict[int, tuple[int, int, int]] = {}
        page_last_ymd: dict[int, tuple[int, int, int]] = {}
        for tx in txns:
            tp = int(tx.get("page") or 0)
            ymd = vl._parse_event_ymd(str(tx.get("date") or ""))
            if tp and ymd is not None:
                if tp not in page_first_ymd:
                    page_first_ymd[tp] = ymd
                page_last_ymd[tp] = ymd

        cand_pages: list[int] = []
        has_real_row_error = False
        for u in (r.get("unresolved") or []):
            reason = str(u.get("reason") or "")
            if reason == "PAGE_BREAK_BALANCE_GAP":
                fp = int(u.get("from_page") or 0)
                tp = int(u.get("to_page") or 0)
                is_multiday_excerpt = False
                y1 = page_last_ymd.get(fp)
                y2 = page_first_ymd.get(tp)
                if y1 is not None and y2 is not None:
                    try:
                        d1 = _dt_date(y1[0], y1[1], y1[2])
                        d2 = _dt_date(y2[0], y2[1], y2[2])
                        if abs((d2 - d1).days) > 2:
                            is_multiday_excerpt = True
                    except Exception:
                        _ocr.error("extract_actionable_failing_pages")
                if is_multiday_excerpt:
                    excerpt_gaps += 1
                else:
                    has_real_row_error = True
                    for bp in (fp, tp):
                        if bp in ocr_set and bp not in cand_pages:
                            cand_pages.append(bp)
            else:
                has_real_row_error = True
                up = int(u.get("page") or 0)
                if up in ocr_set:
                    if up not in cand_pages:
                        cand_pages.append(up)
                    if (up - 1) in sec_pages and (up - 1) not in cand_pages:
                        cand_pages.append(up - 1)

        # If a compact section has real unresolved errors (or endpoint mismatch without excerpt gaps),
        # include section pages only when no specific failing page was localized.
        if not cand_pages and has_real_row_error and len(sec_pages) <= 8:
            cand_pages.extend(sec_pages)

        for pno in sorted(cand_pages):
            if pno not in seen_p:
                seen_p.add(pno)
                failing_pages.append(pno)

    return failing_pages, excerpt_gaps


def _run_universal_ledger_reconciliation_gate(
    pdf_path: Path,
    ocr_page_numbers: list[int],
    password: str | None,
    out_dir: Path,
    unwarp_mode: str,
    lang: str,
    num_pages: int,
    page_md: dict[int, str],
    page_headers: dict[int, str],
    all_tables: list[dict[str, Any]],
    ocr_confs: dict[int, float | None],
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """Tier-3 universal mathematical ledger gate (`B[i] = B[i-1] + Cr - Dr`).

    Runs ONLY when scanned OCR pages contain a numeric running-balance ledger.
    If any section fails exact Rs. 0.00 reconciliation (`NEEDS_REVIEW`), rescues ONLY
    actionable failing page(s) using Tier-3 Vision LLM (`Muse Glimmer 1.5`),
    accepting a rescued page strictly when it lowers arithmetic error.
    """
    ocr_set = set(ocr_page_numbers)
    scanned_tables = [t for t in all_tables if int(t.get("page", 0)) in ocr_set]
    if not scanned_tables:
        return all_tables, None
    has_ledger = any(_grid_looks_like_numeric_ledger(t.get("rows") or []) for t in scanned_tables)
    if not has_ledger:
        return all_tables, None

    try:
        cur_results, cur_score = _eval_ledger_tables_in_memory(all_tables, page_md)
    except Exception:
        _ocr.error("run_universal_ledger_reconciliation_gate")
        return all_tables, None

    verifiable = [r for r in cur_results if r.get("status") in ("RECONCILED", "NEEDS_REVIEW")]
    if not verifiable:
        return all_tables, None

    failing_pages, excerpt_gaps = _extract_actionable_failing_pages(verifiable, ocr_set)

    gate_info: dict[str, Any] = {
        "triggered": True,
        "initial_sections": len(verifiable),
        "initial_needs_review": cur_score[0],
        "initial_unresolved": cur_score[1],
        "initial_endpoint_diff": cur_score[2],
        "rescued_pages": [],
    }

    if not failing_pages:
        gate_info["final_needs_review"] = cur_score[0]
        gate_info["final_unresolved"] = cur_score[1]
        gate_info["final_endpoint_diff"] = cur_score[2]
        gate_info["excerpt_page_gaps"] = excerpt_gaps
        gate_info["status"] = (
            "RECONCILED"
            if (cur_score[0] == 0 and cur_score[1] == 0 and cur_score[2] <= 0.01)
            else ("EXCERPT_INTRA_PAGE_RECONCILED" if excerpt_gaps > 0 and excerpt_gaps == cur_score[1] else "NEEDS_REVIEW")
        )
        return all_tables, gate_info

    # Targeted Tier-3 Rescue: Vision LLM (Muse Glimmer 1.5) ONLY on pages failing arithmetic reconciliation
    still_failing = list(failing_pages)
    vlm_ready = bool(os.environ.get("CYBERARC_VLM_FALLBACK_URL", "").strip())
    if still_failing and vlm_ready:
        try:
            import cv2
            import numpy as np
            import pymupdf

            doc = pymupdf.open(str(pdf_path))
            if doc.is_encrypted:
                doc.authenticate(password or "")
            try:
                for pno in list(still_failing):
                    rem_pages, excerpt_gaps = _extract_actionable_failing_pages(cur_results, ocr_set)
                    if not rem_pages:
                        break
                    if pno not in rem_pages:
                        continue
                    pg_obj = doc[pno - 1]
                    max_pt = max(float(pg_obj.rect.width), float(pg_obj.rect.height), 1.0)
                    sc = min(250.0 / 72.0, 2400.0 / max_pt)
                    pix = pg_obj.get_pixmap(matrix=pymupdf.Matrix(sc, sc), alpha=False)
                    rgb = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
                    bgr_v = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
                    rot_p = _detect_orientation_degrees(bgr_v)
                    if rot_p:
                        bgr_v = _rotate_bgr(bgr_v, rot_p)
                    v_txt, v_conf = _vlm_fallback_ocr_bgr(bgr_v)
                    if not v_txt.strip():
                        continue
                    v_tbls = _parse_vlm_tables(v_txt, pno, page_headers.get(pno, ""))
                    if not v_tbls:
                        continue
                    for vt in v_tbls:
                        vt["extraction_strategy"] = "tier3_vlm_ledger_rescue"
                    cand_tables = [t for t in all_tables if int(t.get("page", 0)) != pno] + v_tbls
                    cand_md = dict(page_md)
                    cand_md[pno] = f"## Page {pno}\n\n{v_txt}"
                    new_results, new_score = _eval_ledger_tables_in_memory(cand_tables, cand_md)
                    if _improves_ledger(cur_results, cur_score, new_results, new_score):
                        all_tables = cand_tables
                        page_md[pno] = cand_md[pno]
                        ocr_confs[pno] = v_conf
                        cur_results, cur_score = new_results, new_score
                        gate_info["rescued_pages"].append({"page": pno, "method": "tier3_vlm"})
            finally:
                doc.close()
        except Exception:
            _ocr.error("run_universal_ledger_reconciliation_gate")

    _, excerpt_gaps = _extract_actionable_failing_pages(cur_results, ocr_set)
    gate_info["final_needs_review"] = cur_score[0]
    gate_info["final_unresolved"] = cur_score[1]
    gate_info["final_endpoint_diff"] = cur_score[2]
    gate_info["excerpt_page_gaps"] = excerpt_gaps
    gate_info["status"] = (
        "RECONCILED"
        if (cur_score[0] == 0 and cur_score[1] == 0 and cur_score[2] <= 0.01)
        else ("EXCERPT_INTRA_PAGE_RECONCILED" if excerpt_gaps > 0 and excerpt_gaps == cur_score[1] else "NEEDS_REVIEW")
    )
    return all_tables, gate_info


def _is_clean_numeric_ledger_page(
    page_tbls: list[dict[str, Any]],
    page_span_stats: dict[str, float] | None,
) -> bool:
    """Protect clean deterministic numeric/date ledger tables (e.g. bank statements) from VLM overwrite."""
    has_ledger = any(_grid_looks_like_numeric_ledger(t.get("rows") or []) for t in page_tbls)
    if not has_ledger:
        return False
    if not page_span_stats:
        return True
    return page_span_stats.get("mean", 1.0) >= 0.86 and page_span_stats.get("p25", 1.0) >= 0.82


def _parse_vlm_tables(v_txt: str, page_no: int, page_header: str = "") -> list[dict[str, Any]]:
    """Extract HTML or Markdown tables from VLM transcription output to keep tables.json synchronized."""
    tbls: list[dict[str, Any]] = []
    for m in re.finditer(r"<table\b.*?</table>", v_txt, flags=re.S | re.I):
        rows = _parse_html_table(m.group(0))
        if rows:
            tbls.append({
                "table_index": 0,
                "page": page_no,
                "page_header": page_header,
                "section_context": page_header,
                "row_count": len(rows),
                "col_count": max(len(r) for r in rows),
                "headers": rows[0],
                "rows": rows,
                "extraction_strategy": "vlm_html",
            })
    if tbls:
        return tbls
    lines = v_txt.splitlines()
    i = 0
    while i < len(lines):
        if "|" in lines[i] and i + 1 < len(lines) and re.match(r"^\s*\|?[\s:\-|\+]+\|?\s*$", lines[i + 1]):
            block = [lines[i]]
            j = i + 2
            while j < len(lines) and "|" in lines[j] and lines[j].strip():
                block.append(lines[j])
                j += 1
            rows_md: list[list[str]] = []
            for raw_ln in block:
                s = raw_ln.strip()
                if s.startswith("|"):
                    s = s[1:]
                if s.endswith("|"):
                    s = s[:-1]
                cells = [_clean_text_quality(c.strip()) for c in s.split("|")]
                if any(cells):
                    rows_md.append(cells)
            if len(rows_md) >= 2 and max(len(r) for r in rows_md) >= 2:
                tbls.append({
                    "table_index": 0,
                    "page": page_no,
                    "page_header": page_header,
                    "section_context": page_header,
                    "row_count": len(rows_md),
                    "col_count": max(len(r) for r in rows_md),
                    "headers": rows_md[0],
                    "rows": rows_md,
                    "extraction_strategy": "vlm_markdown",
                })
            i = j
        else:
            i += 1
    return tbls


def _should_trigger_vlm_on_scanned_page(
    p_body: str,
    p_conf: float | None,
    page_span_stats: dict[str, float] | None,
    page_tbls: list[dict[str, Any]],
) -> bool:
    """Universal scanned-page Vision LLM routing based on OCR span confidence distribution and layout complexity."""
    if _is_clean_numeric_ledger_page(page_tbls, page_span_stats):
        return False
    vlm_thresh = float(os.environ.get("CYBERARC_VLM_CONF_THRESHOLD", "65.0") or "65.0") / 100.0
    if len(p_body) < 30:
        return True
    if p_conf is not None and p_conf < vlm_thresh:
        return True
    if not page_span_stats:
        return False
    # Official PP-DocLayoutV4 equation-block detection: even when CPU formula_enable=False
    # (for fast bank/FIR/CAF scanning), PP-DocLayoutV4 still labels equation regions in
    # middle_json; route those pages directly to Vision LLM so math pages are never skipped.
    if page_span_stats.get("has_equation_block", 0.0) >= 0.5:
        return True
    mean_sc = page_span_stats.get("mean", 1.0)
    p25_sc = page_span_stats.get("p25", 1.0)
    min_sc = page_span_stats.get("min", 1.0)
    low_rat = page_span_stats.get("low_ratio", 0.0)
    has_math = ("$$" in p_body) or bool(re.search(r"\\(?:frac|sum|int|sqrt|alpha|beta|gamma|theta|lambda|sigma|partial|infty)\b", p_body))
    has_tbl = bool(page_tbls)
    if has_math and (mean_sc < 0.94 or p25_sc < 0.91 or low_rat >= 0.05):
        return True
    if has_tbl and (mean_sc < 0.89 or p25_sc < 0.85 or low_rat >= 0.12):
        return True
    if mean_sc < 0.89 or p25_sc < 0.85 or low_rat >= 0.14 or (min_sc < 0.62 and low_rat >= 0.06):
        return True
    return False


# Explicit non-Unicode legacy Tamil font families (Bamini, Vanavil, Shree-Tam, Senthamil,
# Amudham, Mylai, TSCII, Kalaham) plus token-bounded TAB / TAM / TSC encoding prefixes.
# Never matches modern Unicode Tamil fonts such as "Noto Sans Tamil", "Tamil Sangam MN",
# "Latha", "Nirmala UI", or "Vijaya".
LEGACY_TAMIL_FONTS = (
    "bamini",
    "vanavil",
    "shree-tam",
    "shreetam",
    "senthamil",
    "amudham",
    "mylai",
    "tscii",
    "kalaham",
)
_LEGACY_TAMIL_TOKEN_RE = re.compile(r"(?:^|[^a-z])(?:tab|tam|tsc)(?:$|[^a-z])")

import unicodedata

LIGATURE_MAP = str.maketrans({
    "\ufb00": "ff",
    "\ufb01": "fi",
    "\ufb02": "fl",
    "\ufb03": "ffi",
    "\ufb04": "ffl",
    "\ufb05": "st",
    "\ufb06": "st",
    "\u200c": "",  # Strip invisible ZWNJ artifacts common in Tamil PDFs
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
                _ocr.error("handle_starttag")
                self._colspan = 1
            try:
                self._rowspan = max(1, int(re.match(r"\d+", attr_map.get("rowspan", "1") or "1").group(0)))  # type: ignore[union-attr]
            except Exception:
                _ocr.error("handle_starttag")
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
def _font_matches_legacy_tamil_name(font_name: str) -> bool:
    """Return True if a PDF font base name matches a legacy non-Unicode Tamil encoding."""
    base = str(font_name or "").lower().split("+")[-1].strip()
    if not base:
        return False
    if any(marker in base for marker in LEGACY_TAMIL_FONTS):
        return True
    return bool(_LEGACY_TAMIL_TOKEN_RE.search(base))


def _has_legacy_tamil_font(fonts: list[tuple], page: Any = None) -> list[str]:
    """Detect active legacy non-Unicode Tamil fonts on a PDF page.

    Per PyMuPDF documentation, `page.get_fonts()` returns all declared page fonts
    (including unused fonts and modern Unicode Tamil fonts), while `page.get_text("dict")`
    reports the actual spans drawn in each font and their decoded Unicode text.
    When `page` is supplied, a matched font is flagged ONLY when spans drawn in that font
    actually emit non-empty text lacking Unicode Tamil codepoints (U+0B80..U+0BFF).
    """
    candidates: list[str] = []
    seen: set[str] = set()
    for f in fonts or []:
        raw_name = str(f[3] if len(f) > 3 else "")
        if _font_matches_legacy_tamil_name(raw_name) and raw_name not in seen:
            seen.add(raw_name)
            candidates.append(raw_name)
    if not candidates or page is None:
        return candidates

    # Verify via actual rendered spans: modern Unicode Tamil fonts decode directly to
    # U+0B80..U+0BFF and must stay on fast native digital extraction; unused declared
    # fonts must not force OCR.
    try:
        span_text_by_base: dict[str, list[str]] = {}
        data = page.get_text("dict") or {}
        for blk in data.get("blocks") or []:
            if blk.get("type") != 0:
                continue
            for ln in blk.get("lines") or []:
                for sp in ln.get("spans") or []:
                    st = str(sp.get("text") or "").strip()
                    if not st:
                        continue
                    sb = str(sp.get("font") or "").lower().split("+")[-1].strip()
                    if sb:
                        span_text_by_base.setdefault(sb, []).append(st)
        if not span_text_by_base:
            return candidates
        confirmed: list[str] = []
        for raw_name in candidates:
            base = raw_name.lower().split("+")[-1].strip()
            texts = span_text_by_base.get(base)
            if texts is None:
                # Try matching normalized alphanumeric key when PyMuPDF span font omits hyphens/spaces
                norm_key = re.sub(r"[^a-z0-9]", "", base)
                matched_texts: list[str] = []
                for sb, tlist in span_text_by_base.items():
                    if re.sub(r"[^a-z0-9]", "", sb) == norm_key:
                        matched_texts.extend(tlist)
                texts = matched_texts
            if not texts:
                # Declared in page resources but unused in rendered text
                continue
            joined = "".join(texts)
            if TAMIL_UNICODE_RE.search(joined):
                # Valid Unicode Tamil codepoints already present -> modern Unicode font
                continue
            confirmed.append(raw_name)
        return confirmed
    except Exception:
        _ocr.error("has_legacy_tamil_font")
        return candidates


def _corroborated_decorations(page):
    """Only accept native text flags backed by a matching drawn horizontal rule.

    MuPDF may mark whole paragraphs or titles when their baselines intersect
    frames, shading or a page-wide separator. Require the rule's endpoints
    to agree with the individual span as well as its vertical position.
    """
    import itertools
    import pymupdf
    from bisect import bisect_left, bisect_right

    collect = getattr(pymupdf, "TEXT_COLLECT_STYLES", 0)
    if not collect:
        return
    flags = (pymupdf.TEXTFLAGS_DICT | collect) & ~pymupdf.TEXT_PRESERVE_IMAGES
    positions, paths = [], None

    def supported(span):
        nonlocal positions, paths
        style = span.get("char_flags", 0) & 3
        if style not in (1, 2) or not span["text"].strip():
            return 0
        if paths is None:
            paths = sorted((p["rect"] for p in page.get_drawings()
                            if p["rect"].width > p["rect"].height
                            and (p.get("stroke_opacity") or p.get("fill_opacity"))), key=lambda r: r.x0)
            positions = [r.x0 for r in paths]
        x0, _, x1, _ = span["bbox"]
        baseline, size = span["origin"][1], span["size"]
        for idx in range(bisect_left(positions, x0 - 1), bisect_right(positions, x0 + 1)):
            rect = paths[idx]
            if abs(rect.x1 - x1) > 1 or rect.height > size / 8:
                continue
            mid = (rect.y0 + rect.y1) / 2
            if ((style == 1 and baseline - size / 2 < mid < baseline)
                    or (style == 2 and baseline < mid < baseline + size / 4)):
                return style
        return 0

    for block in page.get_text("dict", flags=flags)["blocks"]:
        for line in block.get("lines", []):
            if line.get("dir") != (1, 0):
                continue
            for style, spans in itertools.groupby(line["spans"], key=supported):
                if style:
                    yield style, "".join(s["text"] for s in spans).strip()


def _restore_native_decorations(md, spans):
    """Restore legal redlines, not cosmetic underlining of ordinary prose."""
    if "<table" in md.lower() or re.search(r"^\s*\|", md, re.M):
        return md
    spans = list(spans)
    if not any(kind == 1 for kind, _ in spans):
        return md
    protected = [m.span() for m in re.finditer(
        r"<u>.*?</u>|<s>.*?</s>|<del>.*?</del>|~~.*?~~|\$\$.*?\$\$|\x60{3}.*?\x60{3}",
        md, re.I | re.S)]
    protected.extend(m.span() for m in re.finditer(
        r"^.*(?:[|$]|https?://|www\.|@|\]\(|\x60).*?$", md, re.M | re.I))
    edits = []
    for kind, phrase in spans:
        if not re.search(r"[^\W\d_]", phrase) or re.search(r"[*<>_~\[\]\\]", phrase):
            continue
        if md.count(phrase) != 1:
            continue
        start = md.index(phrase)
        end = start + len(phrase)
        if ((start and md[start - 1].isalnum() and phrase[0].isalnum())
                or (end < len(md) and md[end].isalnum() and phrase[-1].isalnum())):
            continue
        if any(start < j and i < end for i, j in protected):
            continue
        protected.append((start, end))
        edits.append((start, end, "s" if kind == 1 else "u"))
    if not any(tag == "s" for _, _, tag in edits):
        return md
    for i, j, tag in sorted(edits, reverse=True):
        md = md[:i] + f"<{tag}>" + md[i:j] + f"</{tag}>" + md[j:]
    return md


def _majority_turned_text(page):
    """Check horizontal writing only. A tiny upright table can also sort empty."""
    if page.rotation:
        return False
    try:
        import pymupdf
        from collections import Counter
        flags = pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES
        dirs = Counter(tuple(round(d, 6) for d in line["dir"])
                       for block in page.get_text("dict", flags=flags)["blocks"]
                       for line in block.get("lines", [])
                       if "dir" in line and not line.get("wmode"))
        return any(2 * dirs[d] > sum(dirs.values()) for d in ((0, -1), (-1, 0), (0, 1)))
    except Exception:
        _ocr.error("native_text_orientation")
        return False


def _detect_hard_digital_layout(
    page: Any,
    drawing_count: int,
    img_coverage: float,
    readable_chars: int,
) -> str | None:
    """Universal geometry detector for hard digital PDF layouts where native PyMuPDF text-order
    or line-based pdfplumber tables fail (multi-column prose, tiny dense print, booktabs/borderless tables).
    Clean single-column prose and fully-ruled digital tables (drawing_count >= 150) return None so they
    stay on fast Tier-1 PyMuPDF + pdfplumber (0.07s/page).
    """
    if readable_chars < 40:
        return None
    try:
        rect = page.rect
        pw = float(rect.width or 0.0)
        ph = float(rect.height or 0.0)
        if pw <= 10.0 or ph <= 10.0:
            return None
        pdict = page.get_text("dict") or {}
        raw_blocks = [b for b in (pdict.get("blocks") or []) if b.get("type") == 0]
        if not raw_blocks:
            return None
        if not page.rotation:
            # Require all horizontal-writing lines to be non-upright.
            dirs = [tuple(round(v, 6) for v in line["dir"]) for block in raw_blocks
                    for line in block.get("lines", []) if "dir" in line and not line.get("wmode")]
            turns = {(0, -1): 90, (-1, 0): 180, (0, 1): 270}
            if dirs and all(direction in turns for direction in dirs):
                from collections import Counter
                direction, n = Counter(dirs).most_common(1)[0]
                if n * 2 > len(dirs):
                    return f"rotated_native_{turns[direction]}"
        if drawing_count >= 150:
            return None

        tboxes: list[tuple[float, float, float, float, int]] = []
        fsizes: list[float] = []
        short_cells: list[tuple[float, float, float, float, str]] = []
        for b in raw_blocks:
            btxt = "".join(
                str(s.get("text") or "")
                for ln in (b.get("lines") or [])
                for s in (ln.get("spans") or [])
            ).strip()
            if not btxt:
                continue
            x0, y0, x1, y1 = b["bbox"]
            nx0, ny0, nx1, ny1 = x0 / pw, y0 / ph, x1 / pw, y1 / ph
            tboxes.append((nx0, ny0, nx1, ny1, len(btxt)))
            if 0.05 <= ny0 <= 0.95 and (nx1 - nx0) < 0.28 and len(btxt) <= 45:
                short_cells.append((nx0, ny0, nx1, ny1, btxt))
            for ln in (b.get("lines") or []):
                for s in (ln.get("spans") or []):
                    st = str(s.get("text") or "").strip()
                    if st:
                        fs = float(s.get("size") or 0.0)
                        if fs > 0.5:
                            fsizes.append(fs)

        # 1. Multi-column digital prose (2-column OR 3-column narrow blocks overlapping vertically)
        if drawing_count < 80:
            left_b = [b for b in tboxes if 0.05 <= b[1] and b[3] <= 0.95 and b[2] < 0.53 and (b[2] - b[0]) < 0.48 and b[4] >= 25]
            right_b = [b for b in tboxes if 0.05 <= b[1] and b[3] <= 0.95 and b[0] > 0.47 and (b[2] - b[0]) < 0.48 and b[4] >= 25]
            if len(left_b) >= 2 and len(right_b) >= 2:
                y_ov = sum(
                    1
                    for lb in left_b
                    for rb in right_b
                    if (min(lb[3], rb[3]) - max(lb[1], rb[1])) > 0.015
                )
                if y_ov >= 2:
                    return "multi_column_digital_layout"
            # 3-column narrow bands (e.g. newsletter / newspaper / academic 3-col spreads)
            c1 = [b for b in tboxes if 0.05 <= b[1] and b[3] <= 0.95 and b[2] < 0.39 and (b[2] - b[0]) < 0.36 and b[4] >= 20]
            c2 = [b for b in tboxes if 0.05 <= b[1] and b[3] <= 0.95 and b[0] > 0.28 and b[2] < 0.72 and (b[2] - b[0]) < 0.38 and b[4] >= 20]
            c3 = [b for b in tboxes if 0.05 <= b[1] and b[3] <= 0.95 and b[0] > 0.61 and (b[2] - b[0]) < 0.36 and b[4] >= 20]
            if len(c1) >= 2 and len(c2) >= 2 and len(c3) >= 2:
                ov12 = sum(1 for a in c1 for b in c2 if (min(a[3], b[3]) - max(a[1], b[1])) > 0.015)
                ov23 = sum(1 for a in c2 for b in c3 if (min(a[3], b[3]) - max(a[1], b[1])) > 0.015)
                if ov12 >= 2 and ov23 >= 2:
                    return "multi_column_digital_layout"

        # 2. Tiny dense digital print (< 7.5pt median body font with high character density)
        if drawing_count < 80 and fsizes and readable_chars >= 1200:
            fsizes.sort()
            if fsizes[len(fsizes) // 2] < 7.5:
                return "tiny_dense_digital_layout"

        # 3. Booktabs / horizontal-rule-only / shaded-fill zebra-stripe digital tables (zero/minimal vertical rules)
        wide_h = 0
        tall_v = 0
        wide_fills = 0
        if 2 <= drawing_count < 150:
            for d in (page.get_drawings() or []):
                r = d.get("rect")
                if r is None:
                    continue
                rw = float(r.width)
                rh = float(r.height)
                if rw >= 0.40 * pw and rh <= 3.5:
                    wide_h += 1
                elif rh >= 0.08 * ph and rw <= 3.5:
                    tall_v += 1
                elif d.get("fill") is not None and rw >= 0.30 * pw and 6.0 <= rh <= 0.12 * ph:
                    wide_fills += 1
            if tall_v < 2 and len(short_cells) >= 8 and (wide_h >= 2 or wide_fills >= 4):
                return "unruled_complex_table"

        # 4. Completely borderless multi-column digital table (no vertical grid rules, >=4 rows x >=3 X-separated short cells)
        if drawing_count < 40 and tall_v == 0 and img_coverage < 0.25 and len(short_cells) >= 12:
            y_rows: dict[int, list[tuple[float, float, str]]] = {}
            for nx0, ny0, nx1, ny1, txt in short_cells:
                yk = int(round(((ny0 + ny1) * 0.5) / 0.018))
                y_rows.setdefault(yk, []).append((nx0, nx1, txt))
            multi_col_rows = 0
            for rcells in y_rows.values():
                if len(rcells) >= 3:
                    rcells.sort(key=lambda c: c[0])
                    distinct_cols = 1
                    prev_x1 = rcells[0][1]
                    for cx0, cx1, _ in rcells[1:]:
                        if cx0 - prev_x1 >= 0.015:
                            distinct_cols += 1
                            prev_x1 = cx1
                    if distinct_cols >= 3 and any(re.search(r"\d", c[2]) for c in rcells):
                        multi_col_rows += 1
            if multi_col_rows >= 4:
                return "unruled_complex_table"
    except Exception:
        _ocr.error("detect_hard_digital_layout")
        return None
    return None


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

    with pymupdf.open(str(pdf_path)) as doc:
        return _inspect_open_pdf(doc, password, out_dir)


def _inspect_open_pdf(doc, password: str | None, out_dir: Path) -> dict[str, Any]:
    import pymupdf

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
        _ocr.error("inspect_pdf_pages_and_hidden")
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
        _ocr.error("inspect_pdf_pages_and_hidden")

    has_tamil_unicode = False

    for p_idx in range(num_pages):
        page = doc[p_idx]
        pno = p_idx + 1
        rect = page.rect
        page_area = max(float(rect.width * rect.height), 1.0)

        # Text & character quality (PyMuPDF 2.3 sort=True visual order & reversed-number fix)
        raw_txt = _clean_text_quality(page.get_text("text", sort=True) or "")
        # Sorted text can omit entire sideways runs. Preserve unsorted
        # evidence for routing before classifying such a page as blank.
        sorted_empty = not raw_txt.strip()
        if sorted_empty:
            raw_txt = _clean_text_quality(page.get_text("text", sort=False) or "")
        stripped = raw_txt.strip()
        readable_chars = len(READABLE_CHAR_RE.findall(stripped))
        page_has_tamil = bool(TAMIL_UNICODE_RE.search(stripped))
        if page_has_tamil:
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
            _ocr.error("inspect_pdf_pages_and_hidden")
        img_coverage = min(1.0, img_area / page_area)

        # Vector drawing count
        try:
            drawing_count = len(page.get_drawings() or [])
        except Exception:
            _ocr.error("inspect_pdf_pages_and_hidden")
            drawing_count = 0

        # Legacy Tamil fonts & embedded TeX/Math fonts
        try:
            page_fonts = page.get_fonts(full=False)
            legacy_fonts = _has_legacy_tamil_font(page_fonts, page=page)
            math_fonts = _has_math_pdf_font(page_fonts)
        except Exception:
            _ocr.error("inspect_pdf_pages_and_hidden")
            legacy_fonts = []
            math_fonts = []

        # Routing decision
        route = "digital"
        reason = "digital_text"
        warnings: list[str] = []

        _date_pat = r"\b(?:\d{1,2}[-/]\d{1,2}[-/]\d{2,4}|\d{4}[-/]\d{1,2}[-/]\d{1,2})\b"
        has_native_ledger_rows = (
            len(re.findall(_date_pat, raw_txt)) >= 3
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
                    or (img_coverage >= 0.65 and len(re.findall(_date_pat, raw_txt)) < 3)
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
        elif math_fonts and not has_native_ledger_rows and not page_has_tamil and readable_chars >= 40:
            # Route embedded-math digital pages to PaddleOCR-VL-1.8 layout/formula parsing;
            # standard digital pages stay on fast native PyMuPDF + pdfplumber.
            route = "digital_layout"
            reason = "embedded_math_formulas"
        elif not has_native_ledger_rows and not page_has_tamil and readable_chars >= 40:
            hard_reason = _detect_hard_digital_layout(page, drawing_count, img_coverage, readable_chars)
            if hard_reason:
                route = "digital_layout"
                reason = hard_reason

        if sorted_empty and drawing_count > 150 and route == "digital" and _majority_turned_text(page):
            # Unsorted glyphs are not proof of usable native reading order.
            # Restore the scan route when orientation cannot be established.
            route, reason = "ocr", "rotated_mixed_vector_text"
        elif route == "digital" and has_native_ledger_rows:
            # Dates and decimal amounts do not establish an upright text layer.
            orientation = _detect_hard_digital_layout(page, drawing_count, img_coverage, readable_chars)
            if orientation and orientation.startswith("rotated_native_"):
                route, reason = "digital_layout", orientation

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
            _ocr.error("inspect_pdf_pages_and_hidden")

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
            _ocr.error("inspect_pdf_pages_and_hidden")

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
        _ocr.error("inspect_pdf_pages_and_hidden")
        toc_out = []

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
    left, top, right, _bottom = map(float, page.bbox)
    body_words = [w for w in words if 0.08 * ph <= float(w["top"]) - top <= 0.92 * ph]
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
    x = left + 0.15 * pw
    while x <= left + 0.85 * pw:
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
    cuts = [left] + [(a + b) / 2.0 for a, b in gutters] + [right]
    col_bounds = [(cuts[i], cuts[i + 1]) for i in range(len(cuts) - 1)]
    counts = [
        sum(1 for w in body_words if x0 <= (float(w["x0"]) + float(w["x1"])) / 2.0 < x1)
        for x0, x1 in col_bounds
    ]
    if all(c >= max(8, int(0.15 * len(body_words))) for c in counts):
        return col_bounds
    return []


def _small_type_y_settings(page) -> dict:
    """Keep separate baselines and row rules apart below pdfplumber's 3pt default."""
    from statistics import median
    heights = [c["height"] for c in page.chars if c.get("upright") and c.get("height", 0) > 0]
    if not heights:
        return {}
    height = median(heights)
    if height > 3:
        return {}
    return {"snap_y_tolerance": height / 2, "text_y_tolerance": height / 2}


def _extract_clean_table_from_obj(tbl_obj, **text_settings) -> tuple[list[list[str]], list[float]]:
    """
    Use pdfplumber Table object's extract() + cell bboxes to cleanly handle merged cells
    (None = merged continuation, '' = empty cell) and return normalized rows + column X-edges.
    """
    raw_tbl = tbl_obj.extract(**text_settings) or []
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
        _ocr.error("extract_clean_table_from_obj")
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
        # Strict check for text/text borderless tables so prose paragraphs & bibliographies aren't misclassified
        if len(rows) < 3 or col_cnt < 2 or density < 0.45:
            return 0.0
        non_empty_cells = [c.strip() for r in rows for c in r if c.strip()]
        avg_cell_len = sum(len(c) for c in non_empty_cells) / max(len(non_empty_cells), 1)
        if avg_cell_len > 55:
            return 0.0
        # Reject hallucinated prose tables where text/text splits words or lowercase sentences across columns
        adj_pairs = 0
        prose_splits = 0
        for r in rows:
            for ci in range(len(r) - 1):
                a, b = r[ci].strip(), r[ci + 1].strip()
                if a and b:
                    adj_pairs += 1
                    if a[-1].islower() and b[0].islower():
                        prose_splits += 1
        if adj_pairs >= 4 and (prose_splits / float(adj_pairs)) >= 0.15:
            return 0.0
        # Reject multi-column numbered bibliographies / prose sentences posing as borderless tables
        long_prose_cells = sum(1 for c in non_empty_cells if len(c) > 65 or len(c.split()) >= 8)
        if non_empty_cells and (long_prose_cells / float(len(non_empty_cells))) >= 0.25:
            return 0.0
    return (len(rows) * min(col_cnt, 12)) * (0.4 + 0.6 * density)


def _has_grouped_subrows(rows):
    """Repeated, synchronized multiline cells suggest rules delimit groups, not rows."""
    grouped = 0
    for row in rows:
        heights = {len((cell or "").strip().splitlines()) for cell in row}
        if len(row) > 1 and len(heights) == 1 and min(heights) > 1:
            grouped += 1
            if grouped > 1:
                return True
    return False


def _recover_outer_columns(page, finder, table):
    """Recover open borders only where all row rules have identical endpoints."""
    x0, y0, x1, y1 = table.bbox
    boundaries = {y for row in table.rows for y in (row.bbox[1], row.bbox[3])}
    if len(boundaries) < 3:
        return table
    rules = {e["top"]: (e["x0"], e["x1"]) for e in finder.edges
             if e["orientation"] == "h" and e["top"] in boundaries and e["x0"] <= x0 and e["x1"] >= x1}
    if rules.keys() != boundaries or len(set(rules.values())) != 1:
        return table
    lo, hi = next(iter(rules.values()))
    tolerance = finder.settings.snap_x_tolerance
    if x0 - lo <= tolerance and hi - x1 <= tolerance:
        return table
    if any(other is not table and other.bbox[1] < y1 and other.bbox[3] > y0
           and other.bbox[2] > lo and other.bbox[0] < hi for other in finder.tables):
        return table
    # Scope explicit borders to the original row range, never the whole page.
    crop = page.crop((lo, y0, hi, y1))
    expanded = crop.find_tables({"explicit_vertical_lines": [lo, hi],
                                 "snap_y_tolerance": finder.settings.snap_y_tolerance})
    for candidate in expanded:
        if (len(candidate.columns) > len(table.columns) and
                [row.bbox[1] for row in candidate.rows] == [row.bbox[1] for row in table.rows]):
            # Clipping can shift snapped grid lines. Require exact preservation
            # of every original inner cell, including empty and merged cells.
            start = int(x0 - lo > tolerance)
            new = candidate.extract()
            if _has_grouped_subrows(new):
                continue
            if all(row == new[i][start:start+len(row)] for i, row in enumerate(table.extract())):
                return candidate
    return table


def _multirow_header_html(table, rows):
    """Render a proven multi-row header that cannot be represented by GFM.

    Use physical pdfplumber cell boundaries, never infer merged cells from
    blank values. Do not reinterpret full-width title bars as column headers.
    """
    import html
    xs = sorted({x for c in table.cells for x in (c[0], c[2])})
    ys = sorted({y for c in table.cells for y in (c[1], c[3])})
    width, height = len(xs) - 1, len(ys) - 1
    if (height < 2 or width < 2 or len(rows) != height or any(len(r) != width for r in rows)
            or len(table.cells) == width * height
            or not any(c[1] == ys[0] and c[3] > ys[1] for c in table.cells)):
        return None
    xidx = {x: i for i, x in enumerate(xs)}
    yidx = {y: i for i, y in enumerate(ys)}
    covered = set()
    grid = {}
    for left, top, right, bottom in table.cells:
        x, y = xidx[left], yidx[top]
        dx, dy = xidx[right] - x, yidx[bottom] - y
        if not 1 <= dx <= 1000 or not 1 <= dy <= 65534:
            return None
        for j in range(y, y + dy):
            for i in range(x, x + dx):
                if (i, j) in covered or ((i, j) != (x, y) and rows[j][i]):
                    return None
                covered.add((i, j))
        grid[x, y] = (dx, dy)
    if len(covered) != width * height:
        return None
    # A rowspan alone may describe a wrapped label between two tall cells
    # with no internal dividers. Require at least one split group of columns.
    if not any(dx > 1 and dy == 1 and rows[0][x]
               and all((i, 1) in grid for i in range(x, x + dx))
               for (x, y), (dx, dy) in grid.items() if y == 0):
        return None
    # A wrapping heading may be surrounded by thin decorative rectangles
    # that masquerade as extra columns. Require independent support for the
    # complete column grid in at least one physical row below the heading.
    header_end = max(dy for (x, y), (dx, dy) in grid.items() if y == 0)
    if not any(all(grid.get((x, y)) == (1, 1) for x in range(width))
               for y in range(header_end, height)):
        return None
    tags = ["<table>"]
    for y, row in enumerate(rows):
        cells = []
        for x, txt in enumerate(row):
            if (x, y) not in grid:
                continue
            dx, dy = grid[x, y]
            tag = "th" if y == 0 else "td"
            attrs = (f' colspan="{dx}"' if dx > 1 else '') + (f' rowspan="{dy}"' if dy > 1 else '')
            cells.append(f"<{tag}{attrs}>{html.escape(txt, quote=False)}</{tag}>")
        if not cells:
            return None
        tags.append("<tr>" + "".join(cells) + "</tr>")
    return "\n".join(tags + ["</table>"])


def _extract_tables_cascade(
    page,
    header_renderings=None,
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

    small_type = _small_type_y_settings(page)
    for name, settings, is_borderless in strategies:
        # Do not change the word clustering used for borderless detection.
        text_settings = {}
        if small_type and name in ("lines", "lines_strict"):
            settings = {**settings, **small_type}
            text_settings["y_tolerance"] = small_type["text_y_tolerance"]
        try:
            finder = page.debug_tablefinder(table_settings=settings)
            tbl_objs = finder.tables
        except Exception:
            _ocr.error("extract_tables_cascade")
            continue
        parsed: list[tuple[list[list[str]], list[float], str, tuple[float, float, float, float]]] = []
        total_score = 0.0
        for tobj in tbl_objs:
            if name == "lines":
                try:
                    tobj = _recover_outer_columns(page, finder, tobj)
                except (ValueError, TypeError, AttributeError):
                    _ocr.error("table_outer_columns")
            rows, x_edges = _extract_clean_table_from_obj(tobj, **text_settings)
            sc = _score_table_candidate(rows, is_borderless=is_borderless)
            if sc > 0:
                raw_bb = getattr(tobj, "bbox", None) or (0.0, 0.0, float(page.width), float(page.height))
                bbox = (float(raw_bb[0]), float(raw_bb[1]), float(raw_bb[2]), float(raw_bb[3]))
                parsed.append((rows, x_edges, name, bbox))
                if header_renderings is not None and name in ("lines", "lines_strict"):
                    rendered = _multirow_header_html(tobj, rows)
                    if rendered:
                        header_renderings[name, bbox] = rendered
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
        _ocr.error("extract_outside_table_lines")
        return []
    out.sort(key=lambda item: item[0])
    return out


def _rows_to_gfm_table(rows: list[list[str]]) -> str:
    """Format extracted table rows as a standard GitHub-Flavored Markdown table."""
    if not rows:
        return ""
    ncol = max(len(r) for r in rows)
    if ncol == 0:
        return ""

    def _fmt(row: list[str]) -> str:
        cells = [
            re.sub(r"\s+", " ", (row[i] if i < len(row) else "")).replace("|", "\\|").strip()
            for i in range(ncol)
        ]
        return "| " + " | ".join(cells) + " |"

    lines = [_fmt(rows[0]), "| " + " | ".join("---" for _ in range(ncol)) + " |"]
    for r in rows[1:]:
        lines.append(_fmt(r))
    return "\n".join(lines)


def _picture_may_be_plot(page, boxes, tables):
    """Find a possible plot, never a confirmed chart, from native page geometry."""
    import pymupdf
    classes = {b.get("class") for b in boxes}
    if "picture" not in classes or "table" in classes or page.rotation:
        return False
    pictures = [pymupdf.Rect(b["bbox"]) for b in boxes if b.get("class") == "picture" and b.get("bbox")]
    if tables:
        # Gridlines inside a single captioned illustration can resemble ruled cells.
        if "caption" not in classes or not all(
                t["extraction_strategy"] in ("lines", "lines_strict") for t in tables):
            return False
        return any(all(pymupdf.Rect(t["table_bbox"]) in rect for t in tables) for rect in pictures)
    if "caption" in classes:
        return False  # handled by the ordinary captioned-graphic route
    numbers = [(pymupdf.Rect(w[:4]), w[4]) for w in page.get_text("words")
               if re.fullmatch(r"[−+\-]?[0-9]+(?:[.,][0-9]+)*%?", w[4])]
    return any(len({s for box, s in numbers if box in rect}) >= 2 for rect in pictures)


def _probe_native_plot(path, pno, password, classification):
    """Preserve native output unless the VLM actually parsed a chart, with readable data."""
    charts = set()
    try:
        md, tables, hdr, confs, _, _ = _extract_scanned_paddleocr_vl_pages(
            path, [pno], password, "never", preprocess_scanned=False, confirmed_charts=charts)
        body = re.sub(r"^##\s*Page\s+\d+\s*", "", md.get(pno, "")).strip()
        rejection = _layout_rejection(body, int(classification.get("readable_chars") or 0),
                                      False, pno not in charts or not tables)
        if not rejection:
            return md, tables, hdr, confs
        _ocr.event("layout", "rejected", page=pno, reason=rejection)
    except Exception:
        _ocr.error("plot_probe")
    return None


def _extract_digital_pages(
    pdf_path: Path,
    page_numbers: list[int],
    password: str | None,
    missing_structures: dict[int, str] | None = None,
    header_tables: dict | None = None,
    plot_candidates: set[int] | None = None,
    recovered_pages: set[int] | None = None,
) -> tuple[dict[int, str], dict[int, str], list[dict[str, Any]]]:
    """Extract text & tables from selected 1-based digital pages using pdfplumber + PyMuPDF 2.0 native layout."""
    import pdfplumber
    try:
        from pdfplumber.utils.exceptions import PdfminerException
    except ImportError:
        # Older pdfplumber versions do not wrap interpreter errors.
        PdfminerException = ()

    page_md: dict[int, str] = {}
    page_headers: dict[int, str] = {}
    tables_out: list[dict[str, Any]] = []
    non_table_pages: list[int] = []
    raw_txt_by_page: dict[int, str] = {}

    open_kwargs: dict[str, Any] = {}
    if password is not None:
        open_kwargs["password"] = password

    with pdfplumber.open(str(pdf_path), **open_kwargs) as pdf:
        for pno in page_numbers:
            raw_page = pdf.pages[pno - 1]
            work_page = raw_page
            try:
                try:
                    needs_dedupe = _needs_dedupe(raw_page)
                except PdfminerException as exc:
                    # A malformed resource can prevent PDFMiner from building
                    # the page layout even when MuPDF reads the native text.
                    # Recover only this page and keep all neighboring tables.
                    _ocr.error("pdfplumber_layout", exc)
                    import pymupdf
                    with pymupdf.open(str(pdf_path)) as native:
                        if native.needs_pass and password is not None:
                            native.authenticate(password)
                        pg = native[pno - 1]
                        fallback = _clean_text_quality(pg.get_text("text", sort=True) or "").strip()
                        if not fallback:
                            fallback = _clean_text_quality(pg.get_text("text", sort=False) or "").strip()
                    if not fallback:
                        raise
                    page_md[pno] = f"## Page {pno}\n\n{fallback}"
                    page_headers[pno] = " | ".join(fallback.splitlines()[:3])[:220]
                    if recovered_pages is None:
                        _ocr.event("page", "selected", page=pno, engine="pymupdf_native_recovery")
                    else:
                        # The layout fallback caller owns the single final selection event.
                        recovered_pages.add(pno)
                    continue
                if needs_dedupe:
                    work_page = raw_page.dedupe_chars(tolerance=1)

                # Extract tables via automatic strategy cascade (with bboxes, sorted top-to-bottom)
                header_renderings = {}
                extracted_tbls = _extract_tables_cascade(work_page, header_renderings if header_tables is not None else None)

                # Extract narrative text (with multi-column gutter detection when page has no tables)
                txt = ""
                if not extracted_tbls:
                    gutters = _detect_multicolumn_gutters(work_page)
                    if gutters:
                        col_texts: list[str] = []
                        _, top, _, bottom = work_page.bbox
                        for x0, x1 in gutters:
                            cropped = work_page.crop((x0, top, x1, bottom))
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
                if extracted_tbls:
                    # Assemble outside lines + structured Markdown tables in exact top-to-bottom reading order
                    blocks: list[tuple[float, str]] = []
                    for l_top, _l_bot, l_txt in outside_lines:
                        if l_txt.strip():
                            blocks.append((float(l_top), l_txt.strip()))
                    for rows, _xe, _sn, bbox in extracted_tbls:
                        gfm = _rows_to_gfm_table(rows)
                        if header_tables is not None and gfm and (_sn, bbox) in header_renderings:
                            header_tables.setdefault(pno, []).append((gfm, header_renderings[_sn, bbox]))
                        if gfm:
                            blocks.append((float(bbox[1]), gfm))
                    blocks.sort(key=lambda b: b[0])
                    assembled = "\n\n".join(b[1] for b in blocks).strip()
                    page_md[pno] = f"## Page {pno}\n\n{assembled or txt}"
                    # If a digital page has substantial prose alongside only a small bordered table
                    # (e.g. 2-column academic/legal prose with an inset box), still allow official
                    # PyMuPDF 2.0 Layout to restore clean multi-column reading order while keeping
                    # pdfplumber's structured table rows in tables.json.
                    p_area = max(1.0, float(work_page.width) * float(work_page.height))
                    tbl_area = sum(
                        max(0.0, float(bb[2]) - float(bb[0])) * max(0.0, float(bb[3]) - float(bb[1]))
                        for bb in table_bboxes
                    )
                    out_chars = sum(len(t) for _, _, t in outside_lines)
                    if out_chars >= 1200 and (tbl_area / p_area) < 0.50:
                        non_table_pages.append(pno)
                        raw_txt_by_page[pno] = assembled or txt
                else:
                    non_table_pages.append(pno)
                    raw_txt_by_page[pno] = txt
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
                    _ocr.error("extract_digital_pages")
                try:
                    raw_page.flush_cache()
                    raw_page.close()
                except Exception:
                    _ocr.error("extract_digital_pages")

    # Official PyMuPDF 2.0+ native layout pass on prose / prose-dominant digital pages:
    # activates pymupdf.layout ONNX detector to restore true multi-column reading order &
    # exclude running headers, footers, and footnotes (matching official PaddleOCR-VL-1.8 labels).
    if non_table_pages:
        try:
            try:
                import pymupdf.layout  # noqa: F401
            except Exception:
                _ocr.error("extract_digital_pages")
            import pymupdf

            if hasattr(pymupdf.Document, "to_markdown"):
                doc = pymupdf.open(str(pdf_path))
                try:
                    if doc.needs_pass and password is not None:
                        doc.authenticate(password)
                    chunks = doc.to_markdown(
                        pages=[p - 1 for p in non_table_pages],
                        header=False,
                        footer=False,
                        use_ocr=False,
                        page_chunks=True,
                    )
                    if isinstance(chunks, list) and len(chunks) == len(non_table_pages):
                        for pno, ch in zip(non_table_pages, chunks):
                            raw_ch = str(ch.get("text") or "") if isinstance(ch, dict) else ""
                            # Reuse the native layout pass: a text-only extraction cannot
                            # represent a detected table or plotted numerical series.
                            if missing_structures is not None and isinstance(ch, dict):
                                classes = {box.get("class") for box in ch.get("page_boxes", [])
                                           if isinstance(box, dict)}
                                if "table" in classes:
                                    missing_structures[pno] = "native_table_not_extracted"
                                elif "picture" in classes and "caption" in classes:
                                    missing_structures[pno] = "captioned_graphic"
                                if plot_candidates is not None and "picture" in classes:
                                    try:
                                        page_tables = [t for t in tables_out if t["page"] == pno]
                                        if _picture_may_be_plot(doc[pno-1], ch["page_boxes"], page_tables):
                                            plot_candidates.add(pno)
                                    except Exception:
                                        _ocr.error("plot_geometry")
                            # Strip footnote-classified spans via official PyMuPDF Layout page_boxes
                            # (aligns digital chrome removal with official PaddleOCR-VL-1.8 defaults).
                            if raw_ch and isinstance(ch, dict):
                                fn_spans: list[tuple[int, int]] = []
                                for bx in ch.get("page_boxes") or []:
                                    if isinstance(bx, dict) and bx.get("class") == "footnote":
                                        pos = bx.get("pos")
                                        if isinstance(pos, (list, tuple)) and len(pos) == 2:
                                            s0, s1 = int(pos[0]), int(pos[1])
                                            if 0 <= s0 < s1 <= len(raw_ch):
                                                fn_spans.append((s0, s1))
                                if fn_spans:
                                    fn_spans.sort(reverse=True)
                                    for s0, s1 in fn_spans:
                                        raw_ch = raw_ch[:s0] + raw_ch[s1:]
                            md_txt = _clean_text_quality(raw_ch.strip())
                            # Strip picture-text placeholder comments that leak raw OCR noise
                            md_txt = re.sub(r"<!--\s*(?:Start|End)\s+of\s+picture\s+text\s*-->", "", md_txt).strip()
                            plain_md = re.sub(r"[#*_`>|~]", "", md_txt)
                            base_txt = raw_txt_by_page.get(pno, "")
                            # Universal completeness guard: keep PyMuPDF 2.0 layout only if it preserves text volume
                            if md_txt and len(plain_md.strip()) >= max(40, int(len(base_txt) * 0.55)):
                                page_md[pno] = f"## Page {pno}\n\n{md_txt}"
                finally:
                    doc.close()
        except Exception:
            _ocr.error("extract_digital_pages")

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


_ORI_SESSION = None
_ORI_CHECKED = False
_PSI_SESSION = None
_PSI_CFG: dict[str, Any] | None = None
_PSI_CHECKED = False


def _find_page_script_id_model() -> tuple[Path, Path] | None:
    """Locate official davanstrien/page-script-id ONNX model + config.json (Apache-2.0, 10.1 MB)."""
    cache_root = Path(os.environ.get("XDG_CACHE_HOME") or (Path.home() / ".cache"))
    dirs = [
        cache_root / "rapid_doc" / "models" / "page_script_id",
        Path.home() / ".cache" / "rapid_doc" / "models" / "page_script_id",
    ]
    for d in dirs:
        mp = d / "model.onnx"
        cp = d / "config.json"
        if mp.is_file() and mp.stat().st_size > 1_000_000 and cp.is_file():
            return mp, cp
    return None


def _detect_page_scripts_bgr(bgr) -> dict[str, float] | None:
    """Run official davanstrien/page-script-id ONNX classifier on a BGR image.

    Follows official config.json + example.py preprocessing verbatim:
    - Greyscale conversion; pad non-square/compact crops onto a white square (--pad) before resizing.
    - Bilinear resize to 640x640, float32 in 0..255 (ImageNet norm + temp=1.15 + sigmoid baked in ONNX).
    Returns dict mapping ISO-15924 script code (e.g. 'Taml', 'Latn') -> calibrated probability, or None.
    """
    global _PSI_SESSION, _PSI_CFG, _PSI_CHECKED
    if not _PSI_CHECKED:
        _PSI_CHECKED = True
        found = _find_page_script_id_model()
        if found is not None:
            try:
                import onnxruntime as ort

                mp, cp = found
                cfg_all = json.loads(cp.read_text(encoding="utf-8"))
                _PSI_CFG = cfg_all.get("inference") or {}
                so = ort.SessionOptions()
                so.intra_op_num_threads = min(4, _MAX_THREADS)
                so.inter_op_num_threads = 1
                _PSI_SESSION = ort.InferenceSession(str(mp), sess_options=so, providers=["CPUExecutionProvider"])
            except Exception:
                _ocr.error("detect_page_scripts_bgr")
                _PSI_SESSION = None
                _PSI_CFG = None
    if _PSI_SESSION is None or not _PSI_CFG:
        return None
    try:
        import cv2
        import numpy as np
        from PIL import Image

        gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY) if bgr.ndim == 3 else bgr
        pil_g = Image.fromarray(gray, mode="L")
        w, h = pil_g.size
        size = int(_PSI_CFG.get("input_size", 640))
        # Official README guidance: pad text-block/wide/compact crops onto a white square before resizing
        if (max(w, h) / max(1, min(w, h)) > 1.8) or (min(w, h) < 350):
            s = max(w, h)
            canvas = Image.new("L", (s, s), 255)
            canvas.paste(pil_g, ((s - w) // 2, (s - h) // 2))
            pil_g = canvas
        pil_g = pil_g.resize((size, size), Image.Resampling.BILINEAR)
        x = np.asarray(pil_g, dtype=np.float32)[None]
        out_name = str(_PSI_CFG.get("onnx_output_name", "probabilities"))
        in_name = str(_PSI_CFG.get("onnx_input_name", "grey"))
        probs = _PSI_SESSION.run([out_name], {in_name: x})[0][0]
        scripts = list(_PSI_CFG.get("scripts") or [])
        return {scripts[i]: float(probs[i]) for i in range(min(len(scripts), len(probs)))}
    except Exception:
        _ocr.error("detect_page_scripts_bgr")
        return None


def _doxapy_wolf_binarize_pil(pil_img):
    """Adaptive Wolf binarization via DoxaPy (C++ SIMD) for faded/shadowed low-confidence scans."""
    try:
        import doxapy
        import numpy as np
        from PIL import Image

        gray = np.array(pil_img.convert("L"), dtype=np.uint8, copy=True)
        h, w = gray.shape[:2]
        if min(h, w) < 20:
            return None
        win = int(min(75, max(15, (min(h, w) // 4) | 1)))
        binary = doxapy.to_binary(doxapy.Binarization.Algorithms.WOLF, gray, {"window": win, "k": 0.2})
        return Image.fromarray(np.asarray(binary, dtype=np.uint8))
    except Exception:
        _ocr.error("doxapy_wolf_binarize_pil")
        return None


def _find_rapid_orientation_model() -> Path | None:
    """Locate official PaddleOCR PP-LCNet_x1_0_doc_ori ONNX model if cached locally."""
    candidates = [
        Path.home() / ".cache" / "rapid_doc" / "models" / "rapid_orientation.onnx",
        Path(os.environ.get("XDG_CACHE_HOME", str(Path.home() / ".cache"))) / "rapid_doc" / "models" / "rapid_orientation.onnx",
    ]
    for p in candidates:
        if p.is_file() and p.stat().st_size > 100_000:
            return p
    return None


def _detect_orientation_degrees(bgr) -> int:
    """Detect 90/180/270-degree CW rotation needed to make a page upright.

    Primary: official PP-LCNet_x1_0_doc_ori neural document orientation classifier (rapid_orientation.onnx)
    which handles math formulas, tables, and sparse scans cleanly without false 180-degree flips.
    """
    global _ORI_SESSION, _ORI_CHECKED
    import cv2
    import numpy as np

    if not _ORI_CHECKED:
        _ORI_CHECKED = True
        ori_path = _find_rapid_orientation_model()
        if ori_path is not None:
            try:
                import onnxruntime as ort

                so = ort.SessionOptions()
                so.intra_op_num_threads = min(4, _MAX_THREADS)
                so.inter_op_num_threads = 1
                _ORI_SESSION = ort.InferenceSession(
                    str(ori_path), sess_options=so, providers=["CPUExecutionProvider"]
                )
            except Exception:
                _ocr.error("detect_orientation_degrees")
                _ORI_SESSION = None

    if _ORI_SESSION is not None:
        try:
            rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
            resized = cv2.resize(rgb, (224, 224), interpolation=cv2.INTER_LINEAR)
            arr = resized.astype(np.float32) / 255.0
            mean = np.array([0.485, 0.456, 0.406], dtype=np.float32)
            std = np.array([0.229, 0.224, 0.225], dtype=np.float32)
            arr = ((arr - mean) / std).transpose(2, 0, 1)[None, ...]
            inp_name = _ORI_SESSION.get_inputs()[0].name
            out = _ORI_SESSION.run(None, {inp_name: arr})[0][0]
            if float(np.min(out)) < 0.0 or float(np.max(out)) > 1.01:
                ex = np.exp(out - np.max(out))
                probs = ex / np.sum(ex)
            else:
                probs = out
            idx = int(np.argmax(probs))
            prob = float(probs[idx])
            pred_cw = (0, 90, 180, 270)[idx]
            if pred_cw in (90, 180, 270) and prob >= 0.75:
                # Model predicts current clockwise orientation; return CW rotation needed to restore upright.
                return (360 - pred_cw) % 360
            return 0
        except Exception:
            _ocr.error("detect_orientation_degrees")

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

    uvdoc_count = 0
    rotated_map: dict[int, int] = {}
    any_modified = False

    # First pass in batches: render, inspect orientation & warp; save processed pages to a fresh PDF via pymupdf
    with pymupdf.open(str(pdf_path)) as doc, pymupdf.open() as out_doc:
        if doc.is_encrypted:
            doc.authenticate(password or "")
        for b_start in range(0, len(page_numbers), batch_size):
            batch = page_numbers[b_start : b_start + batch_size]
            for pno in batch:
                page = doc[pno - 1]
                rect = page.rect
                max_pt = max(float(rect.width), float(rect.height), 1.0)
                # Preserve native pixel resolution on single-image scanned pages (never upscale & blur);
                # otherwise target ~250 DPI while capping rendered max dimension <= 3000px for bounded RAM.
                imgs = page.get_images(full=True)
                if len(imgs) == 1 and imgs[0][2] > 0 and imgs[0][3] > 0:
                    native_max = min(3000.0, float(max(imgs[0][2], imgs[0][3])))
                    scale = min(250.0 / 72.0, native_max / max_pt)
                else:
                    scale = min(250.0 / 72.0, 3000.0 / max_pt)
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
                        _ocr.error("preprocess_scanned_range_to_pdf")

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

        if any_modified or (unwarp_mode != "never" and len(page_numbers) < len(doc)):
            out_doc.save(str(out_pdf_path), deflate=True)
            return True, uvdoc_count, rotated_map
        return False, 0, rotated_map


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


def _ocr_prose_noise_ratio(md_text: str) -> tuple[float, int]:
    """Universal OCR readability check for scanned Latin/prose pages (excludes HTML tables & LaTeX math).

    Returns (noisy_token_ratio, total_prose_tokens). Flags archival/handwritten/degraded OCR where
    classical CTC recognizers report inflated layout/span scores while outputting garbled fragments
    such as embedded punctuation inside words ("S'erved", "arls/28)"), mixed letter-digit noise,
    or runs of isolated single-letter fragments ("o g", "a l e").
    """
    body = re.sub(r"^##\s*Page\s+\d+\s*", "", md_text or "").strip()
    body = re.sub(r"<table\b.*?</table>", " ", body, flags=re.S | re.I)
    body = re.sub(r"\$\$.*?\$\$", " ", body, flags=re.S)
    body = re.sub(r"\$[^$\n]{1,200}\$", " ", body)
    tokens = [t for t in re.split(r"\s+", body) if t]
    if not tokens:
        return 1.0, 0
    bad = 0
    single_non_word = 0
    for tok in tokens:
        core = tok.strip(".,;:!?\"'()[]{}—–-")
        if not core:
            continue
        if len(core) == 1:
            if core.lower() not in ("a", "i") and not core.isdigit():
                single_non_word += 1
            continue
        # Embedded punctuation/symbols inside letters (excluding normal contractions/hyphens/slashes/decimals)
        if re.search(r"[A-Za-z][|¦~`^\\/_@#*][A-Za-z]", core):
            bad += 1
            continue
        # Uppercase letter inside lowercase word (e.g. "TRosevelt", "S'erved", "Byigade" OCR artifacts)
        if re.search(r"[a-z][A-Z]", core) and not re.fullmatch(r"(?:Mc|Mac|O')[A-Z][a-z]+", core):
            bad += 1
            continue
        # Stray apostrophe immediately after 1-2 uppercase/lowercase letters other than common English prefixes
        if re.search(r"^[A-Za-z]'[a-z]{3,}$", core) and core[0].lower() not in ("o", "d", "l"):
            bad += 1
            continue
        # Mixed letters and digits in non-identifier short tokens (e.g. "221914" is digits only, "1l0O" is mixed)
        if re.search(r"[A-Za-z]", core) and re.search(r"\d", core) and len(core) <= 8:
            if not re.fullmatch(r"(?:1st|2nd|3rd|\d+th|[A-Z]{1,4}\d{1,5}|\d{1,3}[a-z]{1,2})", core, re.I):
                bad += 1
                continue
        # All-letter token with zero vowels (excluding common short acronyms <= 4 uppercase letters)
        if core.isalpha() and len(core) >= 3 and not re.search(r"[aeiouyAEIOUY]", core):
            if not (core.isupper() and len(core) <= 5):
                bad += 1
                continue
        # Excessive non-alphanumeric symbol density inside a token
        sym_cnt = sum(1 for ch in core if not ch.isalnum() and ch not in ("-", "'", ".", ",", "/", ":"))
        if sym_cnt >= 2:
            bad += 1
            continue
    # Isolated single-letter fragments only count as noise when unusually dense (>= 8% of page tokens)
    if single_non_word >= max(4, int(len(tokens) * 0.06)):
        bad += single_non_word
    return bad / max(1, len(tokens)), len(tokens)


def _grid_looks_like_numeric_ledger(grid_rows: list[list[str]]) -> bool:
    """Universal tabular-ledger guard: True ONLY when a reconstructed box-grid has strong numeric/date column density."""
    if len(grid_rows) < 4:
        return False
    data_rows = grid_rows[1:]
    total_non_empty = 0
    tabular_cells = 0
    rows_with_num = 0
    for row in data_rows:
        row_has_num = False
        for cell in row:
            cs = str(cell or "").strip()
            if not cs:
                continue
            total_non_empty += 1
            if _COLLAPSED_AMT_RE.search(cs) or _COLLAPSED_DATE_RE.search(cs) or re.fullmatch(r"[-+]?\$?[\d,]+(?:\.\d+)?%?", cs):
                tabular_cells += 1
                row_has_num = True
        if row_has_num:
            rows_with_num += 1
    if total_non_empty < 8:
        return False
    return (tabular_cells / total_non_empty) >= 0.35 and (rows_with_num / len(data_rows)) >= 0.50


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

    bgr = cv2.imread(str(img_path))
    if bgr is None:
        raise RuntimeError(f"Could not read image file: {img_path}")
    bgr = _cap_image_dimensions(bgr, max_dim=3000)

    rot = _detect_orientation_degrees(bgr)
    if rot:
        bgr = _rotate_bgr(bgr, rot)

    eff_lang = lang
    if eff_lang == "auto":
        # Universal script detection via davanstrien/page-script-id ONNX (multi-label 21 scripts, 33 ms/page)
        eff_lang = "en"
        psi_probs = _detect_page_scripts_bgr(bgr)
        if psi_probs is not None and float(psi_probs.get("Taml", 0.0)) >= 0.50:
            eff_lang = "ta"

    tables_out: list[dict[str, Any]] = []
    warnings: list[str] = []
    ocr_conf: float | None = None
    md_text = "## Page 1"
    page_headers: dict[int, str] = {1: ""}
    vlm_ready = bool(os.environ.get("CYBERARC_VLM_FALLBACK_URL", "").strip())

    # Tier-2 Sole Default OCR Engine: Official PaddleOCR-VL-1.8 (109 languages incl. English + Tamil + tables + math)
    pvl_handled = False
    if _paddleocr_vl_available():
        try:
            ih, iw = bgr.shape[:2]
            use_layout = (ih >= 220 and iw >= 220)
            p_mds = _paddleocr_vl_predict(bgr=bgr, use_layout_detection=use_layout, timeout_s=120.0)
            p_body = (p_mds[0] if p_mds else "").strip()
            if (not p_body) and use_layout:
                p_mds = _paddleocr_vl_predict(bgr=bgr, use_layout_detection=False, timeout_s=120.0)
                p_body = (p_mds[0] if p_mds else "").strip()

            degen = _text_has_vlm_degeneration(p_body)
            tamil_drop = False
            if eff_lang == "ta":
                ta_chars = len(TAMIL_UNICODE_RE.findall(p_body))
                ns_chars = len(re.sub(r"\s+", "", p_body))
                tamil_drop = (ns_chars == 0) or ((ta_chars / float(ns_chars)) < 0.15)

            if (degen or tamil_drop) and vlm_ready:
                v_txt, v_conf = _vlm_fallback_ocr_bgr(bgr)
                if v_txt.strip() and not _text_has_vlm_degeneration(v_txt):
                    p_body = v_txt.strip()
                    ocr_conf = v_conf
                    degen = False
                    warnings.append("Rescued noisy/degenerated image via Tier-3 Vision LLM.")

            if p_body:
                md_text = f"## Page 1\n\n{p_body}"
                if ocr_conf is None:
                    ocr_conf = 0.92 if not degen else 0.55
                plain_lines = [
                    re.sub(r"<[^>]+>", " ", l).strip()
                    for l in p_body.splitlines()
                    if l.strip() and not l.strip().lower().startswith(("<table", "<tr", "<td", "<th", "</"))
                ]
                plain_lines = [l for l in plain_lines if l]
                page_headers[1] = " | ".join(plain_lines[:3])[:220]
                tables_out = _parse_vlm_tables(p_body, 1, page_headers[1])
                for t in tables_out:
                    t["extraction_strategy"] = "paddleocr_vl18"
                if tables_out:
                    _stitch_multipage_tables(tables_out)
                pvl_handled = True
        except Exception as exc:
            _ocr.error("extract_standalone_image")
            warnings.append(f"PaddleOCR-VL-1.8 unavailable ({type(exc).__name__}).")

    if not pvl_handled:
        if vlm_ready:
            v_txt, v_conf = _vlm_fallback_ocr_bgr(bgr)
            if v_txt.strip():
                md_text = f"## Page 1\n\n{v_txt.strip()}"
                ocr_conf = v_conf
                plain_lines = [l.strip() for l in v_txt.splitlines() if l.strip()]
                page_headers[1] = " | ".join(plain_lines[:3])[:220]
                tables_out = _parse_vlm_tables(v_txt, 1, page_headers[1])
                for t in tables_out:
                    t["extraction_strategy"] = "vlm_fallback"
                warnings.append("PaddleOCR-VL-1.8 unavailable; extracted via Tier-3 Vision LLM.")
        else:
            warnings.append(
                "PaddleOCR-VL-1.8 service unavailable; start paddleocr_vl_service.py on 127.0.0.1:8119."
            )

    low_conf = (ocr_conf is not None and ocr_conf < 0.70)
    if low_conf:
        warnings.append(f"Low OCR confidence ({ocr_conf:.2f} < 0.70); verify critical values visually.")

    metadata = {
        "source_file": str(img_path),
        "source_type": "image",
        "mode": f"image_paddleocr_vl18_{eff_lang}" if pvl_handled else f"image_vlm_{eff_lang}",
        "num_pages": 1,
        "password_status": "none",
        "lang": eff_lang,
        "page_stats": [{
            "page": 1,
            "mode": "ocr",
            "reason": "standalone_image_paddleocr_vl18" if pvl_handled else "standalone_image_fallback",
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
            _ocr.error("build_pages_fts_db")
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
        _ocr.error("build_pages_fts_db")
        return None


def main() -> None:
    _ocr.reset()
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
        digital_layout_pages = [c["page"] for c in classifications if c["route"] == "digital_layout"]
        ocr_pages = [c["page"] for c in classifications if c["route"] == "ocr"]

        # Strict FR-6.2 --no-ocr mode keeps all digital pages on pure PyMuPDF/pdfplumber
        if args.no_ocr and digital_layout_pages:
            digital_pages = sorted(set(digital_pages + digital_layout_pages))
            digital_layout_pages = []

        page_md: dict[int, str] = {}
        page_headers: dict[int, str] = {}
        all_tables: list[dict[str, Any]] = []
        ocr_confs: dict[int, float | None] = {}
        extra_warnings: dict[int, list[str]] = {}
        uvdoc_pages = 0
        rotated_pages: dict[int, int] = {}

        pvl_active = (not args.no_ocr) and _paddleocr_vl_available()
        ledger_gate_info: dict[str, Any] | None = None
        hybrid_image_pages: set[int] = set()
        missing_structures: dict[int, str] = {}
        structure_candidates: set[int] = set()
        header_tables: dict = {}
        plot_candidates: set[int] = set()

        if digital_pages:
            d_md, d_hdrs, d_tbls = _extract_digital_pages(in_path, digital_pages, used_password, missing_structures,
                                                         header_tables, plot_candidates if pvl_active else None)
            # Post-Tier-1 universal broken/booktabs table escalation:
            # 1) If pdfplumber extracted a sparse/misaligned table (>40% blank cells across >=4 rows x >=3 cols)
            #    on a non-full-grid page (drawing_count < 150) while PaddleOCR-VL-1.8 is active, escalate to Tier-2.
            # 2) If pdfplumber found NO bordered (lines/lines_strict) table on a page that visually has classic
            #    booktabs geometry (wide horizontal rules >= 2, tall vertical rules < 2, and >= 3 multi-column
            #    numeric span rows), escalate to Tier-2. Full-grid digital PDFs with clean bordered tables stay Tier-1.
            escalated_sparse: set[int] = set()
            hybrid_image_pages: set[int] = set()
            if pvl_active:
                cls_by_p = {c["page"]: c for c in classifications}
                for tp, body in d_md.items():
                    if re.search(r"\(cid:\d+\)", body):
                        escalated_sparse.add(tp)
                        missing_structures[tp] = "unmapped_native_glyphs"
                bordered_pages: set[int] = set()
                heuristic_tbl_pages: set[int] = set()
                for t in d_tbls:
                    tp = int(t.get("page") or 0)
                    strat = str(t.get("extraction_strategy") or "")
                    dc = int((cls_by_p.get(tp) or {}).get("drawing_count") or 0)
                    trows = t.get("rows") or []
                    tcols = int(t.get("col_count") or 0)
                    tot_c = len(trows) * max(1, tcols)
                    ne_c = sum(1 for r in trows for c in r if str(c or "").strip())
                    dens = (ne_c / float(tot_c)) if tot_c > 0 else 1.0
                    if strat in ("lines", "lines_strict") and dens >= 0.60:
                        bordered_pages.add(tp)
                    elif strat in ("text_lines", "text_text"):
                        heuristic_tbl_pages.add(tp)
                    if dc < 150 and len(trows) >= 4 and tcols >= 3 and dens < 0.60:
                        escalated_sparse.add(tp)

                # Universal heuristic-table escalation: when pdfplumber only found whitespace-guessed
                # horizontal-only/borderless tables (`text_lines` / `text_text`, zero vertical grid lines),
                # escalate to PaddleOCR-VL-1.8 so columns are neither mis-split nor falsely tabulated.
                # Clean bordered digital tables (`lines`/`lines_strict`) stay 100% on fast Tier-1.
                for tp in heuristic_tbl_pages:
                    if tp not in bordered_pages:
                        escalated_sparse.add(tp)

                # Never discard a native ruled table for a speculative graphic.
                structure_candidates = {p for p, reason in missing_structures.items()
                                        if reason != "unmapped_native_glyphs"} - {int(t["page"]) for t in d_tbls}
                escalated_sparse.update(structure_candidates)

                # Check remaining non-bordered digital pages for:
                # (a) hybrid embedded screenshots/raster tables (>=25% page area + sparse digital text <700 chars)
                # (b) unruled/booktabs tables missed by pdfplumber
                cand_booktabs = [p for p in digital_pages if p not in bordered_pages and p not in escalated_sparse]
                if cand_booktabs:
                    try:
                        import pymupdf

                        _bdoc = pymupdf.open(str(in_path))
                        try:
                            if _bdoc.needs_pass and used_password is not None:
                                _bdoc.authenticate(used_password)
                            for tp in cand_booktabs:
                                pg = _bdoc[tp - 1]
                                pw, ph = float(pg.rect.width or 0.0), float(pg.rect.height or 0.0)
                                if pw <= 10.0 or ph <= 10.0:
                                    continue
                                native_rc = int((cls_by_p.get(tp) or {}).get("readable_chars") or 0)
                                if native_rc < 700:
                                    max_img_cov = 0.0
                                    for im_info in pg.get_images(full=True) or []:
                                        for ir in pg.get_image_rects(im_info[0]) or []:
                                            cov = (max(0.0, float(ir.width)) * max(0.0, float(ir.height))) / (pw * ph)
                                            if cov > max_img_cov:
                                                max_img_cov = cov
                                    if max_img_cov >= 0.25:
                                        hybrid_image_pages.add(tp)
                                        escalated_sparse.add(tp)
                                        continue
                                drs = pg.get_drawings() or []
                                wh = sum(1 for d in drs if d.get("rect") and float(d["rect"].width) >= 0.35 * pw and float(d["rect"].height) <= 3.5)
                                tv = sum(1 for d in drs if d.get("rect") and float(d["rect"].height) >= 0.08 * ph and float(d["rect"].width) <= 3.5)
                                if wh >= 2 and tv < 2:
                                    # Count multi-column numeric rows using individual spans (catches merged table blocks)
                                    y_spans: dict[int, list[tuple[float, float, str]]] = {}
                                    for blk in (pg.get_text("dict") or {}).get("blocks") or []:
                                        if blk.get("type") != 0:
                                            continue
                                        for ln in blk.get("lines") or []:
                                            for sp in ln.get("spans") or []:
                                                st = str(sp.get("text") or "").strip()
                                                if not st:
                                                    continue
                                                sx0, sy0, sx1, sy1 = sp["bbox"]
                                                yk = int(round((((sy0 + sy1) * 0.5) / ph) / 0.016))
                                                y_spans.setdefault(yk, []).append((sx0 / pw, sx1 / pw, st))
                                    num_mc_rows = 0
                                    for rcells in y_spans.values():
                                        if len(rcells) >= 3:
                                            rcells.sort(key=lambda c: c[0])
                                            dcols = 1
                                            px1 = rcells[0][1]
                                            for cx0, cx1, _ in rcells[1:]:
                                                if cx0 - px1 >= 0.012:
                                                    dcols += 1
                                                    px1 = cx1
                                            if dcols >= 3 and any(re.search(r"\d", c[2]) for c in rcells):
                                                num_mc_rows += 1
                                    if num_mc_rows >= 3:
                                        escalated_sparse.add(tp)
                        finally:
                            _bdoc.close()
                    except Exception:
                        _ocr.error("main")
            for tp in sorted(plot_candidates - escalated_sparse):
                info = cls_by_p[tp]
                if not info.get("drawing_count") or not _paddleocr_vl_service_url():
                    continue
                probe = _probe_native_plot(in_path, tp, used_password, info)
                if not probe:
                    _ocr.event("page", "selected", page=tp, engine="native")
                    continue
                pm, pt, ph, pc = probe
                d_md.update(pm)
                d_hdrs.update(ph)
                ocr_confs.update(pc)
                d_tbls = [t for t in d_tbls if t["page"] != tp] + pt
                header_tables.pop(tp, None)
                info.update(route="digital_layout", reason="confirmed_numerical_chart")
                _ocr.event("page", "selected", page=tp, engine="paddleocr_vl18")
            if escalated_sparse:
                digital_pages = [p for p in digital_pages if p not in escalated_sparse]
                for tp in sorted(escalated_sparse):
                    cls_by_p[tp]["route"] = "digital_layout"
                    cls_by_p[tp]["reason"] = missing_structures.get(tp, "complex_native_table_or_image")
                    if tp not in digital_layout_pages:
                        digital_layout_pages.append(tp)
                digital_layout_pages.sort()
                d_tbls = [t for t in d_tbls if int(t.get("page") or 0) not in escalated_sparse]
            page_md.update({p: m for p, m in d_md.items() if p not in escalated_sparse})
            page_headers.update({p: h for p, h in d_hdrs.items() if p not in escalated_sparse})
            all_tables.extend(d_tbls)

        cls_by_page = {c["page"]: c for c in classifications}
        if digital_layout_pages:
            eff_lang = "ch" if args.lang == "ch" else "en"
            vlm_ready = bool(os.environ.get("CYBERARC_VLM_FALLBACK_URL", "").strip())

            # Hard Digital Layout (e.g. embedded TeX/Math): prefer official PaddleOCR-VL-1.8 first
            # (higher LaTeX/table fidelity & 2x faster than general 30B VLM),
            # keeping the universal >=65% native character-loss guard -> PyMuPDF/pdfplumber fallback.
            pvl_dl_handled = False
            if pvl_active:
                try:
                    dl_md: dict[int, str] = {}
                    dl_tbls: list[dict[str, Any]] = []
                    dl_hdrs: dict[int, str] = {}
                    dl_confs: dict[int, float | None] = {}
                    dl_hybrid = [p for p in digital_layout_pages if p in hybrid_image_pages]
                    dl_std = [p for p in digital_layout_pages if p not in hybrid_image_pages]
                    native_rotation = {p: int(cls_by_page[p]["reason"].rsplit("_", 1)[1])
                                       for p in dl_std if cls_by_page[p]["reason"].startswith("rotated_native_")}
                    if dl_std:
                        s1_md, s1_tbls, s1_hdrs, s1_confs, _, _ = _extract_scanned_paddleocr_vl_pages(
                            pdf_path=in_path,
                            page_numbers=dl_std,
                            password=used_password,
                            unwarp_mode="never",
                            preprocess_scanned=False,
                            use_ocr_for_image_block="auto",
                            native_rotation=native_rotation,
                        )
                        rotated_pages.update(native_rotation)
                        dl_md.update(s1_md)
                        dl_tbls.extend(s1_tbls)
                        dl_hdrs.update(s1_hdrs)
                        dl_confs.update(s1_confs)
                    if dl_hybrid:
                        h1_md, h1_tbls, h1_hdrs, h1_confs, _, _ = _extract_scanned_paddleocr_vl_pages(
                            pdf_path=in_path,
                            page_numbers=dl_hybrid,
                            password=used_password,
                            unwarp_mode="never",
                            preprocess_scanned=False,
                            use_ocr_for_image_block=True,
                        )
                        dl_md.update(h1_md)
                        dl_tbls.extend(h1_tbls)
                        dl_hdrs.update(h1_hdrs)
                        dl_confs.update(h1_confs)
                    missing_dl: list[int] = []
                    structured = {int(t["page"]) for t in dl_tbls}
                    for pno in digital_layout_pages:
                        body_dl = re.sub(r"^##\s*Page\s+\d+\s*", "", dl_md.get(pno, "")).strip()
                        c_info = cls_by_page.get(pno) or {}
                        native_readable = int(c_info.get("readable_chars") or 0)
                        rejection = _layout_rejection(body_dl, native_readable, pno in hybrid_image_pages,
                                                      pno in structure_candidates and pno not in structured)
                        if rejection and pno not in structure_candidates and pno not in hybrid_image_pages:
                            retry = _retry_chartless_math(in_path, pno, used_password, body_dl, c_info, rejection)
                            if retry:
                                alt_md, alt_tables, alt_headers, alt_confs = retry
                                dl_md.update(alt_md)
                                dl_hdrs.update(alt_headers)
                                dl_confs.update(alt_confs)
                                dl_tbls = [t for t in dl_tbls if t.get("page") != pno] + alt_tables
                                _ocr.event("layout", "chart_retry_accepted", page=pno)
                                rejection = None
                        if rejection:
                            _ocr.event("layout", "rejected", page=pno, reason=rejection)
                            missing_dl.append(pno)
                        else:
                            _ocr.event("page", "selected", page=pno, engine="paddleocr_vl18")
                    page_md.update(dl_md)
                    page_headers.update(dl_hdrs)
                    ocr_confs.update(dl_confs)
                    all_tables.extend(dl_tbls)
                    if missing_dl:
                        # A rejected rotated-layout pass must not fall back to
                        # the known backwards or sideways original text layer.
                        rescan = [p for p in missing_dl if p in native_rotation]
                        for p in rescan:
                            cls_by_page[p]["route"] = "ocr"
                            cls_by_page[p]["warnings"].append("Retried unreliable rotated text via scan orientation.")
                            rotated_pages.pop(p, None)
                            if p not in ocr_pages:
                                ocr_pages.append(p)
                        digital_layout_pages = [p for p in digital_layout_pages if p not in rescan]
                        stale = [p for p in missing_dl if p not in structure_candidates and p not in rescan]
                        recovered: set[int] = set()
                        fb_md, fb_hdrs, fb_tbls = _extract_digital_pages(
                            in_path, stale, used_password, recovered_pages=recovered
                        ) if stale else ({}, {}, [])
                        for p in missing_dl:
                            if p in rescan:
                                continue
                            if p in structure_candidates:
                                fb_md[p], fb_hdrs[p] = d_md[p], d_hdrs[p]
                            cls_by_page[p]["route"] = "digital"
                            cls_by_page[p]["warnings"].append("Retained native text after layout completeness check.")
                            _ocr.event("page", "selected", page=p,
                                       engine="pymupdf_native_recovery" if p in recovered else "native")
                            ocr_confs.pop(p, None)
                        page_md.update(fb_md)
                        page_headers.update(fb_hdrs)
                        all_tables = [t for t in all_tables if t.get("page") not in set(missing_dl)]
                        all_tables.extend(fb_tbls)
                    pvl_dl_handled = True
                except Exception:
                    _ocr.error("main")
                    pvl_dl_handled = False

            if not pvl_dl_handled:
                # Fallback when PaddleOCR-VL-1.8 is not available: Tier-3 Vision LLM for embedded math,
                # native PyMuPDF/pdfplumber for all remaining digital pages.
                vlm_direct_math_pages = [
                    pno for pno in digital_layout_pages
                    if vlm_ready and (cls_by_page.get(pno) or {}).get("reason") == "embedded_math_formulas"
                ]
                vlm_handled_pages: set[int] = set()
                if vlm_direct_math_pages:
                    try:
                        import cv2
                        import numpy as np
                        import pymupdf

                        d_vlm = pymupdf.open(str(in_path))
                        if d_vlm.is_encrypted:
                            d_vlm.authenticate(used_password or "")
                        try:
                            for pno in vlm_direct_math_pages:
                                pg_obj = d_vlm[pno - 1]
                                max_pt = max(float(pg_obj.rect.width), float(pg_obj.rect.height), 1.0)
                                sc = min(250.0 / 72.0, 2400.0 / max_pt)
                                pix = pg_obj.get_pixmap(matrix=pymupdf.Matrix(sc, sc), alpha=False)
                                rgb = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
                                bgr_v = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
                                v_txt, v_conf = _vlm_fallback_ocr_bgr(bgr_v)
                                native_rc = int((cls_by_page.get(pno) or {}).get("readable_chars") or 0)
                                if v_txt.strip() and len(v_txt.strip()) >= max(40, int(native_rc * 0.40)):
                                    page_md[pno] = f"## Page {pno}\n\n{v_txt}"
                                    ocr_confs[pno] = v_conf
                                    v_tbls = _parse_vlm_tables(v_txt, pno, "")
                                    if v_tbls:
                                        all_tables.extend(v_tbls)
                                    vlm_handled_pages.add(pno)
                        finally:
                            d_vlm.close()
                    except Exception:
                        _ocr.error("main")

                rem_dl_pages = [pno for pno in digital_layout_pages if pno not in vlm_handled_pages]
                if rem_dl_pages:
                    fb_md, fb_hdrs, fb_tbls = _extract_digital_pages(in_path, rem_dl_pages, used_password)
                    page_md.update(fb_md)
                    page_headers.update(fb_hdrs)
                    all_tables.extend(fb_tbls)

        skipped_ocr_pages: list[int] = []
        if args.no_ocr and ocr_pages:
            skipped_ocr_pages = sorted(set(ocr_pages))
            for pno in skipped_ocr_pages:
                page_md[pno] = "[OCR_BLOCKED_PENDING_IO_CONFIRMATION]"
                extra_warnings.setdefault(pno, []).append("Scanned page skipped because --no-ocr is active (FR-6.2)")
            ocr_pages = []

        all_ocr_pages = sorted(set(ocr_pages))
        used_pvl_scanned = False
        used_vlm_scanned = False
        if all_ocr_pages and pvl_active:
            try:
                s_md, s_tbls, s_hdrs, s_confs, uvdoc_pages, scan_rotations = _extract_scanned_paddleocr_vl_pages(
                    pdf_path=in_path,
                    page_numbers=all_ocr_pages,
                    password=used_password,
                    unwarp_mode=args.unwarp,
                    preprocess_scanned=True,
                )
                rotated_pages.update(scan_rotations)
                page_md.update(s_md)
                page_headers.update(s_hdrs)
                all_tables.extend(s_tbls)
                ocr_confs.update(s_confs)
                used_pvl_scanned = True
            except Exception as exc:
                _ocr.error("main")
                for pno in all_ocr_pages:
                    extra_warnings.setdefault(pno, []).append(
                        f"PaddleOCR-VL-1.8 pass failed ({type(exc).__name__})."
                    )

        if all_ocr_pages and not used_pvl_scanned:
            vlm_ready_ocr = bool(os.environ.get("CYBERARC_VLM_FALLBACK_URL", "").strip())
            if vlm_ready_ocr:
                try:
                    import cv2
                    import numpy as np
                    import pymupdf

                    d_ocr = pymupdf.open(str(in_path))
                    if d_ocr.is_encrypted:
                        d_ocr.authenticate(used_password or "")
                    try:
                        for pno in all_ocr_pages:
                            pg_obj = d_ocr[pno - 1]
                            max_pt = max(float(pg_obj.rect.width), float(pg_obj.rect.height), 1.0)
                            sc = min(250.0 / 72.0, 2400.0 / max_pt)
                            pix = pg_obj.get_pixmap(matrix=pymupdf.Matrix(sc, sc), alpha=False)
                            rgb = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
                            bgr_v = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
                            rot_p = _detect_orientation_degrees(bgr_v)
                            if rot_p:
                                bgr_v = _rotate_bgr(bgr_v, rot_p)
                                rotated_pages[pno] = rot_p
                            v_txt, v_conf = _vlm_fallback_ocr_bgr(bgr_v)
                            page_md[pno] = f"## Page {pno}\n\n{v_txt.strip()}" if v_txt.strip() else f"## Page {pno}"
                            ocr_confs[pno] = v_conf
                            plain_lines = [l.strip() for l in v_txt.splitlines() if l.strip()]
                            page_headers[pno] = " | ".join(plain_lines[:3])[:220]
                            v_tbls = _parse_vlm_tables(v_txt, pno, page_headers[pno])
                            for vt in v_tbls:
                                vt["extraction_strategy"] = "vlm_fallback"
                            all_tables.extend(v_tbls)
                            extra_warnings.setdefault(pno, []).append(
                                "PaddleOCR-VL-1.8 unavailable; extracted via Tier-3 Vision LLM."
                            )
                        used_vlm_scanned = True
                    finally:
                        d_ocr.close()
                except Exception as exc:
                    _ocr.error("main")
                    for pno in all_ocr_pages:
                        extra_warnings.setdefault(pno, []).append(
                            f"Tier-3 Vision LLM fallback failed ({type(exc).__name__})."
                        )
            else:
                for pno in all_ocr_pages:
                    page_md.setdefault(pno, f"## Page {pno}")
                    extra_warnings.setdefault(pno, []).append(
                        "PaddleOCR-VL-1.8 service unavailable; start paddleocr_vl_service.py on 127.0.0.1:8119."
                    )

        # Tier-3 Universal Mathematical Ledger Reconciliation Gate (Rs. 0.00 balance proof):
        # Runs automatically on scanned PDFs containing numeric ledgers; rescues ONLY failing pages.
        if all_ocr_pages and all_tables:
            all_tables, ledger_gate_info = _run_universal_ledger_reconciliation_gate(
                pdf_path=in_path,
                ocr_page_numbers=all_ocr_pages,
                password=used_password,
                out_dir=out_dir,
                unwarp_mode=args.unwarp,
                lang=args.lang,
                num_pages=num_pages,
                page_md=page_md,
                page_headers=page_headers,
                all_tables=all_tables,
                ocr_confs=ocr_confs,
            )

        # Output-only rendering: do not change routing, matching or ledger math.
        for pno, renderings in header_tables.items():
            if cls_by_page[pno]["route"] != "digital":
                continue
            for gfm, rendered in renderings:
                if page_md.get(pno, "").count(gfm) == 1:
                    page_md[pno] = page_md[pno].replace(gfm, rendered, 1)
                    _ocr.event("layout", "multirow_header", page=pno)

        # Native PDF decoration flags are unavailable in the raster sent to
        # layout OCR. Only augment successful digital-layout prose, never
        # scanned pages, native fallbacks, tables, or the ledger source rows.
        prose_pages = [c["page"] for c in classifications
                       if c["route"] == "digital_layout" and c["page"] in ocr_confs
                       and c["drawing_count"] and c["page"] not in rotated_pages]
        if prose_pages:
            try:
                import pymupdf
                with pymupdf.open(str(in_path)) as src:
                    if src.needs_pass and used_password is not None:
                        src.authenticate(used_password)
                    for pno in prose_pages:
                        try:
                            prev = page_md.get(pno, "")
                            prefix = f"## Page {pno}\n\n"
                            body = prev.removeprefix(prefix)
                            tagged = _restore_native_decorations(body, _corroborated_decorations(src[pno - 1]))
                            if prev.startswith(prefix):
                                tagged = prefix + tagged
                            if tagged != prev:
                                page_md[pno] = tagged
                                _ocr.event("layout", "native_decorations", page=pno)
                        except Exception:
                            _ocr.error("native_decorations")
            except Exception:
                _ocr.error("native_decorations_open")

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
        has_dig = bool(digital_pages or digital_layout_pages)
        has_ocr = bool(all_ocr_pages)
        if has_dig and has_ocr:
            mode = "mixed_digital_ocr"
        elif has_dig:
            mode = "digital"
        elif used_pvl_scanned:
            mode = "scanned_uvdoc_paddleocr_vl18" if uvdoc_pages > 0 else "scanned_paddleocr_vl18"
        elif used_vlm_scanned:
            mode = "scanned_vlm_fallback"
        else:
            mode = "scanned_ocr_unavailable"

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
            "digital_pages": len(digital_pages) + len(digital_layout_pages),
            "ocr_pages": len(all_ocr_pages),
            "skipped_ocr_pages": skipped_ocr_pages,
            "uvdoc_unwarped_pages": uvdoc_pages,
            "password_status": inspect_res["password_status"],
            "lang": args.lang,
            "toc": toc_entries,
            "page_stats": page_stats,
            "hidden_content": hidden,
        }
        if ledger_gate_info is not None:
            metadata["ledger_reconciliation_gate"] = ledger_gate_info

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
            _ocr.error("main")
            metadata["rendered_pages_error"] = str(exc)

    md_path = out_dir / "document.md"
    txt_path = out_dir / "extracted.txt"
    tables_path = out_dir / "tables.json"
    meta_path = out_dir / "metadata.json"

    md_path.write_text(md, encoding="utf-8")
    txt_path.write_text(md, encoding="utf-8")
    tables_path.write_text(json.dumps(tables, indent=2, ensure_ascii=False), encoding="utf-8")
    metadata["ocr_telemetry"] = _ocr.snapshot()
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
