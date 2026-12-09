import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest

import analysis_control as analysis
from chess_control_web import Control, command_for

REPORT = {"version": 1, "configured": True, "enabled": True, "publication": "shadow", "localExecutionOwner": "legacy",
          "deep": {"state": "recording", "path": 1, "cursor": "18", "engine": {"phase": "searching", "depth": 23}}}


class AnalysisTest(unittest.TestCase):
    def test_filter_unknown_fields_and_older_directors(self):
        self.assertEqual(analysis.status("", lambda *_: (404, {})), {"state": "unsupported"})
        self.assertEqual(analysis.status("", lambda *_: (200, {**REPORT, "version": 2})), {"state": "unsupported"})
        self.assertEqual(analysis.status("", lambda *_: (200, {**REPORT, "private": "secret"})),
                         {"state": "recording", "enabled": True, "publication": "shadow", "localOwner": "legacy",
                          "route": "alternate", "currentDepth": 23, "engine": "searching", "recordedThrough": "18"})

    def test_released_sample_is_optional_exact_and_distinct_from_search_depth(self):
        def report(score, **extra):
            sample = {"depth": 31, "score": score, "raw": "private", "search": "internal"}
            return analysis.status("", lambda *_: (200, {**REPORT, "releasedSample": sample, **extra}))
        for unit, value in [("cp", 0), ("mate", -3)]:
            score = {"unit": unit, "value": value, "bound": "exact"}
            current = report(score)
            self.assertEqual(current["currentDepth"], 23)
            self.assertEqual(current["releasedSample"], {"depth": 31, "unit": unit, "whiteValue": value})
            self.assertNotIn("releasedSample", report(score, enabled=False))
        for score in [{"unit": "cp", "value": True, "bound": "exact"},
                      {"unit": "cp", "value": 18, "bound": "upperbound"}]:
            self.assertNotIn("releasedSample", report(score))

    def test_doctor_only_probes_fixed_route_and_checks_both_boot_ids(self):
        calls = []
        routes = [{"path": 0, "state": "verified", "workerBootId": "one"},
                  {"path": 1, "state": "verified", "workerBootId": "one"}]

        def fetch(base, path, post=False):
            calls.append((path, post))
            return (200, {"version": 1, "runtime": "director", "routes": routes}) if post else (200, REPORT)

        self.assertTrue(analysis.doctor("", fetch)["verified"])
        self.assertEqual(calls, [("/api/operator/analysis", False), ("/api/operator/analysis/doctor", True)])
        routes[1]["workerBootId"] = "different"
        self.assertFalse(analysis.doctor("", fetch)["verified"])
        routes[1] = {"path": 1, "state": "identity-mismatch", "detail": "sensitive"}
        result = analysis.doctor("", fetch)
        self.assertFalse(result["verified"])
        self.assertNotIn("sensitive", str(result))

    def test_unreachable_or_old_director_does_not_run_a_probe(self):
        for response in [(404, {}), (200, {**REPORT, "configured": False})]:
            with self.subTest(response=response):
                def fetch(base, path, post=False):
                    self.assertFalse(post)
                    return response
                self.assertFalse(analysis.doctor("", fetch)["verified"])

    def test_probe_does_not_hold_control_lock_or_command_slot(self):
        entered, release, done = threading.Event(), threading.Event(), threading.Event()
        def slow():
            entered.set()
            release.wait(5)
            return {"state": "unavailable"}
        controller = Control(lambda: {}, lambda args: done.set())
        thread = threading.Thread(target=controller.poll_analysis, args=(slow,))
        thread.start()
        try:
            self.assertTrue(entered.wait(1))
            self.assertEqual(controller.status()["job"], None)
            self.assertIsNotNone(controller.submit({"action": "stop", "service": "streamer"}))
            self.assertTrue(done.wait(1))
            with self.assertRaises(ValueError):
                command_for({"action": "analysis", "host": "elsewhere"})
        finally:
            controller.closed.set()
            release.set()
            thread.join(1)
        self.assertFalse(thread.is_alive())

    def test_cli_read_creates_no_service_state_or_lock_and_rejects_mutation(self):
        script = str(Path(__file__).with_name("chessctl"))
        with tempfile.TemporaryDirectory() as home:
            env = {**os.environ, "HOME": home, "CHESS_DIRECTOR_BASE_URL": "http://127.0.0.1:1"}
            status = subprocess.run([sys.executable, script, "analysis", "status"], env=env, capture_output=True, check=True)
            self.assertEqual(json.loads(status.stdout), {"state": "unavailable"})
            self.assertEqual(subprocess.run([sys.executable, script, "analysis", "doctor"], env=env, capture_output=True).returncode, 1)
            self.assertEqual(subprocess.run([sys.executable, script, "analysis", "restart"], env=env, capture_output=True).returncode, 2)
            self.assertEqual(os.listdir(home), [])

    def test_transfer_uses_one_fixed_route_and_requires_matching_commit(self):
        calls = []
        def fetch(*args):
            calls.append(args)
            return 200, {"version": 1, "owner": "native", "target": None, "revision": 6, "private": "secret"}
        result = analysis.local_owner("configured", "native", 4, fetch)
        self.assertEqual(calls, [("configured", "/api/operator/analysis/local-owner", True,
                                  {"target": "native", "expectedRevision": 4})])
        self.assertEqual(result, {"state": "confirmed", "owner": "native", "target": None, "revision": 6})
        self.assertEqual(analysis.local_owner("", "legacy", 4, fetch)["state"], "unconfirmed")
        self.assertEqual(analysis.local_owner("", "native", 5, fetch)["state"], "unconfirmed")
        for revision in (True, -1, 2**53):
            with self.assertRaises(ValueError):
                analysis.local_owner("", "native", revision, fetch)
        self.assertEqual(analysis.status("", lambda *_: (200, {**REPORT, "localExecutionOwner": "none"}))["localOwner"], "none")

    def test_owner_reports_interrupted_intent_and_never_retries(self):
        data = {"version": 1, "owner": "none", "target": "legacy", "revision": 3, "rehearsalConfigured": True}
        self.assertEqual(analysis.local_owner("", fetch=lambda *_: (200, data))["target"], "legacy")
        self.assertEqual(analysis.local_owner("", fetch=lambda *_: (200, {**data, "owner": "native"}))["state"], "unconfirmed")
        calls = []
        def offline(*args):
            calls.append(args)
            raise TimeoutError()
        self.assertEqual(analysis.local_owner("", "legacy", 1, offline), {"state": "unconfirmed"})
        self.assertEqual(len(calls), 1)
