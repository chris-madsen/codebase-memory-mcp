#!/usr/bin/env python3
"""Compute an explicit experiment budget without disabling upstream guards."""
from pathlib import Path
import sys

info = {line.split(":")[0]: int(line.split()[1]) // 1024
        for line in Path("/proc/meminfo").read_text().splitlines()
        if line.startswith(("MemTotal:", "MemAvailable:"))}
total = info["MemTotal"]
available = info["MemAvailable"]
# GitHub runners normally run directly on a VM; also respect the effective
# cgroup v2 memory limits if the job is constrained.
group = next((line.split(":", 2)[2] for line in
              Path("/proc/self/cgroup").read_text().splitlines()
              if line.startswith("0::")), None)
if group is not None:
    root = Path("/sys/fs/cgroup")
    current = root / group.lstrip("/")
    if not current.is_dir():
        raise SystemExit("Cannot locate current cgroup v2 memory controls")
    for directory in (current, *current.parents):
        if directory != root and root not in directory.parents:
            break
        limit = directory / "memory.max"
        used = directory / "memory.current"
        if limit.is_file() and used.is_file():
            raw = limit.read_text().strip()
            if raw != "max":
                cap = int(raw) // (1024 * 1024)
                total = min(total, cap)
                available = min(available, max(0, cap - int(used.read_text()) // (1024 * 1024)))
# Keep the hard cap at or below 75% of detected RAM, plus 3 GiB headroom.
budget = min(total * 3 // 4, available - 3072)
print(f"memory profile: total={total} MiB available={available} MiB budget={budget} MiB", file=sys.stderr)
if budget < 8192:
    raise SystemExit("Insufficient memory for the full, unchanged CBM corpus")
print(budget)
