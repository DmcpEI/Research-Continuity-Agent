"""What the machine was doing during an eval run (step 38): memory, swap, models loaded.

Read with macOS tools (sysctl, memory_pressure, ps) and Ollama's /api/ps; a reading that cannot be
taken is None, so a run never fails for it. Taken at the start and end of each run (provenance).
"""

from __future__ import annotations

import json
import os
import re
import resource
import subprocess
import sys
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from typing import Any

PRESSURE_LEVELS = {"1": "normal", "2": "warn", "4": "critical"}
_UNITS = {"K": 1 / 1024, "M": 1.0, "G": 1024.0}


def _run(*args: str) -> str | None:
    try:
        done = subprocess.run(args, capture_output=True, text=True, timeout=3, check=True)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip()


def parse_swap_used_mb(text: str | None) -> float | None:
    match = re.search(r"used = ([\d.]+)([KMG])", text or "")
    return round(float(match.group(1)) * _UNITS[match.group(2)], 2) if match else None


def parse_free_percent(text: str | None) -> int | None:
    match = re.search(r"free percentage: (\d+)%", text or "")
    return int(match.group(1)) if match else None


def _number(text: str | None) -> float | None:
    try:
        return float(text) if text else None
    except ValueError:
        return None


def _ollama_root(url: str) -> str:
    """The server address without a user and password (a URL can carry them)."""
    parts = urllib.parse.urlsplit(url if "://" in url else f"http://{url}")
    return f"{parts.scheme}://{parts.netloc.rpartition('@')[2]}{parts.path.rstrip('/')}"


def _mb(value: Any) -> float | None:
    return round(value / 2**20, 1) if isinstance(value, int | float) else None


def _ollama_loaded(url: str) -> dict[str, Any]:
    root = _ollama_root(url)
    try:
        with urllib.request.urlopen(f"{root}/api/ps", timeout=3) as response:
            models = json.loads(response.read()).get("models", [])
        loaded = [
            {
                "name": model["name"],
                "size_mb": _mb(model.get("size")),
                "vram_mb": _mb(model.get("size_vram")),
            }
            for model in (models if isinstance(models, list) else [])
            if isinstance(model, dict) and isinstance(model.get("name"), str)
        ]
    except Exception as exc:  # a reading never fails a run
        return {"url": root, "error": f"{type(exc).__name__}: {exc}"}
    return {"url": root, "loaded": loaded}


def system_snapshot(ollama_url: str | None) -> dict[str, Any]:
    memsize = _number(_run("sysctl", "-n", "hw.memsize"))
    rss_kb = _number(_run("ps", "-o", "rss=", "-p", str(os.getpid())))
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss  # bytes on macOS, KiB on Linux
    return {
        "taken_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "machine": {
            "model": _run("sysctl", "-n", "hw.model"),
            "cpu": _run("sysctl", "-n", "machdep.cpu.brand_string"),
            "ram_gb": round(memsize / 2**30, 1) if memsize else None,
        },
        "swap_used_mb": parse_swap_used_mb(_run("sysctl", "-n", "vm.swapusage")),
        "memory_pressure": PRESSURE_LEVELS.get(
            _run("sysctl", "-n", "kern.memorystatus_vm_pressure_level") or ""
        ),
        "memory_free_percent": parse_free_percent(_run("memory_pressure", "-Q")),
        "process_rss_mb": round(rss_kb / 1024, 1) if rss_kb else None,
        "process_peak_rss_mb": round(peak / (2**20 if sys.platform == "darwin" else 1024), 1),
        "ollama": _ollama_loaded(ollama_url) if ollama_url else None,
    }
