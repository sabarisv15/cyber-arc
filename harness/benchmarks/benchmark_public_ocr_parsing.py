#!/usr/bin/env python3
"""
Cyber-Arc Public OCR & Document Parsing Benchmark Suite (4-Way Parallel).

Evaluates the unmodified Cyber-Arc universal deterministic OCR and PDF parsing
pipeline across 4 independent, unseen public benchmarks in parallel:
  1. Sarvam Indic OCR Bench (sarvamai/indic-ocr-bench) — full Tamil (299) + English (300) real scans
  2. Tamil OCR Benchmark v1 (mvbalaji/tamil-ocr-benchmark) — Tamil (real & scrambled) + Latin/English
  3. olmOCR-Bench (allenai/olmOCR-bench) — all 7 English + Math PDF categories (stratified 105 PDFs)
  4. OmniDocBench (opendatalab/OmniDocBench) — English + Math pages ONLY (zero Chinese; stratified 60 pages)

Zero targeted per-dataset tweaks: runs exact production entrypoints
(`parse_records._ocr_pil_image_auto` and `extract_pdf.py --lang auto`).
"""

from __future__ import annotations

import concurrent.futures
import io
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unicodedata
import urllib.request
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Bound native thread pools so 4 parallel benchmark workers share 4 CPU cores cleanly
os.environ.setdefault("OMP_NUM_THREADS", "1")
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
os.environ.setdefault("MKL_NUM_THREADS", "1")
os.environ.setdefault("ORT_NUM_THREADS", "1")

ROOT = Path("/home/user/workspace/cyber-harness")
PARSE_SCRIPTS = ROOT / "skills" / "cybercrime-investigation" / "scripts"
PDF_SCRIPTS = ROOT / "skills" / "pdf" / "scripts"
EXTRACT_PDF_PY = PDF_SCRIPTS / "extract_pdf.py"
TMP_BASE = Path("/tmp/public_benchmarks")
OUT_JSON = ROOT / "benchmarks" / "public_ocr_parsing_results.json"


def _download_file(url: str, dst: Path, timeout: int = 60) -> Path:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists() and dst.stat().st_size > 0:
        return dst
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r, open(dst, "wb") as f:
        while True:
            chunk = r.read(1024 * 256)
            if not chunk:
                break
            f.write(chunk)
    return dst


def _run_extract_pdf(input_path: Path, out_dir: Path, timeout: int = 90) -> tuple[str, list[dict[str, Any]], dict[str, Any]]:
    """Run unmodified extract_pdf.py --lang auto on a PDF or image."""
    out_dir.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, str(EXTRACT_PDF_PY), str(input_path), str(out_dir), "--lang", "auto"]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    md_path = out_dir / "document.md"
    txt_path = out_dir / "extracted.txt"
    tbl_path = out_dir / "tables.json"
    meta_path = out_dir / "metadata.json"

    md_text = md_path.read_text(encoding="utf-8", errors="replace") if md_path.exists() else (
        txt_path.read_text(encoding="utf-8", errors="replace") if txt_path.exists() else ""
    )
    tables: list[dict[str, Any]] = []
    if tbl_path.exists():
        try:
            raw_t = json.loads(tbl_path.read_text(encoding="utf-8"))
            if isinstance(raw_t, list):
                tables = raw_t
            elif isinstance(raw_t, dict) and isinstance(raw_t.get("tables"), list):
                tables = raw_t["tables"]
        except Exception:
            pass
    meta: dict[str, Any] = {"returncode": proc.returncode}
    if meta_path.exists():
        try:
            meta.update(json.loads(meta_path.read_text(encoding="utf-8")))
        except Exception:
            pass
    return md_text, tables, meta


# =============================================================================
# WORKER 1: Sarvam Indic OCR Bench (Tamil 299 + English 300 real scans)
# =============================================================================
def run_sarvam_benchmark() -> dict[str, Any]:
    t0 = time.perf_counter()
    sys.path.insert(0, str(PARSE_SCRIPTS))
    sys.path.insert(0, str(TMP_BASE / "sarvam"))
    import pyarrow.parquet as pq
    from PIL import Image
    import parse_records
    import metrics as sarvam_metrics

    work_dir = TMP_BASE / "sarvam"
    p0 = _download_file(
        "https://huggingface.co/datasets/sarvamai/indic-ocr-bench/resolve/main/test/test-00000-of-00002.parquet",
        work_dir / "test-00000.parquet",
        timeout=180,
    )
    p1 = _download_file(
        "https://huggingface.co/datasets/sarvamai/indic-ocr-bench/resolve/main/test/test-00001-of-00002.parquet",
        work_dir / "test-00001.parquet",
        timeout=180,
    )

    samples: list[dict[str, Any]] = []
    for pf in (p0, p1):
        tbl = pq.read_table(pf, columns=["image", "image_name", "gt", "language"])
        langs = tbl["language"].to_pylist()
        names = tbl["image_name"].to_pylist()
        gts = tbl["gt"].to_pylist()
        imgs = tbl["image"].to_pylist()
        for lang, name, gt, img_obj in zip(langs, names, gts, imgs):
            if lang in ("Tamil", "English"):
                img_bytes = img_obj["bytes"] if isinstance(img_obj, dict) else img_obj
                samples.append({"language": lang, "image_name": name, "gt": gt or "", "bytes": img_bytes})
        # Free disk immediately
        try:
            pf.unlink()
        except Exception:
            pass

    per_lang: dict[str, dict[str, Any]] = {}
    by_lang: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for s in samples:
        by_lang[s["language"]].append(s)

    for lang, items in sorted(by_lang.items()):
        cers: list[float] = []
        wers: list[float] = []
        engines: dict[str, int] = defaultdict(int)
        errors = 0
        for item in items:
            try:
                img = Image.open(io.BytesIO(item["bytes"]))
                pred, conf, lang_used, engine_used = parse_records._ocr_pil_image_auto(img)
                engines[f"{engine_used}:{lang_used}"] += 1
                m = sarvam_metrics.calculate_ocr_metrics(item["gt"], pred or "")
                cers.append(float(m["cer"]))
                wers.append(float(m["wer"]))
            except Exception:
                errors += 1
                cers.append(1.0)
                wers.append(1.0)
        mean_cer = sum(cers) / max(len(cers), 1)
        mean_wer = sum(wers) / max(len(wers), 1)
        per_lang[lang] = {
            "samples": len(items),
            "errors": errors,
            "mean_cer": round(mean_cer, 4),
            "mean_wer": round(mean_wer, 4),
            "char_accuracy_pct": round((1.0 - mean_cer) * 100.0, 2),
            "word_accuracy_pct": round((1.0 - mean_wer) * 100.0, 2),
            "engines_routed": dict(engines),
        }

    elapsed = round(time.perf_counter() - t0, 2)
    return {
        "benchmark": "Sarvam Indic OCR Bench (sarvamai/indic-ocr-bench)",
        "split": "full test split (Tamil + English)",
        "pipeline": "parse_records._ocr_pil_image_auto (unmodified auto-router)",
        "total_samples": len(samples),
        "elapsed_sec": elapsed,
        "by_language": per_lang,
    }


# =============================================================================
# WORKER 2: Tamil OCR Benchmark v1 (mvbalaji/tamil-ocr-benchmark)
# =============================================================================
def run_tamil_v1_benchmark() -> dict[str, Any]:
    t0 = time.perf_counter()
    sys.path.insert(0, str(PARSE_SCRIPTS))
    sys.path.insert(0, str(TMP_BASE / "tamil_v1"))
    from PIL import Image
    from rapidfuzz.distance import Levenshtein
    import parse_records
    import textkit

    manifest = [json.loads(l) for l in open(TMP_BASE / "tamil_v1" / "gate.jsonl", encoding="utf-8")]
    rng = random.Random(42)

    groups: dict[str, list[dict[str, Any]]] = {
        "tamil_real": [r for r in manifest if r["script"] == "tamil" and r["mode"] == "real"],
        "tamil_scrambled": [r for r in manifest if r["script"] == "tamil" and r["mode"] == "scrambled"],
        "english_latin_real": [r for r in manifest if r["script"] == "latin" and r["mode"] == "real"],
    }
    selected: dict[str, list[dict[str, Any]]] = {}
    for gname, rows in groups.items():
        rows_copy = list(rows)
        rng.shuffle(rows_copy)
        selected[gname] = rows_copy[:100]

    # Parallel image downloads
    img_dir = TMP_BASE / "tamil_v1" / "imgs"
    all_items = [(g, r) for g, rs in selected.items() for r in rs]

    def _dl_item(pair: tuple[str, dict[str, Any]]) -> tuple[str, dict[str, Any], Path | None]:
        g, r = pair
        url = f"https://huggingface.co/datasets/mvbalaji/tamil-ocr-benchmark/resolve/main/{r['image_path']}"
        dst = img_dir / f"{r['id']}.png"
        try:
            _download_file(url, dst, timeout=30)
            return g, r, dst
        except Exception:
            return g, r, None

    downloaded: dict[str, list[tuple[dict[str, Any], Path]]] = defaultdict(list)
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        for g, r, dst in ex.map(_dl_item, all_items):
            if dst is not None:
                downloaded[g].append((r, dst))

    by_group: dict[str, dict[str, Any]] = {}
    for gname, items in downloaded.items():
        g_cers: list[float] = []
        cp_cers: list[float] = []
        w_accs: list[float] = []
        engines: dict[str, int] = defaultdict(int)
        errors = 0
        for r, img_path in items:
            try:
                img = Image.open(img_path)
                pred, conf, lang_used, engine_used = parse_records._ocr_pil_image_auto(img)
                engines[f"{engine_used}:{lang_used}"] += 1
                ref_nfc = textkit.normalize(r["ground_truth"]).strip()
                hyp_nfc = textkit.normalize(pred or "").strip()

                ref_g = textkit.segment(ref_nfc)
                hyp_g = textkit.segment(hyp_nfc)
                g_dist = Levenshtein.distance(ref_g, hyp_g)
                g_cer = min(1.0, g_dist / max(len(ref_g), 1))

                cp_dist = Levenshtein.distance(ref_nfc, hyp_nfc)
                cp_cer = min(1.0, cp_dist / max(len(ref_nfc), 1))

                ref_w = ref_nfc.split()
                hyp_w = hyp_nfc.split()
                w_match = sum(1 for rw, hw in zip(ref_w, hyp_w) if rw == hw)
                w_acc = w_match / max(len(ref_w), 1)

                g_cers.append(g_cer)
                cp_cers.append(cp_cer)
                w_accs.append(w_acc)
            except Exception:
                errors += 1
                g_cers.append(1.0)
                cp_cers.append(1.0)
                w_accs.append(0.0)

        mg = sum(g_cers) / max(len(g_cers), 1)
        mc = sum(cp_cers) / max(len(cp_cers), 1)
        mw = sum(w_accs) / max(len(w_accs), 1)
        by_group[gname] = {
            "samples": len(items),
            "errors": errors,
            "grapheme_cer": round(mg, 4),
            "grapheme_accuracy_pct": round((1.0 - mg) * 100.0, 2),
            "codepoint_cer": round(mc, 4),
            "word_accuracy_pct": round(mw * 100.0, 2),
            "engines_routed": dict(engines),
        }

    elapsed = round(time.perf_counter() - t0, 2)
    return {
        "benchmark": "Tamil OCR Benchmark v1 (mvbalaji/tamil-ocr-benchmark)",
        "split": "stratified gate split (100 Tamil real, 100 Tamil scrambled, 100 English/Latin real; seed=42)",
        "pipeline": "parse_records._ocr_pil_image_auto (unmodified auto-router)",
        "total_samples": sum(len(v) for v in downloaded.values()),
        "elapsed_sec": elapsed,
        "by_group": by_group,
    }


# =============================================================================
# WORKER 3: olmOCR-Bench (allenai/olmOCR-bench — ALL 7 English + Math categories)
# =============================================================================
def _norm_olm_text(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "")
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _fuzzy_contains(haystack: str, needle: str, max_diffs: int = 0, case_sensitive: bool = False) -> bool:
    from rapidfuzz import fuzz
    from rapidfuzz.distance import Levenshtein

    h = _norm_olm_text(haystack)
    n = _norm_olm_text(needle)
    if not n:
        return True
    if not case_sensitive:
        h = h.lower()
        n = n.lower()
    if n in h:
        return True
    if max_diffs <= 0:
        return False
    # Sliding window around best partial alignment
    al = fuzz.partial_ratio_alignment(n, h)
    if al is None:
        return False
    sub = h[al.dest_start:al.dest_end]
    return Levenshtein.distance(n, sub) <= max_diffs


def _parse_md_tables(md: str) -> list[list[list[str]]]:
    """Extract Markdown pipe tables as lists of rows of cell strings."""
    tables: list[list[list[str]]] = []
    lines = md.splitlines()
    i = 0
    while i < len(lines):
        if "|" in lines[i]:
            block: list[str] = []
            while i < len(lines) and "|" in lines[i]:
                block.append(lines[i])
                i += 1
            if len(block) >= 2:
                rows: list[list[str]] = []
                for ln in block:
                    stripped = ln.strip().strip("|")
                    cells = [c.strip() for c in stripped.split("|")]
                    if all(re.fullmatch(r":?-{2,}:?", c.replace(" ", "")) or c == "" for c in cells):
                        continue
                    rows.append(cells)
                if rows:
                    tables.append(rows)
        else:
            i += 1
    return tables


def _norm_math(s: str) -> str:
    """Normalize math tokens (LaTeX & Unicode symbols) for olmOCR math comparison."""
    s = unicodedata.normalize("NFKC", s or "")
    # Map common LaTeX commands to comparable ASCII/Unicode tokens
    replacements = [
        (r"\\rightarrow|\\to", "->"),
        (r"\\leftarrow", "<-"),
        (r"\\infty", "inf"),
        (r"∞", "inf"),
        (r"\\leq|\\le", "<="),
        (r"≤", "<="),
        (r"\\geq|\\ge", ">="),
        (r"≥", ">="),
        (r"\\neq|\\ne", "!="),
        (r"≠", "!="),
        (r"\\times", "*"),
        (r"×", "*"),
        (r"\\cdot", "*"),
        (r"\\pm", "+-"),
        (r"±", "+-"),
        (r"\\frac", ""),
        (r"\\left|\\right|\\bigl|\\bigr|\\mathcal|\\mathbf|\\mathrm|\\text|\\operatorname|\\displaystyle", ""),
        (r"[\\{}\s$]", ""),
    ]
    out = s
    for pat, rep in replacements:
        out = re.sub(pat, rep, out)
    return out.lower()


def _eval_olm_test(test: dict[str, Any], md_text: str, tables_json: list[dict[str, Any]]) -> bool:
    ttype = test.get("type")
    max_diffs = int(test.get("max_diffs") or 0)
    cs = bool(test.get("case_sensitive", False))

    if ttype == "baseline":
        return len(_norm_olm_text(md_text)) > 10

    if ttype == "present":
        return _fuzzy_contains(md_text, test.get("text", ""), max_diffs=max_diffs, case_sensitive=cs)

    if ttype == "absent":
        return not _fuzzy_contains(md_text, test.get("text", ""), max_diffs=max_diffs, case_sensitive=cs)

    if ttype == "order":
        h = _norm_olm_text(md_text).lower()
        b = _norm_olm_text(test.get("before", "")).lower()
        a = _norm_olm_text(test.get("after", "")).lower()
        if not b or not a:
            return False
        ib = h.find(b)
        ia = h.find(a)
        if ib == -1 or ia == -1:
            from rapidfuzz import fuzz
            alb = fuzz.partial_ratio_alignment(b, h)
            ala = fuzz.partial_ratio_alignment(a, h)
            if alb and ala and alb.score >= 85 and ala.score >= 85:
                return alb.dest_start < ala.dest_start
            return False
        return ib < ia

    if ttype == "table":
        cell_target = _norm_olm_text(test.get("cell", ""))
        all_grids = _parse_md_tables(md_text)
        for t in tables_json:
            rows = t.get("rows") or t.get("data")
            if isinstance(rows, list) and rows and isinstance(rows[0], list):
                all_grids.append([[str(c or "").strip() for c in r] for r in rows])
        for grid in all_grids:
            for r_idx, row in enumerate(grid):
                for c_idx, val in enumerate(row):
                    if _fuzzy_contains(val, cell_target, max_diffs=max_diffs, case_sensitive=cs):
                        ok = True
                        if test.get("up"):
                            up_ok = any(
                                c_idx < len(grid[rr]) and _fuzzy_contains(grid[rr][c_idx], test["up"], max_diffs=max_diffs, case_sensitive=cs)
                                for rr in range(0, r_idx)
                            )
                            ok = ok and up_ok
                        if test.get("down"):
                            dn_ok = any(
                                c_idx < len(grid[rr]) and _fuzzy_contains(grid[rr][c_idx], test["down"], max_diffs=max_diffs, case_sensitive=cs)
                                for rr in range(r_idx + 1, len(grid))
                            )
                            ok = ok and dn_ok
                        if test.get("left"):
                            lt_ok = any(
                                _fuzzy_contains(row[cc], test["left"], max_diffs=max_diffs, case_sensitive=cs)
                                for cc in range(0, c_idx)
                            )
                            ok = ok and lt_ok
                        if test.get("right"):
                            rt_ok = any(
                                _fuzzy_contains(row[cc], test["right"], max_diffs=max_diffs, case_sensitive=cs)
                                for cc in range(c_idx + 1, len(row))
                            )
                            ok = ok and rt_ok
                        if ok:
                            return True
        return False

    if ttype == "math":
        from rapidfuzz import fuzz
        m_ref = _norm_math(test.get("math", ""))
        m_doc = _norm_math(md_text)
        if not m_ref:
            return True
        if m_ref in m_doc:
            return True
        # Strict normalized math match (must achieve >= 90% partial similarity on non-trivial formula)
        if len(m_ref) >= 6:
            return fuzz.partial_ratio(m_ref, m_doc) >= 90.0
        return False

    return False


def run_olmocr_benchmark() -> dict[str, Any]:
    t0 = time.perf_counter()
    cats = [
        "arxiv_math",
        "headers_footers",
        "long_tiny_text",
        "multi_column",
        "old_scans",
        "old_scans_math",
        "table_tests",
    ]
    rng = random.Random(42)
    pdfs_per_cat = 15

    cat_tests: dict[str, dict[str, list[dict[str, Any]]]] = {}
    needed_pdfs: set[str] = set()
    for cat in cats:
        rows = [json.loads(l) for l in open(TMP_BASE / "olmocr" / f"{cat}.jsonl", encoding="utf-8")]
        by_pdf: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for r in rows:
            by_pdf[r["pdf"]].append(r)
        pdf_list = sorted(by_pdf.keys())
        rng.shuffle(pdf_list)
        chosen = pdf_list[:pdfs_per_cat]
        cat_tests[cat] = {p: by_pdf[p] for p in chosen}
        needed_pdfs.update(chosen)

    # Download chosen PDFs in parallel
    pdf_root = TMP_BASE / "olmocr" / "pdfs"

    def _dl_pdf(rel_pdf: str) -> tuple[str, Path | None]:
        url = f"https://huggingface.co/datasets/allenai/olmOCR-bench/resolve/main/bench_data/pdfs/{rel_pdf}"
        dst = pdf_root / rel_pdf
        try:
            _download_file(url, dst, timeout=45)
            return rel_pdf, dst
        except Exception:
            return rel_pdf, None

    pdf_paths: dict[str, Path] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        for rel, dst in ex.map(_dl_pdf, sorted(needed_pdfs)):
            if dst is not None:
                pdf_paths[rel] = dst

    # Run unmodified extract_pdf.py on each unique PDF
    extracted_cache: dict[str, tuple[str, list[dict[str, Any]], bool]] = {}
    with tempfile.TemporaryDirectory(prefix="olmocr_out_") as tmp_out:
        for idx, (rel, pdf_path) in enumerate(sorted(pdf_paths.items())):
            try:
                md_text, tables_json, meta = _run_extract_pdf(pdf_path, Path(tmp_out) / f"p_{idx}", timeout=90)
                extracted_cache[rel] = (md_text, tables_json, True)
            except Exception:
                extracted_cache[rel] = ("", [], False)

    by_category: dict[str, dict[str, Any]] = {}
    cat_rates: list[float] = []
    total_passed = 0
    total_tests = 0
    for cat in cats:
        c_pass = 0
        c_tot = 0
        c_pdfs = 0
        for rel, tests in cat_tests[cat].items():
            if rel not in extracted_cache:
                continue
            c_pdfs += 1
            md_text, tables_json, _ = extracted_cache[rel]
            for t in tests:
                c_tot += 1
                if _eval_olm_test(t, md_text, tables_json):
                    c_pass += 1
        rate = (c_pass / max(c_tot, 1)) * 100.0
        cat_rates.append(rate)
        total_passed += c_pass
        total_tests += c_tot
        by_category[cat] = {
            "pdfs_evaluated": c_pdfs,
            "tests_passed": c_pass,
            "tests_total": c_tot,
            "pass_rate_pct": round(rate, 2),
        }

    elapsed = round(time.perf_counter() - t0, 2)
    return {
        "benchmark": "olmOCR-Bench (allenai/olmOCR-bench)",
        "split": f"stratified {pdfs_per_cat} PDFs/category across all 7 English + Math categories (seed=42)",
        "pipeline": "extract_pdf.py --lang auto (unmodified)",
        "pdfs_evaluated": len(extracted_cache),
        "total_tests_passed": total_passed,
        "total_tests": total_tests,
        "macro_category_pass_rate_pct": round(sum(cat_rates) / max(len(cat_rates), 1), 2),
        "micro_pass_rate_pct": round((total_passed / max(total_tests, 1)) * 100.0, 2),
        "elapsed_sec": elapsed,
        "by_category": by_category,
    }


# =============================================================================
# WORKER 4: OmniDocBench (opendatalab/OmniDocBench — English + Math ONLY, ZERO Chinese)
# =============================================================================
def _html_table_cells(html: str) -> list[str]:
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html or "", "lxml")
    return [re.sub(r"\s+", " ", td.get_text(" ", strip=True)).strip() for td in soup.find_all(["td", "th"]) if td.get_text(strip=True)]


def _norm_ned(ref: str, hyp: str) -> float:
    from rapidfuzz.distance import Levenshtein
    r = re.sub(r"\s+", " ", unicodedata.normalize("NFKC", ref or "")).strip()
    h = re.sub(r"\s+", " ", unicodedata.normalize("NFKC", hyp or "")).strip()
    if not r and not h:
        return 0.0
    if not r or not h:
        return 1.0
    return min(1.0, Levenshtein.distance(r, h) / max(len(r), len(h)))


def run_omnidoc_benchmark() -> dict[str, Any]:
    t0 = time.perf_counter()
    from rapidfuzz import fuzz

    od = json.load(open(TMP_BASE / "omnidoc" / "OmniDocBench.json", encoding="utf-8"))
    # Strict filter: English ONLY (zero simplified/traditional Chinese, zero en_ch_mixed)
    en_pages = [
        p for p in od
        if p.get("page_info", {}).get("page_attribute", {}).get("language") == "english"
    ]

    rng = random.Random(42)
    by_src: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for p in en_pages:
        src = p["page_info"]["page_attribute"].get("data_source", "unknown")
        by_src[src].append(p)

    # Stratified 60 English pages ensuring strong coverage of tables AND math equations
    chosen: list[dict[str, Any]] = []
    chosen_ids: set[str] = set()

    # First ensure every English data_source gets represented (up to 7 per source, prioritizing pages with tables/equations)
    for src, pages in sorted(by_src.items()):
        rich = [p for p in pages if any(d.get("category_type") in ("table", "equation_isolated") for d in p.get("layout_dets", []))]
        rest = [p for p in pages if p not in rich]
        rng.shuffle(rich)
        rng.shuffle(rest)
        take = (rich[:5] + rest[:2])[:7]
        for p in take:
            img_name = p["page_info"]["image_path"]
            if img_name not in chosen_ids:
                chosen.append(p)
                chosen_ids.add(img_name)

    # Top up to 60 with remaining English pages containing tables/equations first
    rem = [p for p in en_pages if p["page_info"]["image_path"] not in chosen_ids]
    rem_rich = [p for p in rem if any(d.get("category_type") in ("table", "equation_isolated") for d in p.get("layout_dets", []))]
    rng.shuffle(rem_rich)
    for p in rem_rich:
        if len(chosen) >= 60:
            break
        chosen.append(p)
        chosen_ids.add(p["page_info"]["image_path"])

    # Download chosen English page images in parallel
    img_root = TMP_BASE / "omnidoc" / "imgs"

    def _dl_img(p: dict[str, Any]) -> tuple[dict[str, Any], Path | None]:
        img_name = p["page_info"]["image_path"]
        url = f"https://huggingface.co/datasets/opendatalab/OmniDocBench/resolve/main/images/{img_name}"
        dst = img_root / img_name
        try:
            _download_file(url, dst, timeout=45)
            return p, dst
        except Exception:
            return p, None

    downloaded: list[tuple[dict[str, Any], Path]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        for p, dst in ex.map(_dl_img, chosen):
            if dst is not None:
                downloaded.append((p, dst))

    text_neds: list[float] = []
    table_recalls: list[float] = []
    table_sims: list[float] = []
    math_sims: list[float] = []
    by_source: dict[str, list[float]] = defaultdict(list)
    pages_with_tables = 0
    pages_with_math = 0
    errors = 0

    with tempfile.TemporaryDirectory(prefix="omnidoc_out_") as tmp_out:
        for idx, (p, img_path) in enumerate(downloaded):
            src = p["page_info"]["page_attribute"].get("data_source", "unknown")
            try:
                md_text, tables_json, _ = _run_extract_pdf(img_path, Path(tmp_out) / f"od_{idx}", timeout=90)
            except Exception:
                errors += 1
                continue

            # Strip "## Page 1" wrapper added by extract_pdf.py
            pred_clean = re.sub(r"^##\s*Page\s+\d+\s*", "", md_text or "").strip()

            dets = sorted(
                p.get("layout_dets", []),
                key=lambda d: int(d["order"]) if str(d.get("order", "")).isdigit() else 99999,
            )

            # 1. Text blocks (exclude headers/footers/page_number/abandon/figure)
            gt_texts = [
                d.get("text", "")
                for d in dets
                if d.get("category_type") in ("text_block", "title", "reference", "figure_caption", "table_caption")
                and d.get("text")
            ]
            if gt_texts:
                gt_full = "\n".join(gt_texts)
                # Strip markdown table pipes from pred when comparing pure prose text
                ned = _norm_ned(gt_full, pred_clean)
                text_neds.append(ned)
                by_source[src].append((1.0 - ned) * 100.0)

            # 2. Tables (cell recall & fuzzy similarity against extracted text + structured tables)
            gt_tables = [d for d in dets if d.get("category_type") == "table" and d.get("html")]
            if gt_tables:
                pages_with_tables += 1
                pred_table_blob = pred_clean + "\n" + json.dumps(tables_json, ensure_ascii=False)
                pred_blob_norm = re.sub(r"\s+", " ", unicodedata.normalize("NFKC", pred_table_blob)).lower()
                for gt_t in gt_tables:
                    cells = _html_table_cells(gt_t.get("html", ""))
                    if not cells:
                        continue
                    hits = 0
                    sim_sum = 0.0
                    for c in cells:
                        cn = c.lower()
                        if cn in pred_blob_norm:
                            hits += 1
                            sim_sum += 100.0
                        else:
                            sc = fuzz.partial_ratio(cn, pred_blob_norm)
                            sim_sum += sc
                            if sc >= 85.0:
                                hits += 1
                    table_recalls.append((hits / len(cells)) * 100.0)
                    table_sims.append(sim_sum / len(cells))

            # 3. Isolated math equations
            gt_eqs = [d for d in dets if d.get("category_type") == "equation_isolated" and d.get("latex")]
            if gt_eqs:
                pages_with_math += 1
                pred_math_norm = _norm_math(pred_clean)
                for eq in gt_eqs:
                    ref_m = _norm_math(eq.get("latex", ""))
                    if len(ref_m) < 3:
                        continue
                    sc = 100.0 if ref_m in pred_math_norm else fuzz.partial_ratio(ref_m, pred_math_norm)
                    math_sims.append(sc)

    mean_text_ned = sum(text_neds) / max(len(text_neds), 1)
    text_score = (1.0 - mean_text_ned) * 100.0
    table_recall = sum(table_recalls) / max(len(table_recalls), 1) if table_recalls else 0.0
    table_sim = sum(table_sims) / max(len(table_sims), 1) if table_sims else 0.0
    math_score = sum(math_sims) / max(len(math_sims), 1) if math_sims else 0.0

    elapsed = round(time.perf_counter() - t0, 2)
    return {
        "benchmark": "OmniDocBench (opendatalab/OmniDocBench — English + Math ONLY, Zero Chinese)",
        "split": f"stratified {len(downloaded)} English pages across {len(by_source)} document types (seed=42)",
        "pipeline": "extract_pdf.py --lang auto (unmodified)",
        "pages_evaluated": len(downloaded),
        "errors": errors,
        "text_pages": len(text_neds),
        "text_edit_distance_ned": round(mean_text_ned, 4),
        "text_score_pct": round(text_score, 2),
        "table_pages": pages_with_tables,
        "tables_evaluated": len(table_recalls),
        "table_cell_recall_pct": round(table_recall, 2),
        "table_cell_similarity_pct": round(table_sim, 2),
        "math_pages": pages_with_math,
        "equations_evaluated": len(math_sims),
        "math_normalized_similarity_pct": round(math_score, 2),
        "by_document_type_text_pct": {
            k: {"pages": len(v), "text_score_pct": round(sum(v) / len(v), 2)}
            for k, v in sorted(by_source.items())
        },
        "elapsed_sec": elapsed,
    }


def main() -> None:
    t_all = time.perf_counter()
    print(f"[{datetime.now(timezone.utc).isoformat()}] Launching 4 public benchmarks in parallel...", flush=True)

    tasks = {
        "sarvam_indic_ocr_bench": run_sarvam_benchmark,
        "tamil_ocr_benchmark_v1": run_tamil_v1_benchmark,
        "olmocr_bench": run_olmocr_benchmark,
        "omnidocbench_en_math": run_omnidoc_benchmark,
    }

    results: dict[str, Any] = {}
    with concurrent.futures.ProcessPoolExecutor(max_workers=4) as ex:
        fut_map = {ex.submit(fn): name for name, fn in tasks.items()}
        for fut in concurrent.futures.as_completed(fut_map):
            name = fut_map[fut]
            try:
                res = fut.result()
                results[name] = res
                print(f"[DONE] {name} in {res.get('elapsed_sec')}s", flush=True)
            except Exception as e:
                import traceback
                results[name] = {"error": str(e), "traceback": traceback.format_exc()}
                print(f"[ERROR] {name}: {e}", flush=True)

    report = {
        "benchmark_suite": "Cyber-Arc Public OCR & Universal Document Parsing Benchmark Suite",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "total_wall_sec": round(time.perf_counter() - t_all, 2),
        "hardware": "CPU-only sandbox (4 vCPU, deterministic PyMuPDF + pdfplumber + Tesseract tam+eng + RapidOCR PP-OCRv6; zero GPU VLM)",
        "chinese_excluded": True,
        "english_and_math_included": True,
        "results": results,
    }

    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUT_JSON.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Saved report -> {OUT_JSON} (total wall: {report['total_wall_sec']}s)", flush=True)

    # Clean up large temporary public datasets
    shutil.rmtree(TMP_BASE, ignore_errors=True)
    print("Cleaned up /tmp/public_benchmarks", flush=True)


if __name__ == "__main__":
    main()
