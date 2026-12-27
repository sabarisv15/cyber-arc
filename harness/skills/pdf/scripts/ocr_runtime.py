"""Shared, offline OCR transport and bounded per-request diagnostics.

Never record headers, URLs, file names, document contents or exception messages.
"""
from __future__ import annotations

import json
import math
import sys
import threading
import time
import urllib.request
from collections import Counter, deque
from urllib.parse import urlsplit, urlunsplit

_state = threading.local()
_health_lock = threading.Lock()
_health = {}


def reset():
    _state.counts = Counter()
    _state.events = deque(maxlen=128)
    _state.page = None


def page(number):
    _state.page = number


def event(stage, outcome, **fields):
    if not hasattr(_state, "events"):
        reset()
    row = {"stage": stage, "outcome": outcome, **fields}
    if _state.page is not None:
        row["page"] = _state.page
    _state.counts[f"{stage}.{outcome}"] += 1
    _state.events.append(row)
    if outcome == "error":
        print(json.dumps({"ocr_event": row}), file=sys.stderr, flush=True)


def error(stage, exc=None):
    exc = exc if exc is not None else sys.exc_info()[1]
    info = {"error_type": type(exc).__name__}
    status = getattr(exc, "code", None)
    if isinstance(status, int):
        info["http_status"] = status
    if isinstance(exc, InvalidResponse):
        info["reason"] = exc.reason
    event(stage, "error", **info)


def snapshot():
    if not hasattr(_state, "events"):
        reset()
    return {"counts": dict(_state.counts), "events": list(_state.events),
            "omitted": sum(_state.counts.values()) - len(_state.events)}


def merge(data):
    if not hasattr(_state, "events"):
        reset()
    _state.counts.update(data["counts"])
    _state.events.extend(data["events"])


class InvalidResponse(ValueError):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def chat_url(base):
    parts = urlsplit(base.strip())
    if (parts.scheme not in ("http", "https") or not parts.hostname or parts.username is not None
            or parts.fragment or parts.port == 0):
        raise ValueError("invalid OCR service address")
    path = parts.path.rstrip("/")
    if not path:
        path = "/v1"
    if not path.endswith("/chat/completions"):
        path += "/chat/completions"
    return urlunsplit(parts._replace(path=path))


def chat(base, payload, headers, timeout):
    if not math.isfinite(timeout) or timeout <= 0 or not payload["model"]:
        raise ValueError("invalid OCR settings")
    req = urllib.request.Request(chat_url(base), data=json.dumps(payload).encode(),
                                 headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as response:
        data = json.load(response)
    choices = data.get("choices") if isinstance(data, dict) else None
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        raise InvalidResponse("missing_choices")
    choice = choices[0]
    if choice.get("finish_reason") not in (None, "stop"):
        raise InvalidResponse("incomplete_completion")
    message = choice.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, str) or not content.strip():
        raise InvalidResponse("empty_content")
    return content.strip()


def service_url(url):
    """Cache healthy results briefly. Never permanently cache a transient outage."""
    if not url:
        return ""
    with _health_lock:
        if _health.get(url, 0) > time.monotonic():
            return url
        try:
            with urllib.request.urlopen(f"{url}/health", timeout=2.0) as response:
                if response.status != 200 or json.load(response).get("status") != "ok":
                    raise InvalidResponse("unhealthy")
        except Exception as exc:
            error("paddle_health", exc)
            return ""
        _health[url] = time.monotonic() + 5.0
        return url


def predict(url, payload, timeout):
    event("paddle", "attempt")
    try:
        req = urllib.request.Request(f"{url}/predict", data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as response:
            data = json.load(response)
        if not isinstance(data, dict) or data.get("ok") is not True:
            raise InvalidResponse("backend_error")
        pages = data.get("pages")
        if not isinstance(pages, list) or not pages:
            raise InvalidResponse("no_pages")
        for i, item in enumerate(pages):
            if not isinstance(item, dict) or not isinstance(item.get("markdown"), str):
                raise InvalidResponse("bad_page")
            if not item["markdown"].strip():
                event("paddle", "empty_page", batch_index=i)
            for warning in item.get("warnings", []):
                if isinstance(warning, dict):
                    event("paddle_service", "warning", batch_index=i,
                          stage_name=warning.get("stage"), error_type=warning.get("error_type"))
    except Exception as exc:
        with _health_lock:
            _health.pop(url, None)
        error("paddle", exc)
        raise
    event("paddle", "success", pages=len(pages))
    return pages
