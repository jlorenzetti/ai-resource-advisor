#!/usr/bin/env python3
"""Capture CodexBar usage_updated events without credentials or network calls."""

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
from get_usage import (  # noqa: E402
    MAX_SNAPSHOT_BYTES, SNAPSHOT_SCHEMA_VERSION, WINDOW_NAMES,
    is_nonnegative, snapshot_directory, timestamp,
)


FIELDS = {
    "usagePercent": "fraction",
    "secondaryUsagePercent": "fraction",
    "windowMinutes": "minutes",
    "secondaryWindowMinutes": "minutes",
    "resetAt": "date",
    "secondaryResetAt": "date",
}


def sanitized_event(event):
    if not isinstance(event, dict) or event.get("event") != "usage_updated":
        raise ValueError("Unexpected event")
    provider = event.get("provider")
    if not isinstance(provider, str):
        raise ValueError("Invalid provider")
    if provider not in WINDOW_NAMES:
        return None
    published = timestamp(event.get("timestamp"))
    if published is None:
        raise ValueError("Invalid timestamp")
    snapshot = {
        "schemaVersion": SNAPSHOT_SCHEMA_VERSION,
        "provider": provider,
        "event": "usage_updated",
        "timestamp": published.isoformat(),
    }
    for key, kind in FIELDS.items():
        value = event.get(key)
        if value is None:
            continue
        if kind == "fraction" and is_nonnegative(value) and value <= 1:
            snapshot[key] = value
        elif kind == "minutes" and type(value) is int and value > 0:
            snapshot[key] = value
        elif kind == "date" and timestamp(value) is not None:
            snapshot[key] = timestamp(value).isoformat()
        else:
            raise ValueError("Invalid quota field")
    return snapshot


def publish(snapshot, directory):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=".snapshot-", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(snapshot, handle, indent=2, allow_nan=False)
            handle.write("\n")
        os.replace(temp, directory / (snapshot["provider"] + ".json"))
    finally:
        if os.path.exists(temp):
            os.unlink(temp)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot-dir", type=Path, default=snapshot_directory())
    args = parser.parse_args()
    try:
        raw = sys.stdin.buffer.read(MAX_SNAPSHOT_BYTES + 1)
        if len(raw) > MAX_SNAPSHOT_BYTES:
            raise ValueError("Oversized event")
        snapshot = sanitized_event(json.loads(raw))
        if snapshot is not None:
            publish(snapshot, args.snapshot_dir)
    except (ValueError, TypeError, OSError, RecursionError):
        sys.exit("AI Resource Advisor: invalid event or write failure")


if __name__ == "__main__":
    main()
