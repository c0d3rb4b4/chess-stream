"""Version-one, node-local maintenance for the native analysis service."""
from contextlib import closing
import fcntl
import hashlib
import http.client
import json
import os
from pathlib import Path
import platform
import plistlib
import re
import shlex
import shutil
import sqlite3
import stat
import ssl
import subprocess
import sys
import tempfile
import time
import uuid
from urllib.parse import urlsplit

LABEL = "app.chess-stream.analysis-worker"
ASSETS = ("analysis-worker.mjs", "journal-writer.mjs", "stockfish")
OPERATIONS = ("inventory", "stage", "apply", "rollback", "start", "pause", "resume", "stop", "restart", "reconcile")
VERSION = 1


def release_id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}", value):
        raise ValueError("Use a registered release ID")
    return value


def document(path, maximum=65536):
    with path.open("rb") as source:
        raw = source.read(maximum + 1)
    if len(raw) > maximum:
        raise ValueError("Analysis metadata exceeds its size limit")
    value = json.loads(raw)
    if not isinstance(value, dict) or type(value.get("version")) is not int or value["version"] != VERSION:
        raise ValueError("Unsupported analysis metadata version")
    return value


def atomic(path, raw):
    fd, temporary = tempfile.mkstemp(prefix=".analysis-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as output:
            output.write(raw)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    finally:
        Path(temporary).unlink(missing_ok=True)


def save(path, value):
    atomic(path, json.dumps({"version": VERSION, **value}).encode())


def sha256(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def verify_native(path):
    with path.open("rb") as executable:
        # Require the pinned thin native binary, never an x86 or Rosetta slice.
        if executable.read(8) != bytes.fromhex("cffaedfe0c000001"):
            raise ValueError("Expected a native ARM64 Mach-O executable")


def authenticate(template, receipt):
    probe = template.get("maintenanceProbe")
    if not isinstance(probe, dict) or set(probe) != {"url", "cert", "key", "ca"}:
        raise ValueError("Provision the node-local diagnostic TLS probe")
    if any(not isinstance(probe[field], str) or not Path(probe[field]).is_absolute() for field in ("cert", "key", "ca")):
        raise ValueError("Use absolute diagnostic credential paths")
    url = urlsplit(probe["url"])
    if (url.scheme != "https" or not url.hostname or url.username or url.password or
            url.path not in ("", "/") or url.query or url.fragment):
        raise ValueError("Invalid diagnostic TLS endpoint")
    tls = ssl.create_default_context(cafile=probe["ca"])
    tls.minimum_version = ssl.TLSVersion.TLSv1_2
    tls.load_cert_chain(probe["cert"], probe["key"])
    with closing(http.client.HTTPSConnection(url.hostname, url.port, context=tls, timeout=3)) as client:
        for path in ("/v1/capabilities", "/v1/status"):
            client.request("GET", path)
            with client.getresponse() as response:
                if response.status != 200:
                    raise RuntimeError("Worker diagnostic request failed")
                raw = response.read(131073)
                if len(raw) > 131072:
                    raise ValueError("Worker diagnostic response exceeds its size limit")
                observed = json.loads(raw)
            if (not isinstance(observed, dict) or type(observed.get("protocolVersion")) is not int
                    or observed["protocolVersion"] != 1 or observed.get("workerId") != template["workerId"]
                    or observed.get("journalId") != receipt["journalId"]
                    or observed.get("workerBootId") != receipt["workerBootId"]):
                raise RuntimeError("Worker diagnostic identity changed during installation")
            if path.endswith("/capabilities"):
                expected = template["node"]
                profile = observed.get("profile")
                if (observed.get("maintenance") != 1 or not isinstance(profile, dict)
                        or any(profile.get(key) != expected.get(key) for key in ("binarySha256", "engineName", "architecture", "role", "multiPvTranscriptSha256"))):
                    raise RuntimeError("Worker diagnostic capability mismatch")
            else:
                recording = observed.get("recording")
                if not isinstance(recording, dict) or recording.get("recording") != "ready" or observed.get("inhibited") is not False:
                    raise RuntimeError("Worker is not ready to record")


def run(command):
    return subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=12)


class Manager:
    def __init__(self, root, execute=run, launch_agents=None, verify=authenticate):
        self.root = root
        self.execute = execute
        self.verify = verify
        self.agents = launch_agents or Path.home() / "Library/LaunchAgents"
        self.releases = root / "releases"
        self.approvals = root / "approved-releases.json"
        self.current = root / "current.json"
        self.flag = root / "inhibit.json"
        self.ready = root / "ready.json"
        self.template = root / "worker-config.json"
        self.command = (Path(__file__).resolve().parent / "chessctl")
        self.mode = "agent"
        self.domain = f"gui/{os.getuid()}"
        self.service = f"{self.domain}/{LABEL}"
        self.plist = self.agents / (LABEL + ".plist")

    def service_mode(self, template):
        self.mode = template.get("serviceMode", "agent")
        if self.mode not in ("agent", "daemon"):
            raise ValueError("Unsupported analysis service mode")
        if self.mode == "daemon":
            self.domain = "system"
            self.service = f"system/{LABEL}"
            self.plist = Path("/Library/LaunchDaemons") / (LABEL + ".plist")

    def launchctl(self, *arguments):
        prefix = ["/usr/bin/sudo", "-n"] if self.mode == "daemon" else []
        return self.execute([*prefix, "/bin/launchctl", *arguments])

    def daemon_plist(self):
        template = self.config()
        self.service_mode(template)
        if self.mode != "daemon" or os.getuid() == 0:
            raise ValueError("Configure an unprivileged daemon service account")
        import pwd
        user = pwd.getpwuid(os.getuid()).pw_name
        return plistlib.dumps({"Label": LABEL, "UserName": user,
            "ProgramArguments": [str(Path(sys.executable).resolve()), str(self.command), "analysis", "worker-run"],
            "RunAtLoad": True, "KeepAlive": True, "ThrottleInterval": 15, "ExitTimeOut": 15})

    def worker_run(self):
        # Stable LaunchDaemon entry point. Launchd runs this as the dedicated
        # account. The node-local worker itself verifies the current inhibit flag.
        selected = document(self.root / "launch.json")
        template = self.config()
        if template.get("serviceMode") != "daemon":
            raise ValueError("Daemon launch requires an explicit provisioned mode")
        configured = document(self.root / "resolved-worker.json")
        if configured.get("maintenanceRelease") != selected.get("release"):
            raise ValueError("Analysis launch selection mismatch")
        folder, node = self.preflight(selected.get("release"), template)
        os.execv(str(node), [str(node), str(folder / "analysis-worker.mjs"), "serve", str(self.root / "resolved-worker.json")])

    def manifest(self):
        data = document(self.approvals)
        releases = data.get("releases")
        if not isinstance(releases, dict) or len(releases) > 64:
            raise ValueError("Invalid approved release inventory")
        return releases

    def release(self, name, installed):
        name = release_id(name)
        entry = self.manifest().get(name)
        if (not isinstance(entry, dict) or type(entry.get("protocol")) is not int or entry["protocol"] != 1
                or type(entry.get("maintenance")) is not int or entry["maintenance"] != 1
                or entry.get("architecture") != "arm64" or entry.get("journalSchema") not in (4, 5)
                or type(entry.get("journalSchema")) is not int
                or entry.get("minimumNode") not in ("22.13.0", "24.0.0")):
            raise ValueError("Unknown or incompatible approved release")
        approval = entry.get("multiPvTranscriptSha256")
        if approval is not None and (not isinstance(approval, str) or not re.fullmatch(r"[0-9a-f]{64}", approval)):
            raise ValueError("Invalid MultiPV transcript approval")
        digests = entry.get("sha256")
        if (not isinstance(digests, dict) or set(digests) != set(ASSETS)
                or any(not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest) for digest in digests.values())):
            raise ValueError("Invalid approved artifact digest")
        folder = (self.releases if installed else self.root / "artifacts") / name
        if folder.is_symlink() or not folder.is_dir():
            raise ValueError("Approved artifact directory unavailable")
        for name, expected in digests.items():
            artifact = folder / name
            if not stat.S_ISREG(artifact.lstat().st_mode) or sha256(artifact) != expected:
                raise ValueError("Approved artifact digest mismatch")
        verify_native(folder / "stockfish")
        return entry, folder

    def stage(self, name):
        entry, source = self.release(name, False)
        target = self.releases / name
        if target.exists():
            self.release(name, True)
            return
        self.releases.mkdir(mode=0o700, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=self.releases) as temp:
            stage = Path(temp) / name
            stage.mkdir(mode=0o700)
            for asset in ASSETS:
                with (source / asset).open("rb") as origin, (stage / asset).open("xb") as output:
                    shutil.copyfileobj(origin, output, length=1024 * 1024)
                    output.flush()
                    os.fsync(output.fileno())
                if sha256(stage / asset) != entry["sha256"][asset]:
                    raise ValueError("Artifact changed while staging")
                (stage / asset).chmod(0o500 if asset == "stockfish" else 0o400)
            stage.rename(target)
            fd = os.open(self.releases, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)

    def config(self):
        template = document(self.template)
        node = template.get("node")
        if (not isinstance(node, dict) or node.get("architecture") != "arm64"
                or not isinstance(template.get("workerId"), str)
                or not re.fullmatch(r"[a-zA-Z0-9._-]{1,128}", template["workerId"])):
            raise ValueError("Invalid provisioned worker profile")
        for field in ("nodeRuntime", "journal", "cert", "key", "ca"):
            if not isinstance(template.get(field), str) or not Path(template[field]).is_absolute():
                raise ValueError("Worker configuration requires absolute paths")
        return template

    def preflight(self, release, template):
        entry, folder = self.release(release, True)
        node = Path(template["nodeRuntime"]).resolve(strict=True)
        verify_native(node)
        result = self.execute([str(node), "--version"])
        match = re.fullmatch(r"v([0-9]+)\.([0-9]+)\.([0-9]+)", result.stdout.strip())
        if result.returncode or not match or tuple(map(int, match.groups())) < tuple(map(int, entry["minimumNode"].split("."))):
            raise ValueError("Node runtime is incompatible")
        if template["node"].get("multiPvTranscriptSha256") != entry.get("multiPvTranscriptSha256"):
            raise ValueError("Release does not approve the provisioned MultiPV transcript")
        if template["node"].get("binarySha256") != entry["sha256"]["stockfish"]:
            raise ValueError("Release would change the provisioned engine profile")
        journal = Path(template["journal"])
        if journal.exists():
            with sqlite3.connect(journal.as_uri() + "?mode=ro", uri=True, timeout=1) as database:
                schema = database.execute("PRAGMA user_version").fetchone()[0]
                if schema != entry["journalSchema"]:
                    raise ValueError("Journal schema requires an explicit migration or recovery")
        return folder, node

    def stopped(self):
        status = self.launchctl("print", self.service)
        # Treat other launchctl errors as unknown ownership.
        return status.returncode == 113 or (status.returncode == 1 and "Could not find service" in status.stderr)

    def inspect_absence(self):
        if not self.stopped():
            raise RuntimeError("Analysis launchd job is still registered or its state is unknown")
        # Check every installed release path. lsof matches the executable vnode,
        # so recycled PIDs and lookalike command lines cannot authorize a start.
        if self.releases.exists():
            for item in self.releases.iterdir():
                if item.name.startswith("."):
                    continue
                if item.is_symlink() or not item.is_dir():
                    raise RuntimeError("Invalid installed analysis release directory")
                binary = item / "stockfish"
                if not stat.S_ISREG(binary.lstat().st_mode):
                    raise RuntimeError("Cannot establish analysis executable identity")
                result = self.execute(["/usr/sbin/lsof", "-t", "--", str(binary)])
                if result.returncode != 1 or result.stdout.strip() or result.stderr.strip():
                    raise RuntimeError("Owned analysis executable is still in use or could not be inspected")

    def paused(self, template):
        if not self.flag.exists():
            return False
        marker = document(self.flag)
        if marker.get("workerId") != template["workerId"]:
            raise ValueError("Maintenance state belongs to a different worker")
        return marker.get("paused") is True

    def set_paused(self, template, paused):
        marker = document(self.flag)
        if marker.get("workerId") != template["workerId"]:
            raise ValueError("Maintenance state belongs to a different worker")
        save(self.flag, {**marker, "paused": paused})

    def stop(self, template):
        save(self.flag, {"workerId": template["workerId"], "enabled": False,
                         "generation": uuid.uuid4().hex, "paused": self.paused(template)})
        self.flag.with_suffix(".json.reconciled").unlink(missing_ok=True)
        disable = self.launchctl("disable", self.service)
        if disable.returncode:
            raise RuntimeError("Could not persist launchd analysis disable")
        if not self.stopped():
            self.launchctl("bootout", self.service)
        deadline = time.monotonic() + 4
        while not self.stopped() and time.monotonic() < deadline:
            time.sleep(.1)
        self.inspect_absence()

    def start(self, release, template):
        if not self.stopped():
            # A prior successful start is idempotent only with the same enabled release.
            receipt = document(self.ready)
            marker = document(self.flag)
            if receipt.get("generation") == marker.get("generation") and marker.get("enabled") is True and receipt.get("release") == release:
                self.verify(template, receipt)
                return
            raise RuntimeError("Analysis service requires reconciliation")
        folder, node = self.preflight(release, template)
        self.inspect_absence()
        if self.mode == "daemon":
            metadata = self.plist.lstat()
            if not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != 0 or metadata.st_mode & 0o022:
                raise RuntimeError("Install the approved root-owned analysis LaunchDaemon plist first")
            if self.plist.read_bytes() != self.daemon_plist():
                raise RuntimeError("Installed analysis LaunchDaemon differs from the provisioned definition")
        else:
            self.agents.mkdir(parents=True, exist_ok=True)
        marker = {"workerId": template["workerId"], "enabled": True, "generation": uuid.uuid4().hex,
                  "paused": self.paused(template)}
        config = {key: value for key, value in template.items() if key not in ("version", "nodeRuntime", "serviceMode", "maintenanceProbe")}
        config.update(binary=str(folder / "stockfish"), maintenanceState=str(self.flag),
                      maintenanceReady=str(self.ready), maintenanceRelease=release)
        config_path = self.root / "resolved-worker.json"
        save(config_path, config)
        save(self.root / "launch.json", {"release": release})
        self.ready.unlink(missing_ok=True)
        save(self.flag.with_suffix(".json.reconciled"), marker)
        save(self.flag, marker)
        plist = {"Label": LABEL, "RunAtLoad": True, "KeepAlive": True, "ThrottleInterval": 15,
                 "ExitTimeOut": 15, "ProgramArguments": [str(node), str(folder / "analysis-worker.mjs"), "serve", str(config_path)],
                 "StandardOutPath": str(self.root / "worker.log"), "StandardErrorPath": str(self.root / "worker.log")}
        if self.mode == "agent":
            atomic(self.plist, plistlib.dumps(plist))
        try:
            for command in (["enable", self.service], ["bootstrap", self.domain, str(self.plist)]):
                if self.launchctl(*command).returncode:
                    raise RuntimeError("Analysis launchd start failed")
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                if self.ready.exists():
                    report = document(self.ready)
                    if (report.get("generation") == marker["generation"] and report.get("release") == release
                            and report.get("workerId") == template["workerId"] and report.get("protocol") == 1):
                        self.verify(template, report)
                        return
                time.sleep(.1)
            raise RuntimeError("Worker readiness did not match the staged release")
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, http.client.HTTPException):
            self.stop(template)
            raise

    def apply(self, release, template, record):
        self.preflight(release, template)
        previous = record.get("active")
        if release == previous and not record.get("pending"):
            return self.start(release, template)
        if record.get("pending") not in (None, release):
            raise RuntimeError("An interrupted release change must be reconciled or rolled back")
        # Rollback compatibility is checked before stopping the old release.
        if previous:
            self.preflight(previous, template)
        was_running = not self.stopped()
        if not record.get("pending"):
            record = {**record, "pending": release, "restartPrevious": was_running}
            save(self.current, record)
        try:
            self.stop(template)
            self.start(release, template)
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, http.client.HTTPException):
            if previous and record.get("restartPrevious"):
                self.start(previous, template)
            save(self.current, {"active": previous, "previous": record.get("previous")})
            raise
        save(self.current, {"active": release, "previous": previous})

    def dispatch(self, operation, release=None):
        if operation not in OPERATIONS:
            raise ValueError("Unknown analysis maintenance operation")
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.root.is_symlink() or self.root.stat().st_uid != os.getuid() or self.root.stat().st_mode & 0o077:
            raise ValueError("Analysis maintenance requires a private node directory")
        with (self.root / "maintenance.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise RuntimeError("Analysis maintenance is already running on this node") from error
            record = document(self.current) if self.current.exists() else {}
            if operation == "inventory":
                return {"version": VERSION, "approved": sorted(map(release_id, self.manifest())),
                        "active": record.get("active"), "previous": record.get("previous"), "pending": record.get("pending")}
            if operation == "stage":
                self.stage(release)
            else:
                if platform.system() != "Darwin" or platform.machine() != "arm64":
                    raise RuntimeError("Analysis service management requires native ARM64 macOS")
                template = self.config()
                self.service_mode(template)
                if operation == "stop":
                    self.stop(template)
                elif operation in ("pause", "resume"):
                    self.set_paused(template, operation == "pause")
                elif operation == "restart":
                    if record.get("pending"):
                        raise RuntimeError("Resolve the interrupted release change before restarting")
                    self.preflight(record.get("active"), template)
                    self.stop(template)
                    self.start(record["active"], template)
                elif operation == "reconcile":
                    self.inspect_absence()
                elif operation == "start":
                    if record.get("pending"):
                        raise RuntimeError("Resume or roll back the interrupted release change")
                    self.start(record.get("active"), template)
                elif operation == "rollback" and record.get("pending"):
                    self.stop(template)
                    if record.get("active") and record.get("restartPrevious"):
                        self.start(record["active"], template)
                    save(self.current, {"active": record.get("active"), "previous": record.get("previous")})
                else:
                    self.apply(release if operation == "apply" else record.get("previous"), template, record)
            return {"version": VERSION, "operation": operation, "state": "complete"}


def remote(root, route, operation, release=None, execute=run):
    """Use only provisioned routes, host-key identity and a fixed remote CLI."""
    if operation not in OPERATIONS or (release is not None) != (operation in ("stage", "apply")):
        raise ValueError("Invalid remote maintenance operation")
    settings = document(root / "remote.json")
    routes = settings.get("routes")
    if route not in ("bridge", "lan") or not isinstance(routes, dict):
        raise ValueError("Choose a configured maintenance route")
    target = routes.get(route)
    alias = settings.get("hostKeyAlias")
    command = settings.get("chessctl")
    if (not isinstance(target, str) or not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*@[a-zA-Z0-9][a-zA-Z0-9.-]*", target)
            or not isinstance(alias, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}", alias)
            or not isinstance(command, str) or not Path(command).is_absolute()):
        raise ValueError("Remote maintenance is unavailable on the selected route")
    ssh = ["/usr/bin/ssh", "-nT", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
           "-o", f"HostKeyAlias={alias}", "-o", "ConnectTimeout=4", "-o", "ServerAliveInterval=4",
           "-o", "ServerAliveCountMax=2", target,
           shlex.join([command, "analysis", "maintenance", operation, *([release_id(release)] if release else [])])]
    if execute is run:
        execute = lambda args: subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=105)
    result = execute(ssh)
    if result.returncode:
        raise RuntimeError("Remote maintenance failed or the host is offline. Inspect node state before retrying.")
    if len(result.stdout) > 16384:
        raise RuntimeError("Invalid remote maintenance response")
    response = json.loads(result.stdout)
    if not isinstance(response, dict) or type(response.get("version")) is not int or response["version"] != VERSION:
        raise RuntimeError("Unsupported remote maintenance response")
    if operation == "inventory":
        approved = response.get("approved")
        if not isinstance(approved, list) or len(approved) > 64:
            raise RuntimeError("Invalid remote approved inventory")
        return {"version": VERSION, "approved": [release_id(item) for item in approved],
                **{key: release_id(response[key]) if response.get(key) else None for key in ("active", "previous", "pending")}}
    if response.get("state") != "complete" or response.get("operation") != operation:
        raise RuntimeError("Unconfirmed remote maintenance result")
    return {"version": VERSION, "operation": operation, "state": "complete"}
