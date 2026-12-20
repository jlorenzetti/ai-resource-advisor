import json
import stat
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "ai-resource-advisor" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import capture_usage
import get_usage

NOW = datetime(2026, 12, 20, 17, 0, tzinfo=timezone.utc)


def event(provider="codex", **kwargs):
    return {
        "event": "usage_updated", "provider": provider,
        "timestamp": NOW.isoformat(), "usagePercent": 0.37,
        "secondaryUsagePercent": 0.07, "windowMinutes": 300,
        "secondaryWindowMinutes": 10080, "account": "fake@example.invalid",
        "cookie": "fake-cookie", **kwargs,
    }


class QuotaTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name) / "snapshots"

    def publish(self, provider="codex", **kwargs):
        snapshot = capture_usage.sanitized_event(event(provider, **kwargs))
        capture_usage.publish(snapshot, self.directory)
        return self.directory / (provider + ".json")

    def read(self, now=NOW):
        return get_usage.read_snapshots(self.directory, now)

    def test_sanitized_private_atomic_replacement(self):
        path = self.publish()
        initial = json.loads(path.read_text())
        self.assertNotIn("cookie", initial)
        self.assertNotIn("account", initial)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.publish(usagePercent=0.1)
        self.assertEqual(json.loads(path.read_text())["usagePercent"], 0.1)
        self.assertEqual(list(self.directory.iterdir()), [path])

    def test_hook_window_and_missing_extra_credits(self):
        self.publish()
        result = self.read()
        codex = result["providers"]["codex"]
        self.assertEqual(result["source"], "hook")
        self.assertEqual(codex["windows"]["fiveHour"]["remainingPercent"], 63)
        self.assertEqual(codex["windows"]["weekly"]["remainingPercent"], 93)
        self.assertEqual(codex["extraCredits"]["status"], "missing")

    def test_cursor_missing_extra_windows_and_warp(self):
        self.publish("cursor")
        self.publish("warp", secondaryUsagePercent=0.9)
        providers = self.read()["providers"]
        self.assertEqual(providers["cursor"]["windows"]["thirdParty"]["status"], "missing")
        self.assertEqual(providers["cursor"]["windows"]["grokBot"]["status"], "missing")
        self.assertEqual(providers["warp"]["windows"]["additionalCredits"]["remainingPercent"], 10)
        self.assertEqual(providers["codex"]["status"], "missing")

    def test_stale_observation_not_current(self):
        self.publish(timestamp=(NOW-timedelta(minutes=16)).isoformat())
        window = self.read()["providers"]["codex"]["windows"]["fiveHour"]
        self.assertEqual(window["status"], "stale")
        self.assertNotIn("remainingPercent", window)

    def test_passed_reset_stale_even_when_recent(self):
        self.publish(resetAt=(NOW-timedelta(seconds=1)).isoformat())
        self.assertEqual(self.read()["providers"]["codex"]["windows"]["fiveHour"]["status"], "stale")

    def test_future_timestamp_unverified(self):
        self.publish(timestamp=(NOW+timedelta(seconds=30)).isoformat())
        self.assertEqual(self.read()["providers"]["codex"]["windows"]["fiveHour"]["status"], "unverified")

    def test_zero_and_exhaustion_distinguished(self):
        self.publish(usagePercent=0, secondaryUsagePercent=1)
        windows = self.read()["providers"]["codex"]["windows"]
        self.assertEqual(windows["fiveHour"]["remainingPercent"], 100)
        self.assertEqual(windows["weekly"]["status"], "exhausted")
        self.assertEqual(windows["weekly"]["remainingPercent"], 0)

    def test_corrupted_file_does_not_hide_other_providers(self):
        self.publish("codex").write_text("not json")
        self.publish("warp")
        result = self.read()
        self.assertEqual(result["providers"]["codex"]["status"], "unavailable")
        self.assertEqual(result["providers"]["warp"]["windows"]["monthlyCredits"]["status"], "available")

    def test_missing_files_do_not_trigger_network(self):
        with patch.object(get_usage, "fetch", side_effect=AssertionError("no network")):
            self.assertEqual(self.read()["status"], "unavailable")
        result = subprocess.run([sys.executable, str(SCRIPTS / "get_usage.py"), "--snapshot-dir", str(self.directory)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads(result.stdout)["source"], "hook")

    def test_invalid_event_rejected_without_overwrite(self):
        path = self.publish()
        before = path.read_bytes()
        result = subprocess.run([sys.executable, str(SCRIPTS / "capture_usage.py"), "--snapshot-dir", str(self.directory)], input=json.dumps(event(usagePercent="wrong")), text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(path.read_bytes(), before)

    def test_unknown_provider_ignored(self):
        self.assertIsNone(capture_usage.sanitized_event(event("other")))

    def test_http_extra_windows_and_credits(self):
        payload = [
            {"provider": "cursor", "usage": {"updatedAt": NOW.isoformat(), "primary": {"usedPercent": 12}, "tertiary": {"usedPercent": 5}, "extraRateWindows": [{"title": "Grok Bot", "window": {"usedPercent": 10}}]}},
            {"provider": "codex", "usage": {"updatedAt": NOW.isoformat(), "primary": {"usedPercent": 100}}, "credits": {"updatedAt": NOW.isoformat(), "remaining": 0}},
        ]
        providers = get_usage.normalize(payload, NOW)["providers"]
        self.assertEqual(providers["cursor"]["windows"]["grokBot"]["remainingPercent"], 90)
        self.assertEqual(providers["cursor"]["windows"]["thirdParty"]["remainingPercent"], 95)
        self.assertEqual(providers["codex"]["extraCredits"]["status"], "exhausted")

    def test_http_refresh_error_unverified(self):
        payload = [{"provider": "codex", "error": {"message": "fake error"}, "usage": {"updatedAt": NOW.isoformat(), "primary": {"usedPercent": 8}}}]
        codex = get_usage.normalize(payload, NOW)["providers"]["codex"]
        self.assertEqual(codex["windows"]["fiveHour"]["status"], "unverified")
        self.assertNotIn("remainingPercent", codex["windows"]["fiveHour"])


if __name__ == "__main__":
    unittest.main()
