import contextlib
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import chess_control_web as web

loader = importlib.machinery.SourceFileLoader("chessctl", str(web.ROOT / "chessctl"))
ctl = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
loader.exec_module(ctl)


class CommandTests(unittest.TestCase):
    def test_cli_dispatches_service_status_and_analysis_queue(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(ctl, "STATE", Path(folder)), \
                patch.object(sys, "argv", ["chessctl", "status"]), patch.object(ctl, "status") as service_status:
            ctl.main()
            service_status.assert_called_once_with()
        report = {"queue": {"state": "parked"}, "localOwner": "legacy"}
        with patch.object(sys, "argv", ["chessctl", "analysis", "queue"]), \
                patch.object(ctl.analysis_control, "status", return_value=report), \
                contextlib.redirect_stdout(io.StringIO()) as output:
            ctl.main()
        self.assertEqual(json.loads(output.getvalue()), {"version": 1, **report})

    def test_commands_forward_all_wrapper_options(self):
        for action in ("start", "stop", "restart", "update"):
            for service in (*ctl.SERVICES, "all"):
                self.assertEqual(web.command_for({"action": action, "service": service}), [action, service])
        self.assertEqual(web.command_for({"action": "preview", "seconds": 65}), ["preview", "--seconds", "65"])
        self.assertEqual(web.command_for({"action": "reload"}), ["reload"])
        quality = {"action": "quality", "fps": 60, "wide_kbps": 6200, "vertical_kbps": 5900, "cbr": True}
        argv = ["quality", "--fps", "60", "--wide-kbps", "6200", "--vertical-kbps", "5900"]
        self.assertEqual(web.command_for(quality), argv + ["--cbr"])
        self.assertEqual(web.command_for({**quality, "cbr": False}), argv)

    def test_rejects_invalid_fields_and_types(self):
        for body in (None, [], {}, {"action": "serve"}, {"action": "start", "service": "director"},
                     {"action": "stop", "service": "all", "args": []}, {"action": "reload", "service": "web"},
                     {"action": "preview", "seconds": True}, {"action": "preview", "seconds": 0},
                     {"action": "quality", "fps": 59, "wide_kbps": 500, "vertical_kbps": 500, "cbr": True}):
            with self.subTest(body=body), self.assertRaises(ValueError):
                web.command_for(body)

    def test_quality_command_through_real_wrapper(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict("os.environ", HOME=folder):
            settings = {"action": "quality", "fps": 30, "wide_kbps": 7500, "vertical_kbps": 7800, "cbr": False}
            with contextlib.redirect_stdout(io.StringIO()):
                web.run_chessctl(web.command_for(settings))
            with patch.object(ctl, "STATE", Path(folder) / "Library/Application Support/chess-stream"):
                self.assertEqual(ctl.quality_settings(), {k: v for k, v in settings.items() if k != "action"})

    def test_preview_reports_measurements_and_keeps_private_output_off_the_page(self):
        result = "chess-wide-20261207-210000-123456.mkv: 900 video frames, 30.0 fps (target 30), 6000 video kbps"
        with tempfile.TemporaryDirectory() as folder, patch.object(web, "ROOT", Path(folder)):
            wrapper = Path(folder) / "chessctl"
            wrapper.write_text(f"print('private provider detail')\nprint({result!r})\n")
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(web.run_chessctl(["preview", "--seconds", "30"]), result)
                wrapper.write_text("print('private provider detail')\nraise SystemExit(1)\n")
                with self.assertRaises(RuntimeError) as failure:
                    web.run_chessctl(["preview", "--seconds", "30"])
            self.assertNotIn("private provider detail", str(failure.exception))

    def test_independent_service_probes(self):
        with patch.object(ctl, "web_running", side_effect=OSError), patch.object(ctl, "web_ready", return_value=True), \
                patch.object(ctl, "find_worker", side_effect=[RuntimeError("Multiple streamer workers"), 123]):
            services = ctl.service_status()
        self.assertEqual(services["web"], {"state": "unknown", "detail": "Docker unavailable", "ready": True})
        self.assertEqual(services["streamer"]["state"], "unknown")
        self.assertEqual(services["metadata"], {"state": "running", "pid": 123})


class HttpTests(unittest.TestCase):
    def setUp(self):
        self.finish = threading.Event()
        self.started = threading.Event()
        self.commands = []

        def run(argv):
            self.commands.append(argv)
            self.started.set()
            self.finish.wait(3)
            if argv == ["reload"]:
                raise RuntimeError("Command failed.")
            return "Done."

        self.control = web.Control(lambda: {"services": {}, "quality": {}, "checkedAt": "sampled"}, run)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), web.ControlHandler)
        self.server.control = self.control
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": .02}, daemon=True).start()
        self.port = self.server.server_port
        self.origin = f"http://127.0.0.1:{self.port}"

    def tearDown(self):
        self.finish.set()
        self.control.closed.set()
        self.control.refresh.set()
        self.server.shutdown()
        self.server.server_close()

    def request(self, method, path, body=None, **headers):
        h = {"Origin": self.origin, "Content-Type": "application/json", **headers}
        with contextlib.closing(HTTPConnection("127.0.0.1", self.port, timeout=2)) as conn:
            conn.request(method, path, body=json.dumps(body) if body is not None else None, headers=h)
            response = conn.getresponse()
            return response.status, response.read()

    def status(self):
        code, raw = self.request("GET", "/api/status")
        self.assertEqual(code, 200)
        return json.loads(raw)

    def wait_for_state(self, expected):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            job = self.status()["job"]
            if job and job["state"] == expected:
                return job
            time.sleep(.01)
        self.fail(f"Command did not reach {expected}")

    def test_job_status_remains_available_and_rejects_duplicate(self):
        threading.Thread(target=self.control.poll, daemon=True).start()
        request = {"action": "restart", "service": "streamer"}
        status, body = self.request("POST", "/api/actions", request)
        self.assertEqual(status, 202)
        job = json.loads(body)["job"]
        self.assertTrue(self.started.wait(1))
        self.assertEqual(job["state"], "running")
        self.assertEqual(self.status()["job"]["id"], job["id"])
        self.assertEqual(self.request("POST", "/api/actions", request)[0], 409)
        self.assertEqual(self.status()["checkedAt"], "sampled")
        self.finish.set()
        self.assertEqual(self.wait_for_state("succeeded")["id"], job["id"])
        self.assertEqual(self.commands, [["restart", "streamer"]])
        self.assertEqual(self.request("POST", "/api/actions", {"action": "reload"})[0], 202)
        self.assertEqual(self.wait_for_state("failed")["message"], "Command failed.")

    def test_only_serves_static_assets_and_same_origin_commands(self):
        action = {"action": "stop", "service": "all"}
        for target in ("/", "/control.js", "/control.css"):
            self.assertEqual(self.request("GET", target)[0], 200)
        self.assertEqual(self.request("GET", "/chess-stream.json")[0], 404)
        self.assertEqual(self.request("GET", "/api/actions")[0], 404)
        self.assertEqual(self.request("GET", "/api/status", Host="other.example")[0], 403)
        self.assertEqual(self.request("POST", "/api/actions", action, Origin="http://other.example")[0], 403)
        self.assertEqual(self.request("POST", "/api/actions", action, **{"Content-Type": "text/plain"})[0], 415)
        self.assertEqual(self.request("POST", "/api/actions", {"action": "shell"})[0], 400)
        self.assertEqual(self.request("POST", "/api/actions", "x" * 2500)[0], 413)
        self.assertEqual(self.commands, [])

    def test_accepts_only_the_configured_https_proxy_origin(self):
        self.server.public_origin = "https://control.example.com"
        action = {"action": "reload"}
        self.assertEqual(self.request("GET", "/", Host="control.example.com")[0], 200)
        self.assertEqual(self.request("POST", "/api/actions", action,
                                      Host="control.example.com", Origin="http://control.example.com")[0], 403)
        self.assertEqual(self.request("POST", "/api/actions", action,
                                      Host="other.example.com", Origin=self.server.public_origin,
                                      **{"X-Forwarded-Host": "control.example.com"})[0], 403)
        self.assertEqual(self.request("POST", "/api/actions", action,
                                      Host="control.example.com", Origin=self.server.public_origin)[0], 202)


class DashboardLifecycleTests(unittest.TestCase):
    def test_serve_detaches_and_ctlweb_manages_one_listener(self):
        with tempfile.TemporaryDirectory() as folder, socket.socket() as busy:
            busy.bind(("127.0.0.1", 0))
            busy.listen()
            env = {**os.environ, "HOME": folder}

            def run(*args, check=True):
                return subprocess.run([sys.executable, str(web.ROOT / "chessctl"), *args],
                                      env=env, capture_output=True, text=True, timeout=8, check=check)

            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
                port = probe.getsockname()[1]
            try:
                failed = run("ctlweb", "start", "--port", str(busy.getsockname()[1]), check=False)
                self.assertNotEqual(failed.returncode, 0)
                self.assertIn("failed to start", failed.stderr)
                self.assertIn("stopped", run("ctlweb", "status").stdout)
                self.assertIn("PID", run("serve", "--port", str(port), "--origin",
                                         "https://control.example.com").stdout)
                self.assertIn("already running", run("ctlweb", "start").stdout)
                self.assertIn(f":{port}/", run("ctlweb", "restart").stdout)
                with contextlib.closing(HTTPConnection("127.0.0.1", port, timeout=2)) as conn:
                    conn.request("GET", "/", headers={"Host": "control.example.com"})
                    self.assertEqual(conn.getresponse().status, 200)
            finally:
                run("ctlweb", "stop")
            self.assertIn("stopped", run("ctlweb", "status").stdout)


if __name__ == "__main__":
    unittest.main()
