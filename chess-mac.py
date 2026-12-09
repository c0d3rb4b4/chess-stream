#!/usr/bin/env python3
"""Standalone macOS programme streamer. Requires macOS 13+, Xcode CLT and FFmpeg."""
import argparse
from contextlib import ExitStack
import json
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


def verify_preview(path, seconds, target=30, fixed=False):
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries",
         "stream=index,codec_type:stream_tags=DURATION:packet=stream_index,pts_time,size",
         "-of", "json", path], capture_output=True, text=True, check=True)
    durations = {}
    data = json.loads(result.stdout)
    video_index = None
    for stream in data["streams"]:
        if stream["codec_type"] == "video":
            video_index = stream["index"]
        duration = stream.get("tags", {}).get("DURATION")
        if duration:
            hours, minutes, secs = map(float, duration.split(":"))
            durations[stream["codec_type"]] = hours * 3600 + minutes * 60 + secs
    for kind in ("video", "audio"):
        actual = durations.get(kind, 0)
        if actual < seconds - 0.25:
            raise RuntimeError(f"{path}: {kind} ended at {actual:.2f}s, expected {seconds}s")
    packets = [p for p in data.get("packets", []) if p["stream_index"] == video_index]
    frames = len(packets)
    if not frames:
        raise RuntimeError(f"{path}: no encoded video frames")
    duration = durations["video"]
    fps = frames / duration
    kbps = sum(int(p["size"]) for p in packets) * 8 / duration / 1000
    print(f"{path}: {frames} video frames, {fps:.1f} fps (target {target}), {kbps:.0f} video kbps")
    if fixed:
        times = [float(p["pts_time"]) for p in packets]
        if any(abs(b - a - 1 / target) > .002 for a, b in zip(times, times[1:])):
            raise RuntimeError(f"{path}: irregular video timestamps at fixed {target} fps")
    if fixed and abs(frames - seconds * target) > 2:
        raise RuntimeError(f"{path}: expected {seconds * target} frames for fixed {target} fps")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["preview", "live"])
    parser.add_argument("--base-url", default="http://127.0.0.1:3000")
    parser.add_argument("--layout", choices=["wide", "vertical", "both"], default="both")
    parser.add_argument("--seconds", type=int, default=30, help="preview duration")
    parser.add_argument("--diagnose-pacing", action="store_true",
                        help="report WebKit, screen capture and encoder frame rates every 5 seconds")
    parser.add_argument("--fps", choices=(30, 60), type=int, default=30)
    parser.add_argument("--wide-kbps", type=int, default=6000)
    parser.add_argument("--vertical-kbps", type=int, default=6000)
    parser.add_argument("--cbr", action="store_true", help="require hardware constant bitrate encoding")
    args = parser.parse_args()
    if not all(500 <= rate <= 30000 for rate in (args.wide_kbps, args.vertical_kbps)):
        parser.error("Video bitrates must be between 500 and 30000 kbps")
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
    sources = [ROOT / "mac/main.swift", ROOT / "mac/ProgrammeAudio.swift", ROOT / "mac/CaptureTelemetry.swift"]
    audio_script = ROOT / "mac/programme-audio.js"
    if not helper.exists() or any(s.stat().st_mtime > helper.stat().st_mtime for s in sources):
        with tempfile.TemporaryDirectory(dir=cache) as build:
            binary = Path(build) / helper.name
            subprocess.run(["xcrun", "swiftc", "-swift-version", "5", "-O", "-target",
                            platform.machine() + "-apple-macosx13.0", *map(str, sources), "-o", str(binary)], check=True)
            os.replace(binary, helper)
    telemetry = Path.home() / "Library/Application Support/chess-stream/capture-telemetry"
    if live:
        telemetry.mkdir(parents=True, exist_ok=True, mode=0o700)
    worker = None
    files = {}
    publishers = []
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    def reload_pages(*_):
        if worker is not None and worker.poll() is None:
            worker.send_signal(signal.SIGUSR1)
    def stop(*_):
        raise KeyboardInterrupt
    signal.signal(signal.SIGUSR1, reload_pages)
    signal.signal(signal.SIGTERM, stop)
    try:
        with ExitStack() as pipes:
            args_helper = [str(helper), args.action, str(audio_script)]
            outputs = []
            for layout in layouts:
                url = args.base_url.rstrip("/") + shared["PAGES"][layout]
                read_fd, write_fd = os.pipe()
                pipes.callback(os.close, write_fd)
                args_helper.extend([layout, url, str(write_fd)])
                outputs.append(write_fd)
                command = [ffmpeg, "-nostdin", "-nostats", "-loglevel", "quiet" if live else "error",
                           "-i", "pipe:0"]
                targets = groups[layout] if live else [f"chess-{layout}-{stamp}.mkv"]
                for target in targets:
                    command += ["-map", "0:v:0", "-map", "0:a:0", "-c", "copy"]
                    command += ["-f", "flv"] if live else ["-t", str(args.seconds)]
                    command.append(target)
                with os.fdopen(read_fd, "rb") as source:
                    publishers.append(subprocess.Popen(command, stdin=source))
                if not live:
                    files[layout] = targets[0]
                print(f"{layout}: {url} -> " + (f"{len(targets)} output(s)" if live else targets[0]), flush=True)
            worker = subprocess.Popen(args_helper, pass_fds=outputs,
                                      env={**os.environ, "CHESS_FPS": str(args.fps),
                                           "CHESS_WIDE_KBPS": str(args.wide_kbps),
                                           "CHESS_VERTICAL_KBPS": str(args.vertical_kbps),
                                           "CHESS_CBR": str(int(args.cbr)), "CHESS_PACING": str(int(args.diagnose_pacing)),
                                           **({"CHESS_TELEMETRY_DIRECTORY": str(telemetry), "CHESS_TELEMETRY_PARENT": str(os.getpid())} if live else {})})
        print(f"Refresh both pages after deploy: kill -USR1 {os.getpid()}", flush=True)
        deadline = time.monotonic() + args.seconds + 60
        while True:
            for layout, pub in zip(layouts, publishers):
                code = pub.poll()
                if code not in (None, 0) or (live and code is not None):
                    raise RuntimeError(f"{layout}: FFmpeg publisher exited with status {code}")
            if worker.poll() is not None:
                raise RuntimeError(f"Capture helper exited with status {worker.returncode}")
            if not live and all(pub.poll() == 0 for pub in publishers):
                for path in files.values():
                    verify_preview(path, args.seconds, args.fps, args.fps == 60)
                return
            if not live and time.monotonic() > deadline:
                raise RuntimeError("Preview timed out. Check screen/audio capture permission.")
            time.sleep(.25)
    except KeyboardInterrupt:
        pass
    finally:
        processes = ([worker] if worker else []) + publishers
        for proc in processes:
            if proc.poll() is None:
                proc.terminate()
        for proc in processes:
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
