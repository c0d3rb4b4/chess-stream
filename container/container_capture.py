"""Headless Chromium capture for the Debian broadcaster image."""
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path
import os
import signal
import subprocess
import time
from urllib.request import urlopen


def stop(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def capture(args, url, monitor, endpoints):
    layout = args.layout
    with urlopen(url, timeout=10):
        pass
    width, height = {720: (1280, 720), 1080: (1920, 1080)}[args.height]
    if layout == "vertical":
        width, height = height, width
    size = f"{width}x{height}"
    display = ":91" if layout == "wide" else ":92"
    env = dict(os.environ, DISPLAY=display)
    def interrupt(*_):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, interrupt)
    signal.signal(signal.SIGINT, interrupt)
    with ExitStack() as resources:
        def start(cmd, **options):
            child = subprocess.Popen(cmd, env=env, **options)
            resources.callback(stop, child)
            return child

        xvfb = start(["Xvfb", display, "-screen", "0", size + "x24", "-nolisten", "tcp"])
        for _ in range(100):
            if subprocess.run(["xdpyinfo"], env=env, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL).returncode == 0:
                break
            if xvfb.poll() is not None:
                raise RuntimeError(f"{layout}: virtual display exited")
            time.sleep(.05)
        else:
            raise RuntimeError(f"{layout}: virtual display did not start")

        wm = start(["openbox", "--sm-disable"], stderr=subprocess.DEVNULL)
        for _ in range(100):
            ready = subprocess.check_output(["xprop", "-root", "_NET_SUPPORTING_WM_CHECK"], env=env, text=True)
            if "window id #" in ready:
                break
            if wm.poll() is not None:
                raise RuntimeError(f"{layout}: window manager exited")
            time.sleep(.05)
        else:
            raise RuntimeError(f"{layout}: window manager did not become ready")
        browser = start(["chromium", "--no-sandbox", "--disable-gpu", "--disable-extensions",
                         "--no-first-run", "--disable-session-crashed-bubble",
                         "--disable-background-timer-throttling", "--disable-renderer-backgrounding",
                         "--autoplay-policy=no-user-gesture-required", "--force-device-scale-factor=1",
                         f"--user-data-dir=/tmp/chess-chromium-{layout}", "--window-position=0,0",
                         f"--window-size={width},{height}", "--kiosk", url],
                        stderr=subprocess.DEVNULL)
        # Wait until Chromium has mapped a window on this layout's private display.
        for _ in range(150):
            tree = subprocess.check_output(["xwininfo", "-root", "-tree"], env=env, text=True)
            if any("chromium" in line.lower() and size in line for line in tree.splitlines()):
                break
            if browser.poll() is not None:
                raise RuntimeError(f"{layout}: Chromium exited at startup")
            time.sleep(.1)
        else:
            raise RuntimeError(f"{layout}: Chromium did not map a full-size programme window")

        ffmpeg = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error"]
        rate = ("6800k" if layout == "vertical" else "6000k") if args.height == 1080 else "4000k"
        command = ffmpeg + [
            "-thread_queue_size", "64", "-f", "x11grab", "-draw_mouse", "0", "-video_size", size,
            "-framerate", "30", "-i", display, "-thread_queue_size", "128", "-f", "pulse", "-i", monitor,
            "-map", "0:v:0", "-map", "1:a:0", "-c:v", "libx264", "-preset", "veryfast",
            "-tune", "zerolatency", "-pix_fmt", "yuv420p", "-b:v", rate, "-maxrate", rate,
            "-bufsize", rate, "-g", "60", "-sc_threshold", "0", "-c:a", "aac", "-ar", "48000",
            "-ac", "2", "-b:a", "160k"]
        if endpoints:
            encoder = start(command + ["-f", "flv", "pipe:1"], stdout=subprocess.PIPE)
            publish = ffmpeg + ["-i", "pipe:0"]
            for target in endpoints:
                publish += ["-map", "0:v", "-map", "0:a", "-c", "copy", "-f", "flv", target]
            try:
                # FFmpeg errors may contain destination credentials.
                publisher = start(publish, stdin=encoder.stdout, stderr=subprocess.DEVNULL)
            finally:
                encoder.stdout.close()
            print(f"[{layout}] {size} to {len(endpoints)} destination(s)", flush=True)
        else:
            filename = Path.cwd() / f"chess-{layout}-{datetime.now():%Y%m%d-%H%M%S-%f}.mkv"
            encoder = start(command + ["-t", str(args.seconds), str(filename)])
            publisher = None
            print(f"[{layout}] Recording {filename}", flush=True)
        try:
            while True:
                if browser.poll() is not None or xvfb.poll() is not None or wm.poll() is not None:
                    raise RuntimeError(f"{layout}: browser or display exited")
                if publisher and publisher.poll() is not None:
                    raise RuntimeError(f"{layout}: RTMP publisher exited with status {publisher.returncode}")
                if encoder.poll() is not None:
                    if endpoints or encoder.returncode:
                        raise RuntimeError(f"{layout}: encoder exited with status {encoder.returncode}")
                    return 0
                time.sleep(.3)
        except KeyboardInterrupt:
            return 0
