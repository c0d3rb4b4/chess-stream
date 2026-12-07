#!/usr/bin/python3
"""Broadcast the chess director with Debian 13 GStreamer. Run --help for usage."""
import argparse
from contextlib import contextmanager
import getpass
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parent
CONFIG = Path(os.environ.get("CHESS_CONFIG_DIR", ROOT)) / "chess-stream.json"
LEGACY_CONFIG = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "chess-stream/destinations.json"
PAGES = {"wide": "/programme", "vertical": "/programmevertical"}
TARGETS = {"wide": ("Twitch landscape", "YouTube landscape"), "vertical": ("YouTube vertical",)}
BASE_URL = os.environ.get("CHESS_DIRECTOR_BASE_URL", "http://127.0.0.1:3000").rstrip("/")


def valid_url(url):
    if not isinstance(url, str):
        return False
    parsed = urlsplit(url)
    return (parsed.scheme in ("rtmp", "rtmps") and parsed.hostname
            and parsed.path.strip("/") and not any(c.isspace() for c in url))


def ingest_url(base, key, label):
    if not isinstance(base, str) or any(c.isspace() for c in base):
        raise ValueError(f"{label} must be an RTMP(S) base URL.")
    parts = urlsplit(base)
    if parts.scheme not in ("rtmp", "rtmps") or not parts.hostname or parts.fragment:
        raise ValueError(f"{label} must be an RTMP(S) base URL without a fragment.")
    path = parts.path.rstrip("/") + "/" + quote(key, safe="-._~")
    return parts._replace(path=path).geturl()


def read_destinations(layout):
    path = LEGACY_CONFIG if not CONFIG.exists() and LEGACY_CONFIG.is_file() else CONFIG
    if not path.is_file():
        raise ValueError(f"Create {CONFIG} beside the launcher and enter your destinations.")
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    return parse_destinations(data, layout, path)


def parse_destinations(data, layout, path):
    groups = {name: [] for name in PAGES}
    if isinstance(data, dict) and "streams" in data:
        streams = data["streams"]
        if not isinstance(streams, list) or not streams:
            raise ValueError("streams must be a non-empty array.")
        for index, stream in enumerate(streams, start=1):
            if not isinstance(stream, dict) or not isinstance(stream.get("name"), str) or not stream["name"].strip():
                raise ValueError(f"Stream {index} needs a name.")
            name = stream["name"]
            default = "vertical" if "vertical" in name.lower().split() else "wide"
            view = stream.get("layout", default)
            if view not in ("wide", "vertical"):
                raise ValueError(f"Stream {index}: layout must be wide or vertical.")
            if layout != "both" and view != layout:
                continue
            key = stream.get("streamKey")
            if not isinstance(key, str) or not key or any(c.isspace() for c in key):
                raise ValueError(f"Stream {index} needs a streamKey without whitespace.")
            groups[view].append(ingest_url(stream.get("baseUrl"), key, f"Stream {index} baseUrl"))
            backup = stream.get("backupBaseUrl")
            if backup not in (None, ""):
                groups[view].append(ingest_url(backup, key, f"Stream {index} backupBaseUrl"))
    else:
        for view, labels in TARGETS.items():
            if layout != "both" and view != layout:
                continue
            for label in labels:
                if not isinstance(data, dict) or not valid_url(data.get(label)):
                    raise ValueError(f"Invalid or missing destination for '{label}' in {path}.")
                groups[view].append(data[label])
    urls = [url for group in groups.values() for url in group]
    if not urls:
        raise ValueError(f"No destinations configured for {layout}.")
    if len(set(urls)) != len(urls):
        raise ValueError(f"Each destination in {path} needs a different URL including its key.")
    return groups


def setup():
    template = ROOT / "chess-stream.example.json"
    destinations = json.loads(template.read_text(encoding="utf-8"))
    for stream in destinations["streams"]:
        name = stream["name"]
        stream["streamKey"] = getpass.getpass(f"{name} – stream key (hidden): ").strip()
        if not stream["streamKey"] or any(c.isspace() for c in stream["streamKey"]):
            raise ValueError(f"Invalid stream key for {name}.")
    parse_destinations(destinations, "both", CONFIG)
    CONFIG.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile(mode="w", dir=CONFIG.parent, delete=False) as f:
        json.dump(destinations, f, indent=2)
    os.replace(f.name, CONFIG)
    print(f"Destinations saved privately in {CONFIG}")


def supervise(args, layouts):
    children = []
    def stop(_signum, _frame):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, stop)
    try:
        # Each WebKit process routes its audio to its own virtual output.
        for name in layouts:
            command = [sys.executable, __file__, args.action, name, "--height", str(args.height),
                       "--seconds", str(args.seconds)]
            children.append(subprocess.Popen(command, start_new_session=True))
        while True:
            codes = [child.poll() for child in children]
            if any(code not in (None, 0) for code in codes):
                for name, code in zip(layouts, codes):
                    if code not in (None, 0):
                        print(f"[{name}] Broadcaster exited with status {code}.", file=sys.stderr)
                return 1
            if args.action == "live" and any(code is not None for code in codes):
                print("Live layout stopped unexpectedly.", file=sys.stderr)
                return 1
            if all(code is not None for code in codes):
                return 0
            time.sleep(0.3)
    except KeyboardInterrupt:
        return 0
    finally:
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        for child in children:
            if child.poll() is None:
                child.send_signal(signal.SIGINT)
        for child in children:
            try:
                child.wait(timeout=8)
            except subprocess.TimeoutExpired:
                os.killpg(child.pid, signal.SIGKILL)
                child.wait()


@contextmanager
def programme_audio(layout):
    # An isolated virtual output captures only the WebKit audio of this layout.
    sink = f"chess_{layout}_{os.getpid()}"
    result = subprocess.run(["pactl", "load-module", "module-null-sink", f"sink_name={sink}",
                             "rate=48000", "channels=2"], capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError("Could not open the virtual audio device. Run pactl info and start your user audio server.")
    module = result.stdout.strip()
    try:
        os.environ["PULSE_SINK"] = sink
        yield f"{sink}.monitor"
    finally:
        subprocess.run(["pactl", "unload-module", module], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def feed(args, audio_monitor):
    import gi
    gi.require_version("Gst", "1.0")
    from gi.repository import Gst, GLib, GObject

    # Negotiate the CPU-backed BGRA format. In GStreamer 1.26 forcing this
    # environment switch resets the negotiated dimensions to 1920x1080.
    if os.environ.get("LIBGL_ALWAYS_SOFTWARE") == "true":
        os.environ.pop("LIBGL_ALWAYS_SOFTWARE")
    Gst.init(None)
    name = args.layout
    url = BASE_URL + PAGES[name]
    with urlopen(url, timeout=5) as response:
        if response.status != 200:
            raise RuntimeError(f"{url} returned HTTP {response.status}")
    live = args.action == "live"
    width, height = {1080: (1920, 1080), 720: (1280, 720)}[args.height]
    if name == "vertical":
        width, height = height, width
    endpoints = []
    if live:
        endpoints = read_destinations(name)[name]
        outputs = "flvmux name=mux streamable=true ! tee name=out "
        for index in range(len(endpoints)):
            outputs += f"out. ! queue ! rtmp2sink name=dest{index} sync=false async=false "
    else:
        outputs = "matroskamux name=mux ! filesink name=recording "
    embedded_audio = audio_monitor is None
    source = "wpesrc name=web web.video" if embedded_audio else "wpevideosrc name=web"
    audio_source = ("audiotestsrc is-live=true wave=silence ! audiomixer name=mix ignore-inactive-pads=true"
                    if embedded_audio else f"pulsesrc device={audio_monitor}")
    pipeline = Gst.parse_launch(
        f"{source} ! "
        f"video/x-raw,format=BGRA,width={width},height={height},framerate=30/1 ! "
        "queue max-size-buffers=3 max-size-bytes=0 max-size-time=0 leaky=downstream ! "
        "videoconvert ! video/x-raw,format=I420 ! "
        f"x264enc name=video_encoder bitrate={6000 if args.height == 1080 else 4000} speed-preset=veryfast tune=zerolatency "
        "key-int-max=60 bframes=0 option-string=scenecut=0 ! h264parse ! "
        "video/x-h264,stream-format=avc,alignment=au ! queue ! mux. "
        f"{audio_source} ! queue ! audioconvert ! audioresample ! "
        "audio/x-raw,rate=48000,channels=2 ! avenc_aac name=audio_encoder bitrate=128000 ! aacparse ! "
        "audio/mpeg,mpegversion=4,stream-format=raw ! queue ! mux. " + outputs
    )
    if live:
        for index, address in enumerate(endpoints):
            pipeline.get_by_name(f"dest{index}").set_property("location", address)
    else:
        filename = Path.cwd() / f"chess-{name}-{datetime.now():%Y%m%d-%H%M%S-%f}.mkv"
        pipeline.get_by_name("recording").set_property("location", str(filename))
        print(f"[{name}] Recording {filename}", flush=True)
    web = pipeline.get_by_name("web")
    web.set_property("location", url)
    def autoplay(_source, view):
        settings = GObject.new(view.find_property("settings").value_type,
                               media_playback_requires_user_gesture=False, enable_webaudio=True)
        view.set_property("settings", settings)
    browser = web
    if embedded_audio:
        browser = web.get_static_pad("video").get_target().get_parent_element()
        mixer = pipeline.get_by_name("mix")
        audio_inputs = {}
        def connect_audio(_web, pad):
            if not pad.get_name().startswith("audio_"):
                return
            branch = Gst.parse_bin_from_description(
                "queue ! audioconvert ! audioresample ! capsfilter caps=audio/x-raw,rate=48000,channels=2", True)
            pipeline.add(branch)
            sink = mixer.request_pad_simple("sink_%u")
            if (branch.get_static_pad("src").link(sink) != Gst.PadLinkReturn.OK
                    or pad.link(branch.get_static_pad("sink")) != Gst.PadLinkReturn.OK):
                mixer.release_request_pad(sink)
                pipeline.remove(branch)
                print(f"[{name}] Failed to link browser audio", file=sys.stderr)
                return
            audio_inputs[pad.get_name()] = (branch, sink)
            branch.sync_state_with_parent()
            print(f"[{name}] Receiving browser audio", flush=True)

        def disconnect_audio(_web, pad):
            item = audio_inputs.pop(pad.get_name(), None)
            if item:
                branch, sink = item
                branch.set_state(Gst.State.NULL)
                mixer.release_request_pad(sink)
                pipeline.remove(branch)

        web.connect("pad-added", connect_audio)
        web.connect("pad-removed", disconnect_audio)
    browser.connect("configure-web-view", autoplay)
    loop = GLib.MainLoop()
    error = []
    def fail(message):
        error.append(message)
        loop.quit()
        return False

    bus = pipeline.get_bus()
    bus.add_signal_watch()
    def message(_bus, msg):
        if msg.type == Gst.MessageType.EOS:
            loop.quit()
        elif msg.type == Gst.MessageType.LATENCY:
            pipeline.recalculate_latency()
        elif msg.type == Gst.MessageType.ERROR:
            exc, _ = msg.parse_error()
            detail = exc.message
            for address in endpoints:
                detail = detail.replace(address, "[destination]")
                key = urlsplit(address).path.rsplit("/", 1)[-1]
                if key:
                    detail = detail.replace(key, "[key]").replace(unquote(key), "[key]")
            fail(f"{name}: {msg.src.get_name()}: {detail}")
    bus.connect("message", message)
    def finish():
        # Drain both encoders so the muxer can finalise the file or RTMP output.
        for encoder in ("video_encoder", "audio_encoder"):
            pipeline.get_by_name(encoder).get_static_pad("sink").send_event(Gst.Event.new_eos())
        GLib.timeout_add_seconds(5, lambda: fail(f"{name}: output did not finish on time"))
        return False
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, finish)
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, finish)
    try:
        if pipeline.set_state(Gst.State.PLAYING) == Gst.StateChangeReturn.FAILURE:
            raise RuntimeError(f"{name}: pipeline failed to start")
        if not live:
            GLib.timeout_add_seconds(args.seconds, finish)
        print(f"[{name}] {url} at {width}x{height}, 30 fps", flush=True)
        reload_file = LEGACY_CONFIG.with_name("reload")
        reload_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        def reload_stamp():
            try:
                return reload_file.stat().st_mtime_ns
            except FileNotFoundError:
                return None

        stamp = reload_stamp()
        def update_page():
            nonlocal stamp
            latest = reload_stamp()
            if latest is not None and latest != stamp:
                stamp = latest
                print(f"[{name}] Reloading {url}", flush=True)
                web.emit("run-javascript", "window.location.reload()")
            else:
                # The director displays this button when WebKit gates its music.
                web.emit("run-javascript", "document.querySelector('.music-enable:not([hidden])')?.click()")
            return True
        GLib.timeout_add_seconds(2, update_page)
        loop.run()
    finally:
        pipeline.set_state(Gst.State.NULL)
        bus.remove_signal_watch()
    if error:
        raise RuntimeError(error[0])
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("setup", "check", "preview", "live"))
    parser.add_argument("layout", nargs="?", choices=("both", *PAGES), default="both")
    parser.add_argument("--height", type=int, choices=(720, 1080), default=1080,
                        help="short side of both views (default 1080)")
    parser.add_argument("--seconds", type=int, default=20, help="local preview duration (default 20)")
    args = parser.parse_args()
    if args.seconds < 1:
        parser.error("--seconds must be positive")
    if args.action == "setup":
        setup()
        return 0
    layouts = list(PAGES)
    if args.action in ("live", "check"):
        groups = read_destinations(args.layout)
        layouts = [view for view, urls in groups.items() if urls]
        if args.action == "check":
            print("Destination configuration valid.")
            return 0
    if args.layout == "both":
        return supervise(args, layouts)
    if os.environ.get("CHESS_AUDIO_SOURCE") == "wpe":
        return feed(args, None)
    with programme_audio(args.layout) as monitor:
        return feed(args, monitor)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, RuntimeError, OSError, KeyError, ImportError) as exc:
        sys.exit(str(exc))
