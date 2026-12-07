#!/usr/bin/env python3
"""Standalone macOS programme streamer. Requires macOS 13+, Xcode CLT and FFmpeg."""
import argparse
from datetime import datetime
import os
from pathlib import Path
import platform
import runpy
import shutil
import signal
import subprocess
import tempfile
import time
from urllib.request import urlopen
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent
shared = runpy.run_path(str(ROOT / "chess-stream.py"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["preview", "live"])
    parser.add_argument("--base-url", default="http://127.0.0.1:3000")
    parser.add_argument("--layout", choices=["wide", "vertical", "both"], default="both")
    parser.add_argument("--seconds", type=int, default=30, help="preview duration")
    args = parser.parse_args()
    if args.seconds <= 0 or urlsplit(args.base_url).scheme not in ("http", "https"):
        parser.error("Enter a positive preview duration and an HTTP(S) base URL")
    if platform.system() != "Darwin" or int(platform.mac_ver()[0].split(".")[0]) < 13:
        parser.error("Requires macOS 13 or later")
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg or not shutil.which("xcrun"):
        parser.error("Install FFmpeg and Xcode Command Line Tools")
    live = args.action == "live"
    groups = shared["read_destinations"](args.layout) if live else {}
    layouts = [k for k in shared["PAGES"] if args.layout in ("both", k) and (not live or groups[k])]
    for layout in layouts:
        page_url = args.base_url.rstrip("/") + shared["PAGES"][layout]
        try:
            with urlopen(page_url, timeout=10):
                pass
        except OSError as err:
            raise RuntimeError(f"Cannot open {page_url}. Check that the director is running.") from err
    cache = Path.home() / "Library/Caches/chess-stream"
    cache.mkdir(parents=True, exist_ok=True)
    helper = cache / "chess-capture"
    sources = [ROOT / "mac/main.swift", ROOT / "mac/ProgrammeAudio.swift"]
    audio_script = ROOT / "mac/programme-audio.js"
    if not helper.exists() or any(s.stat().st_mtime > helper.stat().st_mtime for s in sources):
        with tempfile.TemporaryDirectory(dir=cache) as build:
            binary = Path(build) / helper.name
            subprocess.run(["xcrun", "swiftc", "-swift-version", "5", "-O", "-target",
                            platform.machine() + "-apple-macosx13.0", *map(str, sources), "-o", str(binary)], check=True)
            os.replace(binary, helper)
    workers = []
    publishers = []
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    def reload_pages(*_):
        for worker in workers:
            if worker.poll() is None:
                worker.send_signal(signal.SIGUSR1)
    def stop(*_):
        raise KeyboardInterrupt
    signal.signal(signal.SIGUSR1, reload_pages)
    signal.signal(signal.SIGTERM, stop)
    try:
        for layout in layouts:
            url = args.base_url.rstrip("/") + shared["PAGES"][layout]
            worker = subprocess.Popen([str(helper), url, layout, str(audio_script)], stdout=subprocess.PIPE)
            workers.append(worker)
            command = [ffmpeg, "-nostdin", "-nostats", "-loglevel", "quiet" if live else "error",
                       "-i", "pipe:0"]
            targets = groups[layout] if live else [f"chess-{layout}-{stamp}.mkv"]
            for target in targets:
                command += ["-map", "0:v:0", "-map", "0:a:0", "-c", "copy"]
                command += ["-f", "flv"] if live else ["-t", str(args.seconds)]
                command.append(target)
            publishers.append(subprocess.Popen(command, stdin=worker.stdout))
            worker.stdout.close()
            print(f"{layout}: {url} -> " + (f"{len(targets)} output(s)" if live else targets[0]), flush=True)
        print(f"Refresh both pages after deploy: kill -USR1 {os.getpid()}", flush=True)
        deadline = time.monotonic() + args.seconds + 60
        while True:
            for worker, pub in zip(workers, publishers):
                code = pub.poll()
                if code not in (None, 0) or (live and code is not None):
                    raise RuntimeError(f"FFmpeg publisher exited with status {code}")
                if worker.poll() is not None and code is None:
                    if live or pub.wait(timeout=5) != 0:
                        raise RuntimeError("Capture helper stopped")
            if not live and all(pub.poll() == 0 for pub in publishers):
                return
            if not live and time.monotonic() > deadline:
                raise RuntimeError("Preview timed out. Check screen/audio capture permission.")
            time.sleep(.25)
    except KeyboardInterrupt:
        pass
    finally:
        for proc in workers + publishers:
            if proc.poll() is None:
                proc.terminate()
        for proc in workers + publishers:
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as err:
        raise SystemExit(str(err))
