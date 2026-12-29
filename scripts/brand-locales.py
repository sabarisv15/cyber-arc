#!/usr/bin/env python3
"""Repeatable brand normalization for ArcNave locale JSON files.

Replaces user-facing upstream brand names (`OpenCode`) and website URLs (`opencode.ai`)
inside locale string VALUES across desktop and built-in plugin locales, while strictly
preserving:
  - JSON keys
  - Template placeholders (`{{...}}`)
  - Internal technical tokens required for stock OpenCode / Arc Harness compatibility
    (OPENCODE_* env vars, opencode.json / opencode.jsonc config filenames, and `opencode <cmd>`
    CLI commands).

Usage:
  python3 scripts/brand-locales.py --check
  python3 scripts/brand-locales.py --apply
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DESKTOP = ROOT / "ui" / "packages" / "desktop"

LOCALE_GLOBS = [
    str(DESKTOP / "crates" / "opencode-i18n" / "locales" / "**" / "*.json"),
    str(DESKTOP / "plugins" / "*" / "locales" / "*.json"),
]

# Protect technical tokens and template placeholders during replacement.
PROTECT_RE = re.compile(
    r"\{\{[^}]+\}\}"
    r"|OPENCODE_[A-Z0-9_]+"
    r"|opencode\.jsonc?"
    r"|\bopencode\s+(?:pair|service|serve|cli|auth|upgrade|models|run|web|attach)\b"
)

URL_RE = re.compile(r"(https?://)?(?:www\.)?opencode\.ai(?![A-Za-z0-9_-])", re.IGNORECASE)
BRAND_RE = re.compile(r"(?<![A-Za-z0-9_])OpenCode")
ANOMALY_RE = re.compile(r"Anomaly\s+Innovations(?:,\s*Inc\.?)?", re.IGNORECASE)

KEY_OVERRIDES: dict[str, str] = {
    "settings.about.copyright": "© ArcNave",
    "settings.about.website": "arcnave.in",
    "settings.about.trademark": "ArcNave — Offline AI Workspace",
}

EN_KEY_OVERRIDES: dict[str, str] = {
    "settings.about.description": "ArcNave, the offline AI workspace",
    "settings.about.typeset": "Typeset in arcnave Glide, Curious Sans and Curious Serif",
}


def normalize_value(text: str, key: str = "", is_en: bool = False) -> str:
    if key in KEY_OVERRIDES:
        return KEY_OVERRIDES[key]
    if is_en and key in EN_KEY_OVERRIDES:
        return EN_KEY_OVERRIDES[key]

    tokens: list[str] = []

    def _stash(m: re.Match[str]) -> str:
        tokens.append(m.group(0))
        return f"\x00TOK{len(tokens) - 1}\x00"

    masked = PROTECT_RE.sub(_stash, text)
    masked = URL_RE.sub(lambda m: f"{m.group(1) or ''}arcnave.in", masked)
    masked = ANOMALY_RE.sub("ArcNave", masked)
    masked = BRAND_RE.sub("ArcNave", masked)

    for idx, tok in enumerate(tokens):
        masked = masked.replace(f"\x00TOK{idx}\x00", tok)
    return masked


def iter_locale_files() -> list[Path]:
    paths: list[Path] = []
    for pattern in LOCALE_GLOBS:
        paths.extend(Path(p) for p in sorted(glob.glob(pattern, recursive=True)))
    # Skip locales.json manifest (not a key->string translation map).
    return [p for p in paths if p.name != "locales.json"]


def main() -> int:
    parser = argparse.ArgumentParser(description="Normalize ArcNave brand text in locale JSON files.")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="Exit non-zero if any brand/URL leak remains.")
    mode.add_argument("--apply", action="store_true", help="Rewrite locale files in place.")
    args = parser.parse_args()

    changed_files = 0
    changed_keys = 0

    for path in iter_locale_files():
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw)
        if not isinstance(data, dict):
            continue

        file_changes = 0
        new_data = {}
        is_en = path.name == "en.json"
        for k, v in data.items():
            if isinstance(v, str):
                nv = normalize_value(v, key=k, is_en=is_en)
                if nv != v:
                    file_changes += 1
                new_data[k] = nv
            else:
                new_data[k] = v

        if file_changes:
            changed_files += 1
            changed_keys += file_changes
            if args.apply:
                trailing = "\n" if raw.endswith("\n") else ""
                path.write_text(
                    json.dumps(new_data, ensure_ascii=False, indent=2) + trailing,
                    encoding="utf-8",
                )

    action = "Updated" if args.apply else "Found leaks in"
    print(f"{action} {changed_files} locale files ({changed_keys} keys).")
    if args.check and changed_keys > 0:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
