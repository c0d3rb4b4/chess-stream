#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/../.."
build=$(mktemp -d)
trap 'rm -rf "$build"' EXIT

# Compile the production entry point against the installed macOS SDK as well.
swiftc -swift-version 5 -target "$(uname -m)-apple-macosx13.0" mac/main.swift mac/ProgrammeAudio.swift mac/CaptureTelemetry.swift -o "$build/chess-capture"
swiftc -swift-version 5 -target "$(uname -m)-apple-macosx13.0" test/mac-audio/main.swift mac/ProgrammeAudio.swift mac/CaptureTelemetry.swift -o "$build/check-audio"
CHESS_TELEMETRY_DIRECTORY="$build" CHESS_TELEMETRY_PARENT="$$" \
    "$build/check-audio" "$PWD/mac/programme-audio.js" "$build/capture.m4a"
python3 - "$build/fixture.json" "$$" <<'PYTHON'
import json
import sys
with open(sys.argv[1]) as report:
    sample = json.load(report)
assert sample["version"] == 1
assert sample["parentPid"] == int(sys.argv[2])
assert sample["counts"]["audioBlocks"] > 0
assert sample["counts"]["audioInputFrames"] > 0
assert sample["counts"].get("audioEncodeFailures", 0) == 0
PYTHON
afconvert -f WAVE -d LEI16 "$build/capture.m4a" "$build/capture.wav"
python3 - "$build/capture.wav" <<'PY'
import array
import math
import sys
import wave

with wave.open(sys.argv[1]) as audio:
    assert (audio.getnchannels(), audio.getsampwidth(), audio.getframerate()) == (2, 2, 48000)
    samples = array.array("h", audio.readframes(audio.getnframes()))

# Check a known 997 Hz tone followed by silence, in each channel of the encoded audio.
for channel in range(2):
    signal = samples[channel::2]
    chunks = [signal[i:i + 4800] for i in range(0, len(signal) - 4799, 4800)]
    rms = [math.sqrt(sum(s * s for s in chunk) / len(chunk)) for chunk in chunks]
    active = [i for i, value in enumerate(rms) if value > 1500]
    assert len(active) >= 6, f"Channel {channel} missing test tone (peak RMS {max(rms, default=0):.0f})"
    chunk = chunks[active[len(active) // 2]]
    crossings = sum(x <= 0 < y for x, y in zip(chunk, chunk[1:]))
    assert 96 <= crossings <= 103, f"Channel {channel} unexpected tone: {crossings * 10} Hz"
    assert sum(value < 30 for value in rms[active[-1] + 1:]) >= 5, "Missing silence after tone"
print("WebKit → PCM → stereo AAC verified with tone and silence")
PY
