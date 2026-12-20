#!/usr/bin/env python3
"""Read local CodexBar quota snapshots or explicitly query its HTTP server."""

import argparse
import http.client
import json
import math
import re
import signal
from datetime import datetime, timedelta, timezone
from pathlib import Path


TIMEOUT_SECONDS = 15
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_AGE = timedelta(minutes=15)
MAX_SNAPSHOT_BYTES = 65536
SNAPSHOT_SCHEMA_VERSION = 1
WINDOW_NAMES = {
    "codex": {"primary": "fiveHour", "secondary": "weekly"},
    "cursor": {"primary": "total", "secondary": "cursor", "tertiary": "thirdParty"},
    "warp": {"primary": "monthlyCredits", "secondary": "additionalCredits"},
}


def timestamp(value):
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if parsed.tzinfo is not None:
                return parsed.astimezone(timezone.utc)
        except (ValueError, OverflowError):
            pass
    return None


def is_nonnegative(value):
    return type(value) is int and value >= 0 or (
        type(value) is float and math.isfinite(value) and value >= 0
    )


def freshness(updated_at, now, refresh_error):
    if updated_at is not None and now - updated_at > MAX_AGE:
        return "stale"
    if updated_at is None or updated_at > now or refresh_error:
        return "unverified"
    return "fresh"


def normalize_window(raw, now, quality):
    if raw is None:
        return {"status": "missing"}
    if not isinstance(raw, dict):
        return {"status": "unavailable"}

    result = {}
    resets_at = timestamp(raw.get("resetsAt"))
    if resets_at is not None:
        result["resetsAt"] = resets_at.isoformat()
    minutes = raw.get("windowMinutes")
    if is_nonnegative(minutes) and minutes > 0:
        result["windowMinutes"] = minutes

    used = raw.get("usedPercent")
    if not is_nonnegative(used):
        result["status"] = "unavailable"
    elif quality == "stale" or (resets_at is not None and resets_at <= now):
        result.update(status="stale", usedPercent=used)
    elif quality == "unverified":
        result.update(status="unverified", usedPercent=used)
    else:
        status = "exhausted" if used >= 100 else "available"
        result.update(status=status, usedPercent=used, remainingPercent=max(0, 100 - used))
    return result


def grok_bot_window(extra_windows):
    if isinstance(extra_windows, list):
        for item in extra_windows:
            if not isinstance(item, dict):
                continue
            labels = (item.get(key) for key in ("title", "name", "id"))
            if any(
                isinstance(label, str) and re.sub(r"[^a-z0-9]", "", label.casefold()) == "grokbot"
                for label in labels
            ):
                return item.get("window", item)
    return None


def normalize_codex_credits(raw, now, refresh_error):
    if raw is None:
        return {"status": "missing"}
    if not isinstance(raw, dict) or raw.get("balanceReadSucceeded") is False:
        return {"status": "unavailable"}

    remaining = raw.get("remaining")
    if not is_nonnegative(remaining):
        return {"status": "unavailable"}
    updated_at = timestamp(raw.get("updatedAt"))
    quality = freshness(updated_at, now, refresh_error)
    result = {"status": quality}
    if updated_at is not None:
        result["updatedAt"] = updated_at.isoformat()
    if quality == "fresh":
        result.update(status="available" if remaining > 0 else "exhausted", remaining=remaining)
    if type(raw.get("balanceIsWorkspace")) is bool:
        result["scope"] = "workspace" if raw["balanceIsWorkspace"] else "personal"
    return result


def normalize_provider(record, names, now):
    if record is None:
        return {"status": "missing"}
    refresh_error = bool(record.get("error"))
    raw_usage = record.get("usage")
    usage = raw_usage if isinstance(raw_usage, dict) else {}
    updated_at = timestamp(usage.get("updatedAt"))
    quality = freshness(updated_at, now, refresh_error)

    raw_windows = {name: usage.get(key) for key, name in names.items()}
    if record["provider"] == "cursor":
        raw_windows["grokBot"] = grok_bot_window(usage.get("extraRateWindows"))
    windows = {name: normalize_window(raw, now, quality) for name, raw in raw_windows.items()}

    result = {"windows": windows}
    if updated_at is not None:
        result["updatedAt"] = updated_at.isoformat()
    if refresh_error:
        result["refreshError"] = True
    if record["provider"] == "codex":
        result["extraCredits"] = normalize_codex_credits(record.get("credits"), now, refresh_error)
    return result


def normalize(payload, now, source="http"):
    records = {
        row["provider"]: row
        for row in payload
        if isinstance(row, dict)
        and isinstance(row.get("provider"), str)
        and row["provider"] in WINDOW_NAMES
    }
    return {
        "status": "ok",
        "observedAt": now.isoformat(),
        "source": source,
        "providers": {
            provider: normalize_provider(records.get(provider), names, now)
            for provider, names in WINDOW_NAMES.items()
        },
    }


def fetch(port=8080):
    # A direct connection avoids proxy settings and never follows redirects.
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=TIMEOUT_SECONDS)
    try:
        connection.request("GET", "/usage?refresh=1", headers={"Accept": "application/json"})
        with connection.getresponse() as response:
            if response.status != 200:
                return None, "http_error"
            body = response.read(MAX_RESPONSE_BYTES + 1)
        if len(body) > MAX_RESPONSE_BYTES:
            return None, "invalid_response"
        payload = json.loads(body)
        if not isinstance(payload, list):
            return None, "invalid_response"
        return payload, None
    except TimeoutError:
        return None, "timeout"
    except (OSError, http.client.HTTPException):
        return None, "unreachable"
    except (ValueError, RecursionError):
        return None, "invalid_response"
    finally:
        connection.close()


def on_timeout(_signum, _frame):
    raise TimeoutError


def snapshot_directory():
    return Path.home() / ".local" / "share" / "ai-resource-advisor" / "snapshots"


def hook_window(event, prefix):
    keys = ("usagePercent", "windowMinutes", "resetAt") if not prefix else (
        "secondaryUsagePercent", "secondaryWindowMinutes", "secondaryResetAt"
    )
    if not any(key in event for key in keys):
        return None
    fraction = event.get(keys[0])
    return {
        "usedPercent": (fraction * 100 if is_nonnegative(fraction) and fraction <= 1 else None),
        "windowMinutes": event.get(keys[1]),
        "resetsAt": event.get(keys[2]),
    }


def hook_record(event, provider):
    if not isinstance(event, dict) or type(event.get("schemaVersion")) is not int or (
        event["schemaVersion"] != SNAPSHOT_SCHEMA_VERSION
        or event.get("provider") != provider
        or event.get("event") != "usage_updated"
    ):
        raise ValueError("Invalid snapshot envelope")
    return {
        "provider": provider,
        "usage": {
            "updatedAt": event.get("timestamp"),
            "primary": hook_window(event, ""),
            "secondary": hook_window(event, "secondary"),
        },
    }


def read_snapshots(directory, now):
    records, unreadable = [], []
    for provider in WINDOW_NAMES:
        try:
            with (directory / (provider + ".json")).open("rb") as handle:
                raw = handle.read(MAX_SNAPSHOT_BYTES + 1)
            if len(raw) > MAX_SNAPSHOT_BYTES:
                raise ValueError("Oversized snapshot")
            records.append(hook_record(json.loads(raw), provider))
        except FileNotFoundError:
            continue
        except (OSError, ValueError, RecursionError):
            unreadable.append(provider)
    result = normalize(records, now, source="hook")
    for provider in unreadable:
        result["providers"][provider] = {"status": "unavailable"}
    if not records:
        result.update(status="unavailable", reason="no_readable_snapshots")
    return result


def read_http(port):
    # Bound total acquisition time in addition to the socket's per-operation timeout.
    signal.signal(signal.SIGALRM, on_timeout)
    try:
        signal.alarm(TIMEOUT_SECONDS)
        payload, error = fetch(port)
    except TimeoutError:
        payload, error = None, "timeout"
    finally:
        signal.alarm(0)
    if error is not None:
        return {"status": "unavailable", "source": "http", "reason": error}
    return normalize(payload, datetime.now(timezone.utc), source="http")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", choices=("hook", "http"), default="hook")
    parser.add_argument("--snapshot-dir", type=Path, default=snapshot_directory())
    parser.add_argument("--port", type=int, default=8080, help="HTTP loopback port")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    result = (read_snapshots(args.snapshot_dir, datetime.now(timezone.utc))
              if args.source == "hook" else read_http(args.port))
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0 if result["status"] == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
