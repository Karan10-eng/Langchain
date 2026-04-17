from __future__ import annotations

import json
import os
from typing import Any


def trace(label: str, payload: Any) -> None:
    try:
        rendered = json.dumps(payload, indent=2, default=str)
    except Exception:
        rendered = str(payload)
    print(f'[{label}] {rendered}', flush=True)


def debug_breakpoint(label: str, payload: Any | None = None) -> None:
    enabled = (os.getenv('SUMMARY_SHARE_DEBUG_BREAKPOINTS') or '').strip().lower()
    if enabled not in {'1', 'true', 'yes', 'on'}:
        return

    requested_labels = {
        item.strip()
        for item in (os.getenv('SUMMARY_SHARE_DEBUG_LABELS') or '').split(',')
        if item.strip()
    }
    if requested_labels and label not in requested_labels:
        return

    trace('debug.breakpoint', {'label': label, 'payload': payload})
    breakpoint()
