#!/usr/bin/env python3
"""
Local offline HTTP microservice for official PaddleOCR 3.8.0 (`PaddleOCRVL`, pipeline_version="v1.8").

Keeps `PP-DocLayoutV4` warm on GPU while forwarding VLM recognition to the configured
local inference backend (`llama-cpp-server`, `vllm-server`, `mlx-vlm-server`, `sglang-server`,
or `paddle_dynamic`), eliminating per-document model reload latency when `extract_pdf.py`
is invoked repeatedly as a CLI subprocess.

100% offline: binds strictly to 127.0.0.1.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from bs4 import BeautifulSoup
from paddleocr import PaddleOCRVL
import ocr_runtime as _ocr

_IMG_DIV_RE = re.compile(r"<div[^>]*>\s*<img\b[^>]*>\s*</div>", re.I | re.S)
_IMG_TAG_RE = re.compile(r"<img\b[^>]*>", re.I)

_PIPE: PaddleOCRVL | None = None
_LOCK = threading.Lock()


def _clean_paddle_markdown(md: str) -> str:
    md = _IMG_DIV_RE.sub("", md or "")
    md = _IMG_TAG_RE.sub("", md)
    md = re.sub(r"\n{3,}", "\n\n", md)
    return md.strip()


def _extract_html_tables(md: str) -> list[list[list[str]]]:
    tables: list[list[list[str]]] = []
    if "<table" not in (md or "").lower():
        return tables
    soup = BeautifulSoup(md, "html.parser")
    for tbl in soup.find_all("table"):
        rows: list[list[str]] = []
        for tr in tbl.find_all("tr"):
            row: list[str] = []
            for cell in tr.find_all(["th", "td"]):
                txt = " ".join(cell.get_text(" ", strip=True).split())
                try:
                    cs = max(1, int(cell.get("colspan", 1)))
                except (ValueError, TypeError):
                    _ocr.error("table_colspan")
                    cs = 1
                row.append(txt)
                for _ in range(cs - 1):
                    row.append("")
            if row and any(c for c in row):
                rows.append(row)
        if rows:
            tables.append(rows)
    return tables


def _extract_layout_page(res: Any, page_number: int = 1) -> dict[str, Any]:
    """Extract pixel-space layout items from official PaddleOCRVLResult."""
    w = 0
    h = 0
    try:
        if hasattr(res, "__getitem__"):
            raw_w = res["width"] if "width" in res else 0
            raw_h = res["height"] if "height" in res else 0
            w = int(raw_w[0] if isinstance(raw_w, list) else raw_w)
            h = int(raw_h[0] if isinstance(raw_h, list) else raw_h)
    except (ValueError, TypeError, KeyError, IndexError):
        _ocr.error("layout_size")
    if (w <= 0 or h <= 0) and hasattr(res, "get"):
        try:
            inp = res.get("input_img")
            if inp is not None and hasattr(inp, "shape") and len(inp.shape) >= 2:
                h, w = int(inp.shape[0]), int(inp.shape[1])
        except (ValueError, TypeError, IndexError):
            _ocr.error("layout_image")
    items: list[dict[str, Any]] = []
    blocks = res.get("parsing_res_list", [])
    for blk in blocks or []:
        try:
            bbox = getattr(blk, "bbox", None)
            if bbox is None or len(bbox) < 4:
                raise _ocr.InvalidResponse("missing_bbox")
            items.append(
                {
                    "bbox": [int(x) for x in bbox[:4]],
                    "label": str(getattr(blk, "label", "") or "").strip().lower(),
                    "text": str(getattr(blk, "content", "") or ""),
                }
            )
        except (ValueError, TypeError, IndexError, OverflowError):
            _ocr.error("layout_block")
    return {"page_number": page_number, "width": w, "height": h, "items": items}


def _res_to_payload(res: Any, page_number: int = 1) -> dict[str, Any]:
    _ocr.reset()
    _ocr.page(page_number)
    raw_md = ""
    try:
        m = res.markdown
        if isinstance(m, dict):
            raw_md = str(m.get("markdown_texts", "") or "")
        elif isinstance(m, str):
            raw_md = m
        else:
            raise _ocr.InvalidResponse("bad_markdown")
    except Exception:
        _ocr.error("render_markdown")
        raise
    md = _clean_paddle_markdown(raw_md)
    tables = _extract_html_tables(md)
    layout_page = _extract_layout_page(res, page_number=page_number)
    return {"markdown": md, "tables": tables, "layout_pages": [layout_page],
            "warnings": _ocr.snapshot()["events"]}


def _res_has_image_blocks(res: Any) -> tuple[int, int]:
    """Count (image_or_chart_blocks, text_or_table_blocks) from official PaddleOCRVLResult."""
    img_n = 0
    txt_n = 0
    try:
        blocks = res["parsing_res_list"] if hasattr(res, "__getitem__") else []
        for blk in blocks or []:
            lbl = str(getattr(blk, "label", "") or "").lower()
            if lbl in ("image", "figure") or (lbl == "chart" and not getattr(blk, "content", "")):
                img_n += 1
            elif lbl in ("text", "paragraph_title", "doc_title", "table", "display_formula", "chart"):
                txt_n += 1
    except Exception:
        _ocr.error("count_image_blocks")
    return img_n, txt_n


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args: Any) -> None:
        return

    def _send_json(self, status: int, obj: dict[str, Any]) -> None:
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        if self.path.rstrip("/") == "/health":
            self._send_json(200, {"status": "ok", "pipeline": "PaddleOCR-VL-1.8"})
        else:
            self._send_json(404, {"error": "not found"})

    def do_POST(self) -> None:
        if self.path.rstrip("/") != "/predict":
            self._send_json(404, {"error": "not found"})
            return
        try:
            n = int(self.headers.get("Content-Length") or "0")
            if n <= 0:
                raise ValueError("invalid length")
            body = json.loads(self.rfile.read(n).decode("utf-8"))
            if not isinstance(body, dict):
                raise ValueError("object expected")
        except Exception as exc:
            _ocr.error("bad_request", exc)
            self._send_json(400, {"error": "invalid request"})
            return

        file_path = body.get("file_path")
        image_b64 = body.get("image_b64")
        use_layout = bool(body.get("use_layout_detection", True))
        use_layout_deform = bool(body.get("use_layout_deform", True))
        use_chart = body.get("use_chart_recognition", False)
        if not isinstance(use_chart, bool):
            self._send_json(400, {"error": "use_chart_recognition must be a boolean"})
            return
        raw_img_ocr = body.get("use_ocr_for_image_block", "auto")
        auto_img_ocr = isinstance(raw_img_ocr, str) and raw_img_ocr.strip().lower() == "auto"
        use_ocr_for_image_block = False if auto_img_ocr else bool(raw_img_ocr)
        tmp_file: Path | None = None
        t0 = time.perf_counter()
        try:
            if image_b64:
                raw = base64.b64decode(image_b64, validate=True)
                fd, tmp_name = tempfile.mkstemp(prefix="pvl_", suffix=".png")
                os.close(fd)
                tmp_file = Path(tmp_name)
                tmp_file.write_bytes(raw)
                target = str(tmp_file)
            elif file_path and Path(file_path).is_file():
                target = str(file_path)
            else:
                self._send_json(400, {"error": "provide file_path or image_b64"})
                return

            assert _PIPE is not None
            with _LOCK:
                outs = list(
                    _PIPE.predict(
                        target,
                        use_layout_detection=use_layout,
                        use_layout_deform=use_layout_deform,
                        use_chart_recognition=use_chart,
                        use_ocr_for_image_block=use_ocr_for_image_block,
                    )
                )
                if not outs:
                    raise _ocr.InvalidResponse("no_pages")
                pages = [_res_to_payload(r, page_number=i + 1) for i, r in enumerate(outs)]
                # Official PaddleOCR-VL-1.8 defaults use_ocr_for_image_block=False so photo/figure
                # labels do not leak into prose. In "auto" mode, retry True ONLY on single-page
                # graphic/slide inputs where image blocks dominate and extracted text is sparse.
                if auto_img_ocr and len(outs) == 1:
                    md0 = (pages[0].get("markdown") or "").strip()
                    img_n, txt_n = _res_has_image_blocks(outs[0])
                    if img_n > 0 and (len(md0) < 350 or (img_n >= max(1, txt_n) and len(md0) < 800)):
                        outs_img = list(
                            _PIPE.predict(
                                target,
                                use_layout_detection=use_layout,
                                use_layout_deform=use_layout_deform,
                                use_chart_recognition=use_chart,
                                use_ocr_for_image_block=True,
                            )
                        )
                        pages_img = [_res_to_payload(r, page_number=i + 1) for i, r in enumerate(outs_img)]
                        if pages_img and len((pages_img[0].get("markdown") or "").strip()) > len(md0) + 40:
                            pages = pages_img
            self._send_json(
                200,
                {
                    "ok": True,
                    "pages": pages,
                    "elapsed_sec": round(time.perf_counter() - t0, 3),
                },
            )
        except Exception as exc:
            _ocr.error("paddle_request", exc)
            self._send_json(500, {"ok": False, "error": type(exc).__name__})
        finally:
            if tmp_file is not None:
                try:
                    tmp_file.unlink(missing_ok=True)
                except OSError:
                    _ocr.error("cleanup")


def main() -> None:
    global _PIPE
    ap = argparse.ArgumentParser(description="Local offline PaddleOCR-VL-1.8 HTTP service")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8119)
    ap.add_argument("--device", default=os.environ.get("CYBERARC_PADDLEOCRVL_DEVICE", "gpu:0"))
    ap.add_argument("--backend", default=os.environ.get("CYBERARC_PADDLEOCRVL_BACKEND", "llama-cpp-server"))
    ap.add_argument("--server-url", default=os.environ.get("CYBERARC_PADDLEOCRVL_URL", "http://127.0.0.1:8118/v1"))
    ap.add_argument("--model-name", default=os.environ.get("CYBERARC_PADDLEOCRVL_MODEL", "PaddleOCR-VL-1.8-0.9B"))
    ap.add_argument("--concurrency", type=int, default=int(os.environ.get("CYBERARC_PADDLEOCRVL_CONCURRENCY", "4")))
    args = ap.parse_args()

    kw: dict[str, Any] = {
        "pipeline_version": "v1.8",
        "device": args.device,
        "use_queues": True,
        "use_layout_deform": True,
    }
    if args.backend and args.backend != "paddle_dynamic" and args.server_url:
        kw["vl_rec_backend"] = args.backend
        kw["vl_rec_server_url"] = args.server_url
        kw["vl_rec_api_model_name"] = args.model_name
        kw["vl_rec_max_concurrency"] = max(1, args.concurrency)

    print(f"Initializing PaddleOCR-VL-1.8 service ({kw})...", flush=True)
    _PIPE = PaddleOCRVL(**kw)
    srv = ThreadingHTTPServer((args.host, args.port), _Handler)
    print(f"PaddleOCR-VL-1.8 service listening on http://{args.host}:{args.port}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
