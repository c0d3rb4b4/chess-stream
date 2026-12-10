import json
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

import analysis_maintenance as maintenance
import capture_telemetry
from chess_control_web import Control, command_for


class ReleaseFixture(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.manager = maintenance.Manager(self.root, self.run_command, self.root / "agents", self.verify)
        self.running = False
        self.orphan = False
        self.fail_verification = None
        self.commands = []
        runtime = self.root / "node"
        arm64 = bytes.fromhex("cffaedfe0c000001")
        runtime.write_bytes(arm64)
        approved = {}
        for release in ("first", "next"):
            assets = self.root / "artifacts" / release
            assets.mkdir(parents=True)
            for name in maintenance.ASSETS:
                (assets / name).write_bytes(arm64 if name == "stockfish" else release.encode())
            approved[release] = {"protocol": 1, "maintenance": 1, "architecture": "arm64", "journalSchema": 4,
                                 "minimumNode": "22.13.0", "sha256": {name: maintenance.sha256(assets / name) for name in maintenance.ASSETS}}
        maintenance.save(self.manager.approvals, {"releases": approved})
        maintenance.save(self.manager.template, {"workerId": "worker", "nodeRuntime": str(runtime),
            "journal": str(self.root / "worker.sqlite"), "cert": "/cert", "key": "/key", "ca": "/ca",
            "node": {"architecture": "arm64", "binarySha256": approved["first"]["sha256"]["stockfish"]}})
        for func, value in (("system", "Darwin"), ("machine", "arm64")):
            override = patch.object(maintenance.platform, func, return_value=value)
            override.start()
            self.addCleanup(override.stop)

    def run_command(self, argv):
        self.commands.append(argv)
        code = 0
        out = ""
        if argv[0].endswith("/node"):
            out = "v24.22.3"
        elif argv[0].endswith("/lsof"):
            code = 0 if self.orphan else 1
        elif argv[1] == "print":
            code = 0 if self.running else 113
        elif argv[1] == "bootout":
            self.running = False
        elif argv[1] == "bootstrap":
            self.running = True
            marker = maintenance.document(self.manager.flag)
            launch = maintenance.document(self.root / "launch.json")
            maintenance.save(self.manager.ready, {**marker, **launch, "protocol": 1,
                "journalId": "journal", "workerBootId": "boot"})
        return subprocess.CompletedProcess(argv, code, out, "")

    def verify(self, template, receipt):
        if self.fail_verification == receipt["release"]:
            raise RuntimeError("TLS fixture rejected staged release")

    def test_immutable_staging_and_failed_activation_restores_previous(self):
        manage = self.manager.dispatch
        manage("stage", "first")
        manage("stage", "first")
        manage("stage", "next")
        manage("apply", "first")
        self.assertTrue(self.running)
        self.fail_verification = "next"
        with self.assertRaisesRegex(RuntimeError, "TLS fixture"):
            manage("apply", "next")
        self.assertTrue(self.running)
        self.assertEqual(manage("inventory")["active"], "first")
        self.assertIsNone(manage("inventory")["pending"])
        self.fail_verification = None
        manage("apply", "next")
        manage("rollback")
        self.assertEqual(manage("inventory")["active"], "first")
        self.assertTrue(all("chess-stream" not in cmd or maintenance.LABEL in " ".join(cmd) for cmd in self.commands))

    def test_interrupted_apply_resume_and_stop_survives_orphan(self):
        manage = self.manager.dispatch
        for release in ("first", "next"):
            manage("stage", release)
        manage("apply", "first")
        maintenance.save(self.manager.current, {"active": "first", "pending": "next", "restartPrevious": True})
        manage("stop")
        self.orphan = True
        with self.assertRaisesRegex(RuntimeError, "still in use"):
            manage("apply", "next")
        self.assertFalse(maintenance.document(self.manager.flag)["enabled"])
        self.assertEqual(manage("inventory")["pending"], "next")
        self.orphan = False
        manage("apply", "next")
        self.assertEqual(manage("inventory")["active"], "next")

    def test_pause_and_resume_are_durable_and_independent_of_launchd(self):
        manage = self.manager.dispatch
        manage("stage", "first")
        manage("apply", "first")
        before = list(self.commands)
        manage("pause")
        self.assertEqual(self.commands, before)
        self.assertTrue(maintenance.document(self.manager.flag)["paused"])
        manage("restart")
        self.assertTrue(maintenance.document(self.manager.flag)["paused"])
        manage("resume")
        self.assertFalse(maintenance.document(self.manager.flag)["paused"])

    def test_changed_artifact_and_offline_ssh_fail_closed(self):
        file = self.root / "artifacts/next/analysis-worker.mjs"
        file.write_text("tampered")
        with self.assertRaisesRegex(ValueError, "digest mismatch"):
            self.manager.dispatch("stage", "next")
        maintenance.save(self.root / "remote.json", {"routes": {"bridge": "chess@192.0.2.1"},
            "hostKeyAlias": "compute", "chessctl": "/opt/Chess Control/chessctl"})
        calls = []
        def offline(args):
            calls.append(args)
            return subprocess.CompletedProcess(args, 255, "", "private detail")
        with self.assertRaisesRegex(RuntimeError, "host is offline"):
            maintenance.remote(self.root, "bridge", "apply", "next", execute=offline)
        self.assertEqual(len(calls), 1)
        self.assertIn("StrictHostKeyChecking=yes", calls[0])
        self.assertIn("HostKeyAlias=compute", calls[0])
        self.assertEqual(calls[0][-1], "'/opt/Chess Control/chessctl' analysis maintenance apply next")


class DashboardFixture(unittest.TestCase):
    def test_stalled_analysis_maintenance_does_not_own_stream_controls(self):
        started, stop, finished = threading.Event(), threading.Event(), threading.Event()
        def run(argv):
            if argv[:2] == ["analysis", "maintenance"]:
                started.set()
                stop.wait(3)
                finished.set()
            return "Command completed."
        control = Control(lambda: {}, run)
        try:
            self.assertIsNotNone(control.submit({"action": "analysis-maintenance", "operation": "apply", "release": "next"}))
            self.assertTrue(started.wait(1))
            self.assertIsNone(control.submit({"action": "analysis-maintenance", "operation": "stop"}))
            self.assertIsNotNone(control.submit({"action": "stop", "service": "streamer"}))
            self.assertTrue(control.refresh.wait(1))
            self.assertEqual(control.status(True)["job"]["state"], "succeeded")
            self.assertEqual(control.status(True)["maintenance"]["job"]["state"], "running")
            with self.assertRaises(ValueError):
                command_for({"action": "analysis-maintenance", "operation": "apply", "release": "../next"})
        finally:
            stop.set()
            finished.wait(1)

    def test_telemetry_validates_time_identity_and_supported_fields(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            value = {"version": 1, "layout": "wide", "parentPid": 31, "capturePid": 32, "sampledAtMs": 9980,
                     "counts": {"audioBlocks": 250, "videoFrames": 1, "secret": "rtmp://private"}, "pipeWritingMs": 24}
            (directory / "wide.json").write_text(json.dumps(value))
            sample = capture_telemetry.sample(directory, 31, 10000)["layouts"]["wide"]
            self.assertEqual(sample["counts"]["audioBlocks"], 250)
            self.assertEqual(sample["counts"]["videoFrames"], 1)
            self.assertEqual(sample["counts"]["videoEncodeFailures"], 0)
            self.assertNotIn("secret", sample["counts"])
            self.assertNotIn("outputClockLagMs", sample)
            self.assertFalse(capture_telemetry.sample(directory, 33, 10000)["layouts"])
            self.assertFalse(capture_telemetry.sample(directory, 31, 20000)["layouts"])
