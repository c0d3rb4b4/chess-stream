"""Read only current, versioned metrics from the identified publisher process."""
import json
import time

LAYOUTS = ("wide", "vertical")
COUNTERS = (
    "captureFrames", "idleFrames", "videoFrames", "videoBackpressureFrames", "videoEncodeFailures",
    "segments", "pipeFailures", "audioInputFrames", "audioBufferDroppedFrames", "audioClockSkippedBlocks",
    "audioBackpressureBlocks", "audioSilenceFrames", "audioEncodeFailures", "audioBlocks",
)


def number(value, limit=2**53 - 1):
    return type(value) is int and 0 <= value <= limit


def sample(directory, parent_pid, now_ms=None):
    now_ms = int(time.time() * 1000) if now_ms is None else now_ms
    report = {"version": 1, "layouts": {}}
    if not parent_pid:
        return report
    for layout in LAYOUTS:
        try:
            with (directory / (layout + ".json")).open("rb") as source:
                data = source.read(4097)
            if len(data) > 4096:
                continue
            value = json.loads(data)
            if (not isinstance(value, dict) or type(value.get("version")) is not int or value["version"] != 1
                    or not number(value.get("parentPid")) or value["parentPid"] != parent_pid
                    or value.get("layout") != layout or not number(value.get("capturePid")) or value["capturePid"] < 1
                    or not number(value.get("sampledAtMs")) or not -1000 <= now_ms - value["sampledAtMs"] <= 6000
                    or not isinstance(value.get("counts"), dict)):
                continue
            row = {"ageMs": max(0, now_ms - value["sampledAtMs"]), "capturePid": value["capturePid"]}
            for field in ("pipeWritingMs", "longestPipeWriteMs", "outputClockLagMs"):
                if number(value.get(field)):
                    row[field] = value[field]
            row["counts"] = {key: value["counts"].get(key, 0) for key in COUNTERS
                             if number(value["counts"].get(key, 0))}
            report["layouts"][layout] = row
        except (OSError, UnicodeError, ValueError, RecursionError):
            continue
    return report
