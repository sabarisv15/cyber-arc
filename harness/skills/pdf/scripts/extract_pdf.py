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
            return "", None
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
        req = urllib.request.Request(
            vlm_url,
            data=json.dumps(payload).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        choices = body.get("choices") or []
        if not choices:
            return "", None
        msg = choices[0].get("message") or {}
        content = _clean_text_quality(str(msg.get("content") or "").strip())
        if content.startswith("```") and content.endswith("```"):
            inner_lines = content.splitlines()
            if len(inner_lines) >= 3:
                content = "\n".join(inner_lines[1:-1]).strip()
        if not content:
            return "", None
        return content, 0.88
    except Exception:
        return "", None


# ---------------------------------------------------------------------------
# Tier-2 Primary GPU Engine: Official PaddleOCR 3.8.0 (`PaddleOCR-VL-1.8`)
# Supports persistent local HTTP microservice (CYBERARC_PADDLEOCRVL_SERVICE_URL)
# or direct in-process PaddleOCRVL(pipeline_version="v1.8"). Gracefully falls
# back to RapidDoc + Tesseract on CPU-only PCs when unavailable.
# ---------------------------------------------------------------------------
_PADDLE_IMG_DIV_RE = re.compile(r"<div[^>]*>\s*<img\b[^>]*>\s*</div>", re.I | re.S)
_PADDLE_IMG_TAG_RE = re.compile(r"<img\b[^>]*>", re.I)
_PADDLE_SERVICE_HEALTH_CACHE: dict[str, bool] = {}
_PADDLE_LOCAL_PIPE: Any = None


def _clean_paddle_vl_markdown(md: str) -> str:
    md = _PADDLE_IMG_DIV_RE.sub("", md or "")
    md = _PADDLE_IMG_TAG_RE.sub("", md)
    md = re.sub(r"\n{3,}", "\n\n", md)
    return _clean_text_quality(md).strip()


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


def _paddleocr_vl_service_url() -> str:
    url = os.environ.get("CYBERARC_PADDLEOCRVL_SERVICE_URL", "").strip().rstrip("/")
    if not url:
        return ""
    if url in _PADDLE_SERVICE_HEALTH_CACHE:
        return url if _PADDLE_SERVICE_HEALTH_CACHE[url] else ""
    try:
        import urllib.request

        req = urllib.request.Request(f"{url}/health", method="GET")
        with urllib.request.urlopen(req, timeout=2.0) as resp:
            ok = (resp.status == 200)
    except Exception:
        ok = False
    _PADDLE_SERVICE_HEALTH_CACHE[url] = ok
    return url if ok else ""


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
    timeout_s: float = 300.0,
) -> list[str]:
    """Run official PaddleOCR-VL-1.8 on a PDF or image and return cleaned Markdown per page."""
    svc_url = _paddleocr_vl_service_url()
    if svc_url:
        import base64
        import urllib.request

        payload: dict[str, Any] = {
            "use_layout_detection": bool(use_layout_detection),
            "use_layout_deform": bool(use_layout_deform),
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
                return []
            payload["image_b64"] = base64.b64encode(buf.tobytes()).decode("ascii")
        else:
            return []

        req = urllib.request.Request(
            f"{svc_url}/predict",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        if not body.get("ok"):
            raise RuntimeError(body.get("error") or "PaddleOCR-VL service error")
        pages = body.get("pages") or []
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
                raw_md = ""
            res_pages.append(_clean_paddle_vl_markdown(raw_md))
        return res_pages
    finally:
        if tmp_file is not None:
            try:
                tmp_file.unlink(missing_ok=True)
            except Exception:
                pass


def _extract_scanned_paddleocr_vl_pages(
    pdf_path: Path,
    page_numbers: list[int],
    password: str | None,
    unwarp_mode: str,
    preprocess_scanned: bool = True,
    use_ocr_for_image_block: bool | str = "auto",
) -> tuple[dict[int, str], list[dict[str, Any]], dict[int, str], dict[int, float | None], int, dict[int, int]]:
    """Run official PaddleOCR-VL-1.8 (PP-DocLayoutV4 + 0.9B VLM) on scanned or hard digital-layout pages."""
    import pymupdf

    all_page_md: dict[int, str] = {}
    all_tables: list[dict[str, Any]] = []
    all_headers: dict[int, str] = {}
    all_confs: dict[int, float | None] = {}
    total_uvdoc_pages = 0
    all_rotated: dict[int, int] = {}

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
                    src = pymupdf.open(str(pdf_path))
                    if src.is_encrypted:
                        src.authenticate(password or "")
                    sub = pymupdf.open()
                    for pno in rng:
                        sub.insert_pdf(src, from_page=pno - 1, to_page=pno - 1)
                    sub.save(str(tmp_pdf))
                    sub.close()
                    src.close()
            else:
                src = pymupdf.open(str(pdf_path))
                if src.is_encrypted:
                    src.authenticate(password or "")
                sub = pymupdf.open()
                for pno in rng:
                    sub.insert_pdf(src, from_page=pno - 1, to_page=pno - 1)
                sub.save(str(tmp_pdf))
                sub.close()
                src.close()

            timeout_s = max(180.0, float(len(rng)) * 35.0)
            use_deform = bool(preprocess_scanned)
            page_mds = _paddleocr_vl_predict(
                file_path=tmp_pdf,
                use_layout_detection=True,
                use_layout_deform=use_deform,
                use_ocr_for_image_block=use_ocr_for_image_block,
                timeout_s=timeout_s,
            )
            if len(page_mds) != len(rng):
                # Safe page-by-page fallback if batch count ever differs
                page_mds = []
                src_p = pymupdf.open(str(tmp_pdf))
                try:
                    for idx_p in range(len(rng)):
                        one_pdf = Path(tmp_dir) / f"one_{idx_p}.pdf"
                        sub1 = pymupdf.open()
                        sub1.insert_pdf(src_p, from_page=idx_p, to_page=idx_p)
                        sub1.save(str(one_pdf))
                        sub1.close()
                        res1 = _paddleocr_vl_predict(
                            file_path=one_pdf,
                            use_layout_detection=True,
                            use_layout_deform=use_deform,
                            use_ocr_for_image_block=use_ocr_for_image_block,
                            timeout_s=120.0,
                        )
                        page_mds.append(res1[0] if res1 else "")
                finally:
                    src_p.close()

            src_rescue_doc = None
            try:
                for local_idx, (pno, md_body) in enumerate(zip(rng, page_mds)):
                    body = (md_body or "").strip()
                    degen = _text_has_vlm_degeneration(body)
                    p_conf: float | None = 0.92 if (body and not degen) else 0.55

                    # Universal VLM degeneration / counting-loop rescue for scanned PDF pages:
                    # Re-OCR ONLY degenerated pages (e.g. stamp/seal counting loop "13, 14, ... 849")
                    # via deterministic Tesseract script/Tamil (for Tamil pages) or Vision LLM / RapidOCR.
                    if preprocess_scanned and degen:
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
                            has_ta = len(TAMIL_UNICODE_RE.findall(body)) >= 20
                            if not has_ta:
                                psi_p = _detect_page_scripts_bgr(bgr_r)
                                has_ta = bool(psi_p and float(psi_p.get("Taml", 0.0)) >= 0.45)
                            rescued_txt = ""
                            rescued_conf: float | None = None
                            if os.environ.get("CYBERARC_VLM_FALLBACK_URL", "").strip():
                                v_txt, v_conf = _vlm_fallback_ocr_bgr(bgr_r)
                                if v_txt.strip() and not _text_has_vlm_degeneration(v_txt):
                                    rescued_txt, rescued_conf = v_txt.strip(), v_conf
                            if not rescued_txt and has_ta:
                                t_txt, t_conf, _ = _run_tesseract_tamil_bgr(bgr_r, timeout=35.0)
                                if t_txt.strip() and not _text_has_vlm_degeneration(t_txt):
                                    rescued_txt, rescued_conf = t_txt.strip(), t_conf
                            if not rescued_txt:
                                r_txt, r_conf, _ = _run_rapidocr_on_bgr(bgr_r, lang="ta" if has_ta else "en")
                                if r_txt.strip() and not _text_has_vlm_degeneration(r_txt):
                                    rescued_txt, rescued_conf = r_txt.strip(), r_conf
                            if rescued_txt:
                                body = rescued_txt
                                p_conf = rescued_conf if rescued_conf is not None else 0.88
                        except Exception:
                            pass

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
                        t["extraction_strategy"] = "paddleocr_vl18"
                    all_tables.extend(p_tbls)
            finally:
                if src_rescue_doc is not None:
                    try:
                        src_rescue_doc.close()
                    except Exception:
                        pass

    return all_page_md, all_tables, all_headers, all_confs, total_uvdoc_pages, all_rotated


def _eval_ledger_tables_in_memory(
    tables: list[dict[str, Any]],
    page_md: dict[int, str],
) -> tuple[list[dict[str, Any]], tuple[int, float, int]]:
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
            pass

    verifiable = [r for r in results if r.get("status") in ("RECONCILED", "NEEDS_REVIEW")]
    tot_unres = sum(int(r.get("unresolved_count") or 0) for r in verifiable)
    tot_diff = sum(abs(float(r.get("endpoint_diff") or 0.0)) for r in verifiable)
    tot_entries = sum(int(r.get("total_entries") or 0) for r in verifiable)
    tot_needs_rev = sum(1 for r in verifiable if r.get("status") == "NEEDS_REVIEW")
    # Lower score tuple is strictly better: (needs_review_sections, unresolved_rows, round(abs_diff,2), -total_entries)
    return results, (tot_needs_rev, tot_unres, round(tot_diff, 2), -tot_entries)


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
                        pass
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
    actionable failing page(s) using fast deterministic box-grid (`RapidDoc`/`RapidOCR`)
    first and heavy Tier-3 Vision LLM (`Muse Glimmer 1.5`) second on any pages still
    unresolved, accepting a rescued page strictly when it lowers arithmetic error.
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

    # Step 3a (Fast First, ~3s/page): Deterministic RapidDoc + RapidOCR box-grid rescue on failing pages
    try:
        rd_md, rd_tbls, rd_hdrs, rd_confs, _, _ = _extract_scanned_rapiddoc_pages(
            pdf_path=pdf_path,
            page_numbers=sorted(failing_pages),
            password=password,
            out_dir=out_dir,
            unwarp_mode=unwarp_mode,
            lang="ch" if lang == "ch" else "en",
            total_pdf_pages=num_pages,
            preprocess_scanned=True,
        )
        if rd_tbls:
            # First try applying all failing pages together (resolves cross-page shifts cleanly)
            rd_p_set = set(failing_pages)
            cand_all_tbls = [t for t in all_tables if int(t.get("page", 0)) not in rd_p_set] + rd_tbls
            cand_all_md = dict(page_md)
            for pno in failing_pages:
                if rd_md.get(pno):
                    cand_all_md[pno] = rd_md[pno]
            new_results, new_score = _eval_ledger_tables_in_memory(cand_all_tbls, cand_all_md)
            if new_score < cur_score:
                all_tables = cand_all_tbls
                for pno in failing_pages:
                    if rd_md.get(pno):
                        page_md[pno] = rd_md[pno]
                    if rd_hdrs.get(pno):
                        page_headers[pno] = rd_hdrs[pno]
                    if rd_confs.get(pno) is not None:
                        ocr_confs[pno] = rd_confs[pno]
                    gate_info["rescued_pages"].append({"page": pno, "method": "tier3_deterministic_box_grid"})
                cur_results, cur_score = new_results, new_score
            else:
                # Per-page selective replacement (accepts only pages that strictly lower error)
                for pno in sorted(failing_pages):
                    p_rd_tbls = [t for t in rd_tbls if int(t.get("page", 0)) == pno]
                    if not p_rd_tbls:
                        continue
                    cand_tbls = [t for t in all_tables if int(t.get("page", 0)) != pno] + p_rd_tbls
                    cand_md = dict(page_md)
                    if rd_md.get(pno):
                        cand_md[pno] = rd_md[pno]
                    new_results, new_score = _eval_ledger_tables_in_memory(cand_tbls, cand_md)
                    if new_score < cur_score:
                        all_tables = cand_tbls
                        if rd_md.get(pno):
                            page_md[pno] = rd_md[pno]
                        if rd_hdrs.get(pno):
                            page_headers[pno] = rd_hdrs[pno]
                        if rd_confs.get(pno) is not None:
                            ocr_confs[pno] = rd_confs[pno]
                        cur_results, cur_score = new_results, new_score
                        gate_info["rescued_pages"].append({"page": pno, "method": "tier3_deterministic_box_grid"})
    except Exception:
        pass

    # Recompute ONLY remaining actionable failing pages after Step 3a
    still_failing, excerpt_gaps = _extract_actionable_failing_pages(cur_results, ocr_set)

    # Step 3b (Targeted Heavy Rescue): Tier-3 Vision LLM (Muse Glimmer 1.5) ONLY on pages STILL failing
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
                    if new_score < cur_score:
                        all_tables = cand_tables
                        page_md[pno] = cand_md[pno]
                        ocr_confs[pno] = v_conf
                        cur_results, cur_score = new_results, new_score
                        gate_info["rescued_pages"].append({"page": pno, "method": "tier3_vlm"})
            finally:
                doc.close()
        except Exception:
            pass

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


def _probe_tamil_if_needed(
    bgr,
    cur_text: str,
    cur_conf: float | None,
    osd_uncertain: bool,
) -> tuple[bool, str, float | None]:
    """Universal Stage-2 Tamil script check for lang='auto' when Tesseract OSD is uncertain or English OCR is noisy."""
    body = re.sub(r"^##\s*Page\s+\d+\s*", "", cur_text or "").strip()
    cur_readable = len(READABLE_CHAR_RE.findall(body))
    if (not osd_uncertain) and (cur_conf is not None and cur_conf >= 0.86) and cur_readable >= 40:
        return False, "", None
    t_txt, t_conf, _t_lang = _run_tesseract_tamil_bgr(bgr, timeout=25.0)
    if not t_txt.strip():
        return False, "", None
    ta_chars = len(TAMIL_UNICODE_RE.findall(t_txt))
    non_space = len(re.sub(r"\s+", "", t_txt))
    if ta_chars >= 3 and non_space > 0 and (ta_chars / float(non_space)) >= 0.15:
        if (t_conf is not None and t_conf >= 0.45) or (cur_conf is not None and cur_conf < 0.72) or cur_readable < 25:
            return True, t_txt, t_conf
    return False, "", None


def _resolve_ppocrv6_medium_ocr_config() -> dict[str, Any]:
    """Locate locally installed official PP-OCRv6 Medium detector ONNX weights for RapidDoc ocr_config.

    Per RapidDoc official docs (analyze_param.md) and PaddleOCR PP-OCRv6 docs, RapidDoc's default
    Rust runtime loads PP-OCRv6 Small; overriding Det.model_path to PP-OCRv6 Medium improves
    detection recall on dense/tiny/aged scans while keeping RapidDoc's fast recognizer (0.5s/page).
    """
    candidates: list[Path] = []
    try:
        import rapidocr  # type: ignore
        candidates.append(Path(rapidocr.__file__).resolve().parent / "models")
    except Exception:
        pass
    candidates.extend([
        Path.home() / ".cache" / "rapid_doc" / "models",
        Path("/usr/local/share/rapidocr/models"),
    ])
    for d in candidates:
        det = d / "PP-OCRv6_det_medium.onnx"
        if det.is_file():
            return {
                "Det.model_path": str(det),
            }
    return {}


def _build_rapiddoc_engine(eff_lang: str, *, pdf_mode: bool, formula_enable: bool = False) -> Any:
    """Instantiate RapidDoc with its official default fast ONNX configuration and safe fallback."""
    from rapid_doc_rust import RapidDoc

    layout_cfg: dict[str, Any] = {
        # Preserve footnotes while filtering running headers/footers/page numbers and margin asides.
        # Note: keep default PP-DocLayoutV4 neural layout (rapid_doc_rust 0.1.2 docvortex_mode="rule"
        # skips neural layout/table detection on scanned pages, and "rule_plus_s" is not yet implemented).
        "markdown_ignore_labels": [
            "number",
            "header",
            "header_image",
            "footer",
            "footer_image",
            "aside_text",
        ],
    }
    table_cfg: dict[str, Any] = {"model_type": "lynxtsr"}
    if pdf_mode:
        # Official RapidDoc native PDF rule-based table engine with OCR fallback before LynxTSR
        table_cfg["rule_table_engine"] = "docvortex_ocr"

    kwargs: dict[str, Any] = {
        "formula_enable": formula_enable,
        "layout_config": layout_cfg,
        "table_config": table_cfg,
        "lang": eff_lang,
    }
    if pdf_mode:
        kwargs["pdf_pages_batch"] = 1

    try:
        return RapidDoc(**kwargs)
    except Exception:
        # Graceful fallback if a specific optional config isn't supported by an older runtime
        fallback_kw: dict[str, Any] = {
            "formula_enable": formula_enable,
            "table_config": {"model_type": "lynxtsr"},
            "lang": eff_lang,
        }
        if pdf_mode:
            fallback_kw["pdf_pages_batch"] = 1
        try:
            return RapidDoc(**fallback_kw)
        except Exception:
            base_kw: dict[str, Any] = {"formula_enable": formula_enable, "lang": eff_lang}
            if pdf_mode:
                base_kw["pdf_pages_batch"] = 1
            return RapidDoc(**base_kw)


def _run_tesseract_tamil_bgr(bgr, timeout: float = 30.0) -> tuple[str, float | None, str]:
    """Single-pass Tesseract Tamil+English OCR using official tessdata_best script/Tamil (fallback tam+eng).

    Follows official Tesseract 5.5 ImproveQuality & manpage guidance:
    - Adds a clean 10px edge-matched border on compact/tight crops to prevent edge glyph clipping.
    - Retries with official Sauvola local adaptive thresholding (-c thresholding_method=2) when
      default Otsu returns low confidence (< 72%) or empty text, keeping the better pass.
    """
    try:
        import cv2
        import numpy as np
        import pytesseract
        from PIL import Image, ImageOps

        os.environ.setdefault("OMP_THREAD_LIMIT", "1")
        avail = set(pytesseract.get_languages(config="") or [])
        try:
            out_l = subprocess.check_output(["tesseract", "--list-langs"], stderr=subprocess.STDOUT, text=True, timeout=5)
            for ln in out_l.splitlines():
                s = ln.strip()
                if s and not s.lower().startswith("list of available"):
                    avail.add(s)
        except Exception:
            pass
        if "script/Tamil" in avail:
            t_lang = "script/Tamil"
        elif "tam" in avail and "eng" in avail:
            t_lang = "tam+eng"
        elif "tam" in avail:
            t_lang = "tam"
        else:
            return "", None, ""

        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        pil_img = Image.fromarray(rgb)
        w, h = pil_img.size
        if min(w, h) < 260:
            arr = np.asarray(pil_img)
            edges = np.vstack([arr[0, :, :], arr[-1, :, :], arr[:, 0, :], arr[:, -1, :]])
            bg = tuple(int(v) for v in np.median(edges, axis=0))
            pil_img = ImageOps.expand(pil_img, border=10, fill=bg)
            w, h = pil_img.size
        psm = 6 if (h < 140 and w > h * 2.5) else 3

        def _parse_tess_dict(data: dict) -> tuple[str, float | None]:
            texts = data.get("text") or []
            confs_raw = data.get("conf") or []
            blocks = data.get("block_num") or []
            pars = data.get("par_num") or []
            lines = data.get("line_num") or []
            confs: list[float] = []
            line_groups: dict[tuple[int, int, int], list[str]] = {}
            line_order: list[tuple[int, int, int]] = []
            for i in range(len(texts)):
                wd = str(texts[i] or "").strip()
                try:
                    cv_val = float(confs_raw[i]) if i < len(confs_raw) else -1.0
                except Exception:
                    cv_val = -1.0
                if wd:
                    if cv_val >= 0.0:
                        confs.append(cv_val / 100.0)
                    k = (
                        int(blocks[i]) if i < len(blocks) else 0,
                        int(pars[i]) if i < len(pars) else 0,
                        int(lines[i]) if i < len(lines) else 0,
                    )
                    if k not in line_groups:
                        line_groups[k] = []
                        line_order.append(k)
                    line_groups[k].append(wd)
            out_lines: list[str] = []
            prev_bp = None
            for k in line_order:
                bp = (k[0], k[1])
                if prev_bp is not None and bp != prev_bp:
                    out_lines.append("")
                out_lines.append(" ".join(line_groups[k]))
                prev_bp = bp
            txt_out = _clean_text_quality("\n".join(out_lines))
            mean_c = round(sum(confs) / len(confs), 4) if confs else None
            return txt_out, mean_c

        data = pytesseract.image_to_data(
            pil_img,
            lang=t_lang,
            config=f"--oem 1 --psm {psm}",
            output_type=pytesseract.Output.DICT,
            timeout=timeout,
        )
        txt, mean_conf = _parse_tess_dict(data)

        # Adaptive binarization fallback on low-confidence/shadowed/faded scans:
        # 1) DoxaPy Wolf (C++ SIMD, preserves faded ink where Sauvola collapses to 0 words)
        # 2) Official Tesseract 5.5 Sauvola (-c thresholding_method=2) if still low confidence
        if (not txt.strip()) or (mean_conf is not None and mean_conf < 0.72):
            wolf_img = _doxapy_wolf_binarize_pil(pil_img)
            if wolf_img is not None:
                try:
                    data_w = pytesseract.image_to_data(
                        wolf_img,
                        lang=t_lang,
                        config=f"--oem 1 --psm {psm}",
                        output_type=pytesseract.Output.DICT,
                        timeout=timeout,
                    )
                    txt_w, conf_w = _parse_tess_dict(data_w)
                    if txt_w.strip():
                        if (not txt.strip()) or (
                            conf_w is not None and (mean_conf is None or conf_w > mean_conf + 0.01)
                        ):
                            txt, mean_conf = txt_w, conf_w
                except Exception:
                    pass
        if (not txt.strip()) or (mean_conf is not None and mean_conf < 0.72):
            try:
                data_s = pytesseract.image_to_data(
                    pil_img,
                    lang=t_lang,
                    config=f"--oem 1 --psm {psm} -c thresholding_method=2",
                    output_type=pytesseract.Output.DICT,
                    timeout=timeout,
                )
                txt_s, conf_s = _parse_tess_dict(data_s)
                if txt_s.strip():
                    if (not txt.strip()) or (
                        conf_s is not None and (mean_conf is None or conf_s > mean_conf + 0.01)
                    ):
                        txt, mean_conf = txt_s, conf_s
            except Exception:
                pass
        return txt, mean_conf, t_lang
    except Exception:
        return "", None, ""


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
    if readable_chars < 40 or drawing_count >= 150:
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

        # Text & character quality (PyMuPDF 2.3 sort=True visual order & reversed-number fix)
        raw_txt = _clean_text_quality(page.get_text("text", sort=True) or "")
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
            pass
        img_coverage = min(1.0, img_area / page_area)

        # Vector drawing count
        try:
            drawing_count = len(page.get_drawings() or [])
        except Exception:
            drawing_count = 0

        # Legacy Tamil fonts & embedded TeX/Math fonts
        try:
            page_fonts = page.get_fonts(full=False)
            legacy_fonts = _has_legacy_tamil_font(page_fonts)
            math_fonts = _has_math_pdf_font(page_fonts)
        except Exception:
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


def _extract_digital_pages(
    pdf_path: Path,
    page_numbers: list[int],
    password: str | None,
) -> tuple[dict[int, str], dict[int, str], list[dict[str, Any]]]:
    """Extract text & tables from selected 1-based digital pages using pdfplumber + PyMuPDF 2.0 native layout."""
    import pdfplumber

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
                if extracted_tbls:
                    # Assemble outside lines + structured Markdown tables in exact top-to-bottom reading order
                    blocks: list[tuple[float, str]] = []
                    for l_top, _l_bot, l_txt in outside_lines:
                        if l_txt.strip():
                            blocks.append((float(l_top), l_txt.strip()))
                    for rows, _xe, _sn, bbox in extracted_tbls:
                        gfm = _rows_to_gfm_table(rows)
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
                    pass
                try:
                    raw_page.flush_cache()
                    raw_page.close()
                except Exception:
                    pass

    # Official PyMuPDF 2.0+ native layout pass on prose / prose-dominant digital pages:
    # activates pymupdf.layout ONNX detector to restore true multi-column reading order &
    # exclude running headers, footers, and footnotes (matching official PaddleOCR-VL-1.8 labels).
    if non_table_pages:
        try:
            try:
                import pymupdf.layout  # noqa: F401
            except Exception:
                pass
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
        return None


def _find_rapid_orientation_model() -> Path | None:
    """Locate official RapidDoc/PaddleOCR PP-LCNet_x1_0_doc_ori ONNX model if cached locally."""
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
    which handles math formulas, tables, and sparse scans without Tesseract OSD false 180-degree flips.
    Fallback: Tesseract OSD (--psm 0) requiring high confidence (>= 5.0).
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
            pass

    if not shutil.which("tesseract"):
        return 0

    # Downscale to ~1600px max for fast OSD fallback (strict >= 5.0 confidence prevents false 180 flips)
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
            if rot in (90, 180, 270) and conf >= 5.0:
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

        if any_modified or (unwarp_mode != "never" and len(page_numbers) < len(doc)):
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
def _extract_span_confidence_stats(middle_json: Any, page_map: dict[int, int]) -> dict[int, dict[str, float]]:
    """Extract per-page OCR span confidence distribution and PP-DocLayout equation flags from RapidDoc middle_json."""
    scores_by_page: dict[int, list[float]] = {}
    eq_pages: set[int] = set()
    _eq_types = {
        "equation",
        "interline_equation",
        "inline_equation",
        "formula",
        "display_formula",
        "inline_formula",
    }

    def _walk(obj: Any, cur_pidx: int | None):
        if isinstance(obj, dict):
            pidx = obj.get("page_idx", cur_pidx)
            if pidx is not None:
                btype = str(obj.get("type") or obj.get("category_type") or "").strip().lower()
                if btype in _eq_types:
                    eq_pages.add(int(pidx))
                if "score" in obj and isinstance(obj["score"], (int, float)):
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

    out: dict[int, dict[str, float]] = {}
    all_pidxs = set(scores_by_page.keys()) | eq_pages
    for pidx in all_pidxs:
        vals = scores_by_page.get(pidx, [])
        real_pno = page_map.get(pidx, pidx + 1)
        has_eq = 1.0 if pidx in eq_pages else 0.0
        if vals:
            sv = sorted(vals)
            out[real_pno] = {
                "mean": round(sum(sv) / len(sv), 4),
                "p25": round(sv[len(sv) // 4], 4),
                "min": round(sv[0], 4),
                "low_ratio": round(sum(1 for x in sv if x < 0.85) / len(sv), 4),
                "count": float(len(sv)),
                "has_equation_block": has_eq,
            }
        elif has_eq:
            out[real_pno] = {
                "mean": 0.0,
                "p25": 0.0,
                "min": 0.0,
                "low_ratio": 1.0,
                "count": 0.0,
                "has_equation_block": 1.0,
            }
    return out


def _extract_confidences_from_middle_json(middle_json: Any, page_map: dict[int, int]) -> dict[int, float]:
    """Extract average OCR confidence score per real 1-based page from RapidDoc middle_json."""
    stats = _extract_span_confidence_stats(middle_json, page_map)
    return {pno: st["mean"] for pno, st in stats.items()}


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
            # Keep running page headers/footers in page_header_map (for tables.json/metadata.json)
            # instead of injecting [Page Header: ...] into document body prose.
            page_md_parts[pno] = [f"## Page {pno}"]

        if btype == "discarded":
            continue
        elif btype == "table":
            for cap in (blk.get("table_caption") or []):
                cap_txt = _clean_text_quality(" ".join(str(cap or "").split()))
                if cap_txt:
                    last_text_by_page[pno] = cap_txt[:160]
                    page_md_parts[pno].append(cap_txt)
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
            for fn in (blk.get("table_footnote") or []):
                fn_txt = _clean_text_quality(" ".join(str(fn or "").split()))
                if fn_txt:
                    page_md_parts[pno].append(fn_txt)
        elif btype == "image":
            for cap in (blk.get("img_caption") or blk.get("image_caption") or []):
                cap_txt = _clean_text_quality(" ".join(str(cap or "").split()))
                if cap_txt:
                    last_text_by_page[pno] = cap_txt[:160]
                    page_md_parts[pno].append(cap_txt)
            # Emit OCR text extracted from embedded figures/diagrams when image_config ocr_enable=True
            raw_img_ocr = (
                blk.get("text")
                or blk.get("img_ocr")
                or blk.get("image_ocr")
                or blk.get("ocr_text")
            )
            if isinstance(raw_img_ocr, list):
                raw_img_ocr = " ".join(str(x or "") for x in raw_img_ocr)
            if raw_img_ocr:
                img_ocr_txt = _clean_text_quality(" ".join(str(raw_img_ocr).split()))
                if img_ocr_txt:
                    last_text_by_page[pno] = img_ocr_txt[:160]
                    page_md_parts[pno].append(img_ocr_txt)
            for fn in (blk.get("img_footnote") or blk.get("image_footnote") or []):
                fn_txt = _clean_text_quality(" ".join(str(fn or "").split()))
                if fn_txt:
                    page_md_parts[pno].append(fn_txt)
        elif btype in ("equation", "interline_equation", "formula"):
            eq_raw = str(blk.get("text") or blk.get("latex") or "").strip()
            if eq_raw:
                if "$" not in eq_raw:
                    eq_raw = f"$$\n{eq_raw}\n$$"
                page_md_parts[pno].append(eq_raw)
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
    """Run RapidOCR on a BGR image using official PP-OCRv6 medium (EN) or PP-OCRv5 mobile (TA)."""
    from rapidocr import LangRec, ModelType, OCRVersion, RapidOCR

    warnings: list[str] = []
    params: dict[str, Any] = {
        "Global.text_score": 0.3,
        "EngineConfig.onnxruntime.intra_op_num_threads": min(2, _MAX_THREADS),
        "EngineConfig.onnxruntime.inter_op_num_threads": 1,
    }
    if lang == "ta":
        # Official RapidOCR model list: Tamil recognizer is ta_PP-OCRv5_rec_mobile (94.2% acc)
        params["Rec.ocr_version"] = OCRVersion.PPOCRV5
        params["Rec.model_type"] = ModelType.MOBILE
        params["Rec.lang_type"] = LangRec.TA
    elif lang == "en":
        # Fast default mobile ONNX models on CPU
        params["Cls.ocr_version"] = OCRVersion.PPOCRV5
        params["Cls.model_type"] = ModelType.MOBILE
    elif lang == "ch":
        params["Rec.lang_type"] = LangRec.CH

    try:
        engine = RapidOCR(params=params)
        res = engine(bgr)
    except Exception as exc:
        # Offline fallback if language/medium model weights aren't cached
        warnings.append(f"RapidOCR lang={lang} unavailable offline ({type(exc).__name__}); fell back to default model.")
        fallback_params = {
            "Global.text_score": 0.3,
            "EngineConfig.onnxruntime.intra_op_num_threads": min(2, _MAX_THREADS),
            "EngineConfig.onnxruntime.inter_op_num_threads": 1,
        }
        engine = RapidOCR(params=fallback_params)
        res = engine(bgr)

    txts = getattr(res, "txts", None) or []
    scores = getattr(res, "scores", None) or []
    lines = [_clean_text_quality(str(t).strip()) for t in txts if str(t).strip()]
    avg_conf = round(sum(float(s) for s in scores) / len(scores), 4) if scores else None
    return "\n".join(lines), avg_conf, warnings


def _extract_single_tamil_page(
    pdf_path: Path,
    pno: int,
    password: str | None,
) -> tuple[int, str, str, float | None, list[str]]:
    import cv2
    import numpy as np
    import pymupdf

    doc = pymupdf.open(str(pdf_path))
    if doc.is_encrypted:
        doc.authenticate(password or "")
    try:
        page = doc[pno - 1]
        max_pt = max(float(page.rect.width), float(page.rect.height), 1.0)
        scale = min(260.0 / 72.0, 2800.0 / max_pt)
        pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
        rgb = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
        bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
        rot = _detect_orientation_degrees(bgr)
        if rot:
            bgr = _rotate_bgr(bgr, rot)

        warns: list[str] = []
        # Primary: official tessdata_best script/Tamil (98.2% letter acc on bilingual Tamil+English)
        txt, conf, t_lang = _run_tesseract_tamil_bgr(bgr, timeout=30.0)
        if not txt.strip():
            txt, conf, r_warns = _run_rapidocr_on_bgr(bgr, lang="ta")
            warns.extend(r_warns)

        # Optional low-confidence Vision LLM fallback
        vlm_thresh = float(os.environ.get("CYBERARC_VLM_CONF_THRESHOLD", "65.0") or "65.0") / 100.0
        if os.environ.get("CYBERARC_VLM_FALLBACK_URL", "").strip() and (
            (not txt.strip()) or (conf is not None and conf < vlm_thresh)
        ):
            v_txt, v_conf = _vlm_fallback_ocr_bgr(bgr)
            if v_txt.strip():
                txt, conf = v_txt, v_conf
                warns.append("Used local Vision LLM fallback on low-confidence Tamil page.")

        lines = [l.strip() for l in txt.splitlines() if l.strip()]
        hdr = " | ".join(lines[:3])[:220]
        return pno, f"## Page {pno}\n\n{txt}", hdr, conf, warns
    finally:
        doc.close()


def _extract_tamil_ocr_pages(
    pdf_path: Path,
    page_numbers: list[int],
    password: str | None,
) -> tuple[dict[int, str], dict[int, str], dict[int, float | None], dict[int, list[str]]]:
    """OCR Tamil / legacy-Tamil-font pages using tessdata_best script/Tamil + RapidOCR PP-OCRv5 mobile in parallel."""
    from concurrent.futures import ThreadPoolExecutor

    page_md: dict[int, str] = {}
    page_headers: dict[int, str] = {}
    page_confs: dict[int, float | None] = {}
    page_warnings: dict[int, list[str]] = {}

    if len(page_numbers) >= 2:
        max_w = _ocr_worker_count(len(page_numbers))
        with ThreadPoolExecutor(max_workers=max_w) as pool:
            futs = [pool.submit(_extract_single_tamil_page, pdf_path, pno, password) for pno in page_numbers]
            for fut in futs:
                pno, md, hdr, conf, warns = fut.result()
                page_md[pno] = md
                page_headers[pno] = hdr
                page_confs[pno] = conf
                page_warnings[pno] = warns
    else:
        for pno in page_numbers:
            pno, md, hdr, conf, warns = _extract_single_tamil_page(pdf_path, pno, password)
            page_md[pno] = md
            page_headers[pno] = hdr
            page_confs[pno] = conf
            page_warnings[pno] = warns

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


def _extract_scanned_rapiddoc_pages(
    pdf_path: Path,
    page_numbers: list[int],
    password: str | None,
    out_dir: Path,
    unwarp_mode: str,
    lang: str,
    total_pdf_pages: int,
    preprocess_scanned: bool = True,
) -> tuple[dict[int, str], list[dict[str, Any]], dict[int, str], dict[int, float | None], int, dict[int, int]]:
    """Run RapidDoc (parse_method="auto") on digital-layout or scanned PDF pages."""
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
            if preprocess_scanned:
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
            else:
                wrote_prep = False
                prep_pdf = pdf_path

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
                    # Instantiate ONCE per range and invoke per page via start_page_id/end_page_id so
                    # cross-page table merging never collapses pages and every page keeps exact citations.
                    # Enable neural formula recognition only for math-font digital_layout pages.
                    engine = _build_rapiddoc_engine(
                        eff_lang,
                        pdf_mode=True,
                        formula_enable=(not preprocess_scanned),
                    )
                    page_ids = list(range(start_id, end_id + 1))

                    def _run_one_rapiddoc_page(local_pid: int):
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
                        return (local_pid, real_pno, p_raw_dir, p_res)

                    per_page_results = []
                    if len(page_ids) >= 3:
                        from concurrent.futures import ThreadPoolExecutor
                        max_w = _ocr_worker_count(len(page_ids))
                        with ThreadPoolExecutor(max_workers=max_w) as pool:
                            per_page_results = list(pool.map(_run_one_rapiddoc_page, page_ids))
                    else:
                        for local_pid in page_ids:
                            per_page_results.append(_run_one_rapiddoc_page(local_pid))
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

                    page_span_stats: dict[str, float] | None = None
                    if middle_json:
                        s_stats = _extract_span_confidence_stats(middle_json, single_page_map)
                        for kp, st in s_stats.items():
                            all_confs[kp] = st["mean"]
                        page_span_stats = s_stats.get(real_pno)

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
                    # Trigger ONLY on scanned pages when RapidDoc collapsed rows into multi-date/multi-amount cells
                    # OR completely missed a genuine tabular numeric/date ledger grid (skip plain prose pages).
                    has_collapsed = any(_table_has_collapsed_rows(t.get("rows") or []) for t in page_tbls)
                    _p_md_probe = all_page_md.get(real_pno, "")
                    _looks_like_missed_ledger = (
                        len(page_tbls) == 0
                        and len(re.findall(r"\b(?:\d{1,2}[-/]\d{1,2}[-/]\d{2,4}|\d{4}[-/]\d{1,2}[-/]\d{1,2})\b", _p_md_probe)) >= 3
                        and len(re.findall(r"\b\d[\d,]*\.\d{2}\b", _p_md_probe)) >= 3
                    )
                    if preprocess_scanned and (has_collapsed or _looks_like_missed_ledger):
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
                                # Monotonic quality gate: only replace collapsed tables when RapidOCR box-grid
                                # strictly recovers MORE uncollapsed rows AND does not degrade column separation.
                                improves_collapsed = (
                                    has_collapsed
                                    and len(grid_rows) >= max(orig_max_rows + 3, int(orig_max_rows * 1.25))
                                    and (not _table_has_collapsed_rows(grid_rows))
                                    and not (orig_max_rows >= 10 and grid_cols < orig_max_cols)
                                )
                                # Fill missing table ONLY when RapidDoc found zero tables AND the grid is a genuine
                                # numeric/date ledger (never fabricate a bogus table on multi-column newspaper prose).
                                fills_missing_table = (
                                    len(page_tbls) == 0
                                    and (not has_collapsed)
                                    and _grid_looks_like_numeric_ledger(grid_rows)
                                )
                                if improves_collapsed or fills_missing_table:
                                    hdr_ctx = all_headers.get(real_pno, "")
                                    sec_ctx = next(
                                        (t.get("section_context") for t in collapsed_tbls if t.get("section_context")),
                                        hdr_ctx,
                                    )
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

                    # Universal low-confidence Vision LLM fallback for SCANNED pages (protects clean numeric ledgers)
                    if preprocess_scanned and os.environ.get("CYBERARC_VLM_FALLBACK_URL", "").strip():
                        p_conf = all_confs.get(real_pno)
                        p_md_cur = all_page_md.get(real_pno, "")
                        p_body = re.sub(r"^##\s*Page\s+\d+\s*", "", p_md_cur).strip()
                        if _should_trigger_vlm_on_scanned_page(p_body, p_conf, page_span_stats, page_tbls):
                            try:
                                import cv2
                                import numpy as np
                                import pymupdf

                                if target_pdf_doc is None:
                                    target_pdf_doc = pymupdf.open(str(target_pdf))
                                pg_obj = target_pdf_doc[local_pid]
                                max_pt = max(float(pg_obj.rect.width), float(pg_obj.rect.height), 1.0)
                                sc = min(250.0 / 72.0, 2400.0 / max_pt)
                                pix = pg_obj.get_pixmap(matrix=pymupdf.Matrix(sc, sc), alpha=False)
                                rgb = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
                                bgr_v = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
                                v_txt, v_conf = _vlm_fallback_ocr_bgr(bgr_v)
                                if v_txt.strip() and len(v_txt.strip()) >= max(20, int(len(p_body) * 0.45)):
                                    all_page_md[real_pno] = f"## Page {real_pno}\n\n{v_txt}"
                                    all_confs[real_pno] = v_conf
                                    v_tbls = _parse_vlm_tables(v_txt, real_pno, all_headers.get(real_pno, ""))
                                    if v_tbls:
                                        all_tables = [t for t in all_tables if t.get("page") != real_pno]
                                        all_tables.extend(v_tbls)
                            except Exception:
                                pass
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

    eff_lang = lang
    osd_uncertain = False
    if eff_lang == "auto":
        # Stage-1 universal script detection:
        # Primary: official davanstrien/page-script-id ONNX (multi-label 21 scripts, 33 ms/page)
        # Fallback: Tesseract OSD (--psm 0) if ONNX model is absent
        eff_lang = "en"
        psi_probs = _detect_page_scripts_bgr(bgr)
        if psi_probs is not None:
            p_taml = float(psi_probs.get("Taml", 0.0))
            p_latn = float(psi_probs.get("Latn", 0.0))
            if p_taml >= 0.50:
                eff_lang = "ta"
            elif p_latn >= 0.7038 and p_taml < 0.15:
                osd_uncertain = False
            else:
                osd_uncertain = True
        else:
            try:
                import pytesseract
                os.environ.setdefault("OMP_THREAD_LIMIT", "1")
                osd_bgr = bgr
                if min(bgr.shape[:2]) < 120:
                    osd_bgr = cv2.copyMakeBorder(bgr, 40, 40, 40, 40, cv2.BORDER_CONSTANT, value=(255, 255, 255))
                rgb_osd = cv2.cvtColor(osd_bgr, cv2.COLOR_BGR2RGB)
                osd = pytesseract.image_to_osd(
                    Image.fromarray(rgb_osd),
                    output_type=pytesseract.Output.DICT,
                    timeout=10,
                )
                script_name = str(osd.get("script") or "").strip()
                script_conf = float(osd.get("script_conf") or 0.0)
                if script_name == "Tamil":
                    eff_lang = "ta"
                elif script_conf < 2.5:
                    osd_uncertain = True
            except Exception:
                osd_uncertain = True

    tables_out: list[dict[str, Any]] = []
    warnings: list[str] = []
    ocr_text = ""
    ocr_conf: float | None = None
    img_span_stats: dict[str, float] | None = None
    md_text = "## Page 1"
    page_headers: dict[int, str] = {1: ""}

    # Tier-2 Primary GPU Engine: Official PaddleOCR-VL-1.8 (handles 109 languages incl. English + Tamil + tables + math)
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

            # Universal degeneration / script-drop guard:
            # If the VLM hit a repetition loop or dropped Tamil script on a Tamil-detected crop,
            # cross-check with deterministic Tesseract script/Tamil (for Tamil) or RapidOCR (for Latin).
            degen = _text_has_vlm_degeneration(p_body)
            if eff_lang == "ta":
                ta_chars = len(TAMIL_UNICODE_RE.findall(p_body))
                ns_chars = len(re.sub(r"\s+", "", p_body))
                tamil_drop = (ns_chars == 0) or ((ta_chars / float(ns_chars)) < 0.15)
                if degen or tamil_drop:
                    t_txt, t_conf, _ = _run_tesseract_tamil_bgr(bgr, timeout=30.0)
                    if t_txt.strip() and not _text_has_vlm_degeneration(t_txt):
                        p_body = t_txt.strip()
                        ocr_conf = t_conf
                        degen = False
                        warnings.append("Cross-checked noisy Tamil image with Tesseract script/Tamil.")
            elif degen:
                r_txt, r_conf, r_warns = _run_rapidocr_on_bgr(bgr, lang=eff_lang)
                if r_txt.strip():
                    p_body = r_txt.strip()
                    ocr_conf = r_conf
                    warnings.extend(r_warns)
                    degen = False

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
            warnings.append(f"PaddleOCR-VL-1.8 unavailable ({type(exc).__name__}); used CPU fallback.")

    if pvl_handled:
        low_conf = (ocr_conf is not None and ocr_conf < 0.70)
        if low_conf:
            warnings.append(f"Low OCR confidence ({ocr_conf:.2f} < 0.70); verify critical values visually.")
        metadata = {
            "source_file": str(img_path),
            "source_type": "image",
            "mode": f"image_paddleocr_vl18_{eff_lang}",
            "num_pages": 1,
            "password_status": "none",
            "lang": eff_lang,
            "page_stats": [{
                "page": 1,
                "mode": "ocr",
                "reason": "standalone_image_paddleocr_vl18",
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

    if eff_lang == "ta":
        # Primary Tamil: tessdata_best script/Tamil (bilingual Tamil+English), fallback RapidOCR ta
        t_txt, t_conf, _t_lang = _run_tesseract_tamil_bgr(bgr, timeout=30.0)
        if t_txt.strip():
            ocr_text, ocr_conf = t_txt, t_conf
        else:
            ocr_text, ocr_conf, ocr_warns = _run_rapidocr_on_bgr(bgr, lang="ta")
            warnings.extend(ocr_warns)
        md_text = f"## Page 1\n\n{ocr_text}"
        page_headers[1] = " | ".join([l.strip() for l in ocr_text.splitlines() if l.strip()][:3])[:220]
    else:
        # Primary non-Tamil: invoke official RapidDoc directly on the upright image
        # (PP-DocLayoutV4 + PP-OCRv6 + PP-FormulaNet_plus-L + LynxTSR)
        rapiddoc_ok = False
        raw_dir = out_dir / "rapiddoc_raw"
        raw_dir.mkdir(parents=True, exist_ok=True)
        log_path = out_dir / "extract.log"
        with tempfile.TemporaryDirectory(prefix="img_rd_") as tmp_dir:
            target_img = img_path
            if rot or max(bgr.shape[:2]) != max(cv2.imread(str(img_path)).shape[:2]):
                tmp_png = Path(tmp_dir) / f"{img_path.stem}_upright.png"
                cv2.imwrite(str(tmp_png), bgr)
                target_img = tmp_png
            try:
                sys.stdout.flush()
                sys.stderr.flush()
                saved_out = os.dup(1)
                saved_err = os.dup(2)
                try:
                    with log_path.open("ab") as lf:
                        os.dup2(lf.fileno(), 1)
                        os.dup2(lf.fileno(), 2)
                        engine = _build_rapiddoc_engine(eff_lang, pdf_mode=False)
                        p_res = engine(
                            str(target_img),
                            output_dir=str(raw_dir),
                            f_dump_content_list=True,
                            f_dump_middle_json=True,
                        )
                finally:
                    os.dup2(saved_out, 1)
                    os.dup2(saved_err, 2)
                    os.close(saved_out)
                    os.close(saved_err)

                item = p_res[0] if isinstance(p_res, list) else p_res
                content_list = getattr(item, "content_list_json", None)
                if not content_list:
                    cfiles = sorted(raw_dir.rglob("*_content_list.json"))
                    if cfiles:
                        content_list = json.loads(cfiles[0].read_text(encoding="utf-8"))
                middle_json = getattr(item, "middle_json", None)
                if not middle_json:
                    mfiles = sorted(raw_dir.rglob("*_middle.json"))
                    if mfiles:
                        middle_json = json.loads(mfiles[0].read_text(encoding="utf-8"))
                if middle_json:
                    s_stats = _extract_span_confidence_stats(middle_json, {0: 1})
                    if s_stats.get(1):
                        img_span_stats = s_stats[1]
                        ocr_conf = img_span_stats["mean"]

                if content_list:
                    pmd, tbls, phdrs = _build_from_content_list(content_list, page_map={0: 1})
                    if pmd.get(1):
                        md_text = pmd[1]
                    if phdrs.get(1):
                        page_headers[1] = phdrs[1]
                    tables_out = tbls
                else:
                    raw_md = getattr(item, "markdown", None)
                    if callable(raw_md):
                        raw_md = raw_md()
                    raw_md = _clean_text_quality(raw_md or "")
                    md_text = f"## Page 1\n\n{raw_md}"
                    for m in re.finditer(r"<table\b.*?</table>", raw_md, flags=re.S | re.I):
                        rows = _parse_html_table(m.group(0))
                        if rows:
                            tables_out.append({
                                "table_index": 0,
                                "page": 1,
                                "page_header": "",
                                "section_context": "",
                                "row_count": len(rows),
                                "col_count": max(len(r) for r in rows),
                                "headers": rows[0],
                                "rows": rows,
                                "extraction_strategy": "rapiddoc_md_fallback",
                            })

                # Monotonic ledger-grid fallback ONLY if RapidDoc found zero tables and the image is a numeric ledger
                if not tables_out:
                    try:
                        from rapidocr import RapidOCR
                        g_eng = RapidOCR(params={
                            "Global.text_score": 0.3,
                            "EngineConfig.onnxruntime.intra_op_num_threads": _MAX_THREADS,
                            "EngineConfig.onnxruntime.inter_op_num_threads": 1,
                        })
                        g_res = g_eng(bgr)
                        grid_rows = _reconstruct_table_from_rapidocr_boxes(
                            getattr(g_res, "boxes", None),
                            getattr(g_res, "txts", None),
                            getattr(g_res, "scores", None),
                        )
                        if _grid_looks_like_numeric_ledger(grid_rows):
                            tables_out.append({
                                "table_index": 0,
                                "page": 1,
                                "page_header": page_headers.get(1, ""),
                                "section_context": page_headers.get(1, ""),
                                "row_count": len(grid_rows),
                                "col_count": max(len(r) for r in grid_rows),
                                "headers": grid_rows[0],
                                "rows": grid_rows,
                                "extraction_strategy": "rapidocr_box_grid",
                            })
                    except Exception:
                        pass

                if tables_out:
                    _stitch_multipage_tables(tables_out)
                body_rd = re.sub(r"^##\s*Page\s+\d+\s*", "", md_text).strip()
                if body_rd or tables_out:
                    rapiddoc_ok = True
            except Exception as exc:
                warnings.append(f"RapidDoc layout pass skipped ({type(exc).__name__}); used RapidOCR fallback.")

        if not rapiddoc_ok:
            ocr_text, ocr_conf, ocr_warns = _run_rapidocr_on_bgr(bgr, lang=eff_lang)
            warnings.extend(ocr_warns)
            md_text = f"## Page 1\n\n{ocr_text}"
            page_headers[1] = " | ".join([l.strip() for l in ocr_text.splitlines() if l.strip()][:3])[:220]

        # Stage-2 universal Tamil script verification when lang='auto' and OSD was uncertain or Latin OCR was noisy
        if lang == "auto":
            is_ta, t_txt, t_conf = _probe_tamil_if_needed(bgr, md_text, ocr_conf, osd_uncertain)
            if is_ta:
                eff_lang = "ta"
                ocr_text, ocr_conf = t_txt, t_conf
                img_span_stats = None
                tables_out = []
                md_text = f"## Page 1\n\n{ocr_text}"
                page_headers[1] = " | ".join([l.strip() for l in ocr_text.splitlines() if l.strip()][:3])[:220]

    # Optional low-confidence / complex-layout Vision LLM fallback for standalone images
    body_now = re.sub(r"^##\s*Page\s+\d+\s*", "", md_text).strip()
    if os.environ.get("CYBERARC_VLM_FALLBACK_URL", "").strip() and _should_trigger_vlm_on_scanned_page(
        body_now, ocr_conf, img_span_stats, tables_out
    ):
        v_txt, v_conf = _vlm_fallback_ocr_bgr(bgr)
        if v_txt.strip() and len(v_txt.strip()) >= max(15, int(len(body_now) * 0.45)):
            md_text = f"## Page 1\n\n{v_txt}"
            ocr_conf = v_conf
            v_tbls = _parse_vlm_tables(v_txt, 1, page_headers.get(1, ""))
            if v_tbls:
                tables_out = v_tbls
            warnings.append("Used local Vision LLM fallback on low-confidence/complex image.")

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
        digital_layout_pages = [c["page"] for c in classifications if c["route"] == "digital_layout"]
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

        if digital_pages:
            d_md, d_hdrs, d_tbls = _extract_digital_pages(in_path, digital_pages, used_password)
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
                        pass
            if escalated_sparse:
                for tp in sorted(escalated_sparse):
                    if tp not in digital_layout_pages:
                        digital_layout_pages.append(tp)
                digital_layout_pages.sort()
                d_tbls = [t for t in d_tbls if int(t.get("page") or 0) not in escalated_sparse]
            page_md.update({p: m for p, m in d_md.items() if p not in escalated_sparse})
            page_headers.update({p: h for p, h in d_hdrs.items() if p not in escalated_sparse})
            all_tables.extend(d_tbls)

        if digital_layout_pages:
            eff_lang = "ch" if args.lang == "ch" else "en"
            cls_by_page = {c["page"]: c for c in classifications}
            vlm_ready = bool(os.environ.get("CYBERARC_VLM_FALLBACK_URL", "").strip())

            # Hard Digital Layout (e.g. embedded TeX/Math): prefer official PaddleOCR-VL-1.8 first
            # (higher LaTeX/table fidelity & 2x faster than general 30B VLM or CPU RapidDoc),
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
                    if dl_std:
                        s1_md, s1_tbls, s1_hdrs, s1_confs, _, _ = _extract_scanned_paddleocr_vl_pages(
                            pdf_path=in_path,
                            page_numbers=dl_std,
                            password=used_password,
                            unwarp_mode="never",
                            preprocess_scanned=False,
                            use_ocr_for_image_block="auto",
                        )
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
                    for pno in digital_layout_pages:
                        body_dl = re.sub(r"^##\s*Page\s+\d+\s*", "", dl_md.get(pno, "")).strip()
                        rd_readable = len(READABLE_CHAR_RE.findall(body_dl))
                        c_info = cls_by_page.get(pno) or {}
                        native_readable = int(c_info.get("readable_chars") or 0)
                        severe_drop = (pno not in hybrid_image_pages) and (native_readable >= 200 and rd_readable < int(0.65 * native_readable))
                        if (not body_dl) or severe_drop or _text_has_vlm_degeneration(body_dl):
                            missing_dl.append(pno)
                    page_md.update(dl_md)
                    page_headers.update(dl_hdrs)
                    ocr_confs.update(dl_confs)
                    all_tables.extend(dl_tbls)
                    if missing_dl:
                        fb_md, fb_hdrs, fb_tbls = _extract_digital_pages(in_path, missing_dl, used_password)
                        page_md.update(fb_md)
                        page_headers.update(fb_hdrs)
                        all_tables = [t for t in all_tables if t.get("page") not in set(missing_dl)]
                        all_tables.extend(fb_tbls)
                    pvl_dl_handled = True
                except Exception:
                    pvl_dl_handled = False

            if not pvl_dl_handled:
                # Fallback when PaddleOCR-VL-1.8 is not available: existing Vision LLM / RapidDoc path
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
                        pass

                rem_dl_pages = [pno for pno in digital_layout_pages if pno not in vlm_handled_pages]
                if rem_dl_pages:
                    try:
                        dl_md, dl_tbls, dl_hdrs, _, _, _ = _extract_scanned_rapiddoc_pages(
                            pdf_path=in_path,
                            page_numbers=rem_dl_pages,
                            password=used_password,
                            out_dir=out_dir,
                            unwarp_mode="never",
                            lang=eff_lang,
                            total_pdf_pages=num_pages,
                            preprocess_scanned=False,
                        )
                        missing_dl = []
                        for pno in rem_dl_pages:
                            body_dl = re.sub(r"^##\s*Page\s+\d+\s*", "", dl_md.get(pno, "")).strip()
                            rd_readable = len(READABLE_CHAR_RE.findall(body_dl))
                            c_info = cls_by_page.get(pno) or {}
                            native_readable = int(c_info.get("readable_chars") or 0)
                            severe_drop = (native_readable >= 200 and rd_readable < int(0.65 * native_readable))
                            if (not body_dl) or severe_drop:
                                missing_dl.append(pno)

                        page_md.update(dl_md)
                        page_headers.update(dl_hdrs)
                        all_tables.extend(dl_tbls)
                        if missing_dl:
                            fb_md, fb_hdrs, fb_tbls = _extract_digital_pages(in_path, missing_dl, used_password)
                            page_md.update(fb_md)
                            page_headers.update(fb_hdrs)
                            all_tables = [t for t in all_tables if t.get("page") not in set(missing_dl)]
                            all_tables.extend(fb_tbls)
                    except Exception:
                        fb_md, fb_hdrs, fb_tbls = _extract_digital_pages(in_path, rem_dl_pages, used_password)
                        page_md.update(fb_md)
                        page_headers.update(fb_hdrs)
                        all_tables.extend(fb_tbls)

        skipped_ocr_pages: list[int] = []
        if args.no_ocr and (rapiddoc_ocr_pages or tamil_ocr_pages):
            skipped_ocr_pages = sorted(set(rapiddoc_ocr_pages + tamil_ocr_pages))
            for pno in skipped_ocr_pages:
                page_md[pno] = "[OCR_BLOCKED_PENDING_IO_CONFIRMATION]"
                extra_warnings.setdefault(pno, []).append("Scanned page skipped because --no-ocr is active (FR-6.2)")
            rapiddoc_ocr_pages = []
            tamil_ocr_pages = []

        all_ocr_pages = sorted(set(rapiddoc_ocr_pages + tamil_ocr_pages))
        used_pvl_scanned = False
        if all_ocr_pages and pvl_active:
            try:
                s_md, s_tbls, s_hdrs, s_confs, uvdoc_pages, rotated_pages = _extract_scanned_paddleocr_vl_pages(
                    pdf_path=in_path,
                    page_numbers=all_ocr_pages,
                    password=used_password,
                    unwarp_mode=args.unwarp,
                    preprocess_scanned=True,
                )
                page_md.update(s_md)
                page_headers.update(s_hdrs)
                all_tables.extend(s_tbls)
                ocr_confs.update(s_confs)
                used_pvl_scanned = True
            except Exception as exc:
                for pno in all_ocr_pages:
                    extra_warnings.setdefault(pno, []).append(
                        f"PaddleOCR-VL-1.8 pass skipped ({type(exc).__name__}); used CPU fallback."
                    )

        if all_ocr_pages and not used_pvl_scanned:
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
        has_ocr = bool(rapiddoc_ocr_pages or tamil_ocr_pages)
        if has_dig and has_ocr:
            mode = "mixed_digital_ocr"
        elif has_dig:
            mode = "digital"
        elif used_pvl_scanned:
            mode = "scanned_uvdoc_paddleocr_vl18" if uvdoc_pages > 0 else "scanned_paddleocr_vl18"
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
            "digital_pages": len(digital_pages) + len(digital_layout_pages),
            "ocr_pages": len(rapiddoc_ocr_pages) + len(tamil_ocr_pages),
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
