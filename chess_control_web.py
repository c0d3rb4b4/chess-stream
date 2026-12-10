"""Loopback control page for chessctl. Uses only the Python standard library."""
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import threading
import uuid
from analysis_maintenance import release_id
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/control.css": ("control.css", "text/css; charset=utf-8"),
    "/control.js": ("control.js", "text/javascript; charset=utf-8"),
}
MAX_BODY = 2048
POLL_SECONDS = 3


def control_origin(value):
    if not value:
        return value
    parsed = urlsplit(value)
    if (parsed.scheme != "https" or not re.fullmatch(r"[a-z0-9.-]+(?::[0-9]+)?", parsed.netloc)
            or not parsed.hostname or parsed.port == 443 or value != f"https://{parsed.netloc}"):
        raise ValueError("Use an HTTPS origin such as https://control.example.com, without a trailing slash")
    return value


def command_for(body):
    if not isinstance(body, dict) or not isinstance(body.get("action"), str):
        raise ValueError("Expected an action object")
    action = body["action"]
    if action == "analysis-maintenance":
        operation = body.get("operation")
        if operation in ("start", "pause", "resume", "stop", "restart", "reconcile", "rollback") and set(body) == {"action", "operation"}:
            return ["analysis", "maintenance", operation]
        if operation in ("stage", "apply") and set(body) == {"action", "operation", "release"}:
            return ["analysis", "maintenance", operation, release_id(body["release"])]
        raise ValueError("Unsupported analysis maintenance action")
    if action in ("start", "stop", "restart", "update"):
        if set(body) != {"action", "service"} or body["service"] not in ("web", "streamer", "metadata", "all"):
            raise ValueError("Choose a service or all services")
        return [action, body["service"]]
    if action == "reload" and set(body) == {"action"}:
        return [action]
    if action == "preview" and set(body) == {"action", "seconds"}:
        seconds = body["seconds"]
        if type(seconds) is not int or not 1 <= seconds <= 3600:
            raise ValueError("Preview duration must be 1 to 3600 seconds")
        return [action, "--seconds", str(seconds)]
    if action == "quality" and set(body) == {"action", "fps", "wide_kbps", "vertical_kbps", "cbr"}:
        if type(body["fps"]) is not int or body["fps"] not in (30, 60):
            raise ValueError("Choose 30 or 60 fps")
        if any(type(body[key]) is not int or not 500 <= body[key] <= 30000 for key in ("wide_kbps", "vertical_kbps")):
            raise ValueError("Each bitrate must be 500 to 30000 kbps")
        if type(body["cbr"]) is not bool:
            raise ValueError("CBR must be true or false")
        return [action, "--fps", str(body["fps"]), "--wide-kbps", str(body["wide_kbps"]),
                "--vertical-kbps", str(body["vertical_kbps"])] + (["--cbr"] if body["cbr"] else [])
    raise ValueError("Unsupported command or fields")


def run_chessctl(argv):
    # Keep ordinary CLI diagnostics on the Mac. Only known preview measurements
    # may appear in browser output (Git remotes and publish URLs can be private).
    if argv[:2] == ["analysis", "maintenance"]:
        result = subprocess.run([sys.executable, "-u", str(ROOT / "chessctl"), *argv], cwd=ROOT,
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, timeout=120)
        if result.returncode:
            print(result.stdout, end="", flush=True)
            raise RuntimeError("Analysis maintenance failed. Check the node-local service output.")
        return "Command completed."
    results = []
    preview_line = r"chess-(?:wide|vertical)-[0-9-]+\.mkv: [0-9]+ video frames, [0-9.]+ fps \(target (?:30|60)\), [0-9]+ video kbps"
    with subprocess.Popen([sys.executable, "-u", str(ROOT / "chessctl"), *argv], cwd=ROOT,
                          env={**os.environ, "GIT_TERMINAL_PROMPT": "0"}, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace") as proc:
        for line in proc.stdout:
            print(line, end="", flush=True)
            if argv[0] == "preview" and re.fullmatch(preview_line, line.strip()):
                results.append(line.strip())
        proc.stdout.close()
        if proc.wait():
            raise RuntimeError(f"chessctl exited with code {proc.returncode}. See the control service output on the Mac.")
    return "\n".join(results[-2:]) or "Command completed."


def now():
    return datetime.now(timezone.utc).isoformat()


class Control:
    def __init__(self, sample, run=run_chessctl):
        self.sample = sample
        self.run = run
        self.lock = threading.Lock()
        self.refresh = threading.Event()
        self.closed = threading.Event()
        self.job = None
        self.analysis = None
        self.analysis_job = None
        self.has_maintenance = False
        self.approved_releases = []
        self.snapshot = {"checkedAt": None, "quality": None, "services": {
            "web": {"state": "unknown", "ready": None},
            "streamer": {"state": "unknown", "pid": None},
            "metadata": {"state": "unknown", "pid": None},
        }}

    def poll(self):
        while not self.closed.is_set():
            self.refresh.clear()
            try:
                snapshot = self.sample()
                with self.lock:
                    self.snapshot = snapshot
            except Exception:
                logging.exception("Service status check failed")
            self.refresh.wait(POLL_SECONDS)

    def poll_analysis(self, sample):
        # No SSH, Docker, service lock or action job. A stalled probe cannot delay a stream command.
        while not self.closed.is_set():
            try:
                result = sample()
            except Exception:
                result = {"state": "unavailable"}
            with self.lock:
                self.analysis = result
            self.closed.wait(POLL_SECONDS)

    def releases(self, inventory):
        while not self.closed.is_set():
            try:
                releases = sorted(release_id(key) for key in inventory())
            except (ValueError, OSError):
                releases = []
            with self.lock:
                self.approved_releases = releases
            self.closed.wait(POLL_SECONDS)

    def status(self, maintenance=False):
        with self.lock:
            return {**self.snapshot, **({"analysis": self.analysis} if self.analysis else {}), "job": self.job,
                    **({"maintenance": {"approved": self.approved_releases, "job": self.analysis_job}} if maintenance else {})}

    def submit(self, body):
        argv = command_for(body)
        analysis = argv[:2] == ["analysis", "maintenance"]
        slot = "analysis_job" if analysis else "job"
        with self.lock:
            active = getattr(self, slot)
            if active and active["state"] == "running":
                return None
            job = {"id": uuid.uuid4().hex, "action": body["action"], "startedAt": now(), "finishedAt": None,
                   "state": "running", "message": "Command in progress."}
            if "service" in body:
                job["service"] = body["service"]
            if analysis:
                job["operation"] = body["operation"]
            setattr(self, slot, job)
            threading.Thread(target=self.execute, args=(argv, slot), daemon=False).start()
            return job

    def execute(self, argv, slot):
        try:
            message = self.run(argv)
            state = "succeeded"
        except RuntimeError as exc:
            state, message = "failed", str(exc)
        except Exception:
            logging.exception("Could not run chessctl")
            state, message = "failed", "Could not run chessctl. See the control service output on the Mac."
        with self.lock:
            setattr(self, slot, {**getattr(self, slot), "state": state, "message": message, "finishedAt": now()})
        self.refresh.set()


class ControlHandler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(5)

    def reply(self, status, data, content_type="application/json"):
        if content_type == "application/json":
            data = json.dumps(data, allow_nan=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(data)

    def allowed_origins(self):
        hosts = self.headers.get_all("Host", [])
        port = self.server.server_port
        local = {f"127.0.0.1:{port}", f"localhost:{port}"}
        if port == 80:
            local.update(("127.0.0.1", "localhost"))
        if len(hosts) == 1:
            public = getattr(self.server, "public_origin", "")
            host = hosts[0]
            if host in local:
                return {"http://" + host, public} - {""}
            if public and "https://" + host == public:
                return {public}
        self.reply(403, {"error": "Use the configured address of this control service"})
        return set()

    def local_maintenance(self):
        port = self.server.server_port
        return (self.server.control.has_maintenance and
                self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}"))

    def do_GET(self):
        if not self.allowed_origins():
            return
        if self.path == "/api/status":
            return self.reply(200, self.server.control.status(self.local_maintenance()))
        if self.path in ASSETS:
            name, mime = ASSETS[self.path]
            try:
                asset = (ROOT / "dashboard" / name).read_bytes()
            except OSError:
                return self.reply(500, {"error": "Control page asset unavailable"})
            return self.reply(200, asset, mime)
        self.reply(404, {"error": "Unknown route"})

    def do_POST(self):
        origins = self.allowed_origins()
        if not origins:
            return
        if self.path != "/api/actions":
            return self.reply(404, {"error": "Unknown route"})
        supplied = self.headers.get_all("Origin", [])
        if len(supplied) != 1 or supplied[0] not in origins:
            return self.reply(403, {"error": "Open the control page to submit a command"})
        if self.headers.get_content_type() != "application/json":
            return self.reply(415, {"error": "Expected application/json"})
        lengths = self.headers.get_all("Content-Length", [])
        if self.headers.get("Transfer-Encoding") or len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,5}", lengths[0]):
            return self.reply(400, {"error": "Invalid request length"})
        length = int(lengths[0])
        if length > MAX_BODY:
            return self.reply(413, {"error": "Command is too large"})
        try:
            body = json.loads(self.rfile.read(length))
            if isinstance(body, dict) and body.get("action") == "analysis-maintenance":
                if not self.local_maintenance() or supplied[0] != "http://" + self.headers["Host"]:
                    return self.reply(403, {"error": "Analysis maintenance requires explicit loopback access"})
                if "release" in body and body["release"] not in self.server.control.status(True)["maintenance"]["approved"]:
                    return self.reply(400, {"error": "Select an approved analysis release"})
            job = self.server.control.submit(body)
        except (ValueError, UnicodeError, RecursionError) as exc:
            error = str(exc) if type(exc) is ValueError else "Invalid command JSON"
            return self.reply(400, {"error": error})
        if job is None:
            return self.reply(409, {"error": "Another command is in progress"})
        self.reply(202, {"job": job})

    def log_request(self, code="-", size="-"):
        if getattr(self, "path", None) != "/api/status" or code != 200:
            super().log_request(code, size)


def serve(port, sample, origin="", ready=lambda: None, analysis_sample=None, local_maintenance=False, release_inventory=None):
    control = Control(sample)
    control.has_maintenance = local_maintenance
    if local_maintenance and release_inventory:
        threading.Thread(target=control.releases, args=(release_inventory,), name="analysis-inventory", daemon=True).start()
    with ThreadingHTTPServer(("127.0.0.1", port), ControlHandler) as server:
        server.control = control
        server.public_origin = control_origin(origin)
        poller = threading.Thread(target=control.poll, name="service-status", daemon=True)
        poller.start()
        if analysis_sample:
            threading.Thread(target=control.poll_analysis, args=(analysis_sample,), name="analysis-status", daemon=True).start()
        print(f"Broadcast control at http://127.0.0.1:{server.server_port}/", flush=True)
        def stop(signum, frame):
            raise KeyboardInterrupt

        signal.signal(signal.SIGTERM, stop)
        try:
            ready()
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            control.closed.set()
            control.refresh.set()
