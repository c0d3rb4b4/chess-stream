#!/bin/bash
# Exercise adoption of an existing SSH-launched relative script and detached workers.
set -eu
tmp=$(mktemp -d)
export HOME="$tmp/home"
mkdir -p "$HOME" "$tmp/app"
cp chessctl analysis_control.py analysis_maintenance.py capture_telemetry.py "$tmp/app/"
cd "$tmp/app"
cat > chess-metadata.py <<'PY'
import time
time.sleep(120)
PY
cp /usr/bin/nc ffmpeg
cat > chess-mac.py <<'PY'
from pathlib import Path
import signal, subprocess, sys, time
Path("args").write_text(" ".join(sys.argv[1:]))
while not Path("allow-parent").exists():
    time.sleep(.05)
helper = subprocess.Popen(["./chess-capture"])
signal.signal(signal.SIGUSR1, lambda *_: helper.send_signal(signal.SIGUSR1))
while not Path("helper-ready").exists():
    time.sleep(.05)
# A live publisher opens its RTMP socket after it receives the first media.
publisher = subprocess.Popen(["./ffmpeg", "127.0.0.1", Path("port").read_text()], stdin=subprocess.PIPE)
try:
    helper.wait()
finally:
    helper.terminate()
    publisher.terminate()
    publisher.wait()
PY
# Match the real helper process name and hold its signal setup independently.
cc -x c -o chess-capture - <<'C'
#include <fcntl.h>
#include <signal.h>
#include <unistd.h>
static volatile sig_atomic_t refreshed;
static void reload(int sig) { refreshed = 1; }
int main(void) {
    close(creat("helper-starting", 0600));
    while (access("allow-helper", F_OK) != 0) usleep(10000);
    signal(SIGUSR1, reload);
    close(creat("helper-ready", 0600));
    while (!refreshed) usleep(10000);
    close(creat("refreshed", 0600));
    return 0;
}
C
python3 -u chess-metadata.py watch &
meta=$!
python3 -c 'from http.server import ThreadingHTTPServer,BaseHTTPRequestHandler
from pathlib import Path
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"{}")
s=ThreadingHTTPServer(("127.0.0.1",0), Handler)
Path("port").write_text(str(s.server_port))
s.serve_forever()' &
server=$!
trap './chessctl stop streamer || true; kill "$meta" "$server" 2>/dev/null || true; rm -rf "$tmp"' EXIT
while [ ! -s port ]; do sleep .1; done
export CHESS_DIRECTOR_BASE_URL=http://127.0.0.1:$(cat port)
./chessctl start metadata | grep "already running (PID $meta)"
./chessctl quality --fps 60 --wide-kbps 6000 --vertical-kbps 6800 --cbr
./chessctl start streamer
grep -F -- '--fps 60 --wide-kbps 6000 --vertical-kbps 6800 --cbr' args
./chessctl reload &
reload_pid=$!
sleep 1
kill -0 "$reload_pid"
touch allow-parent
for _ in {1..100}; do [ -f helper-starting ] && break; sleep .05; done
test -f helper-starting
sleep 1
kill -0 "$reload_pid"
touch allow-helper
wait "$reload_pid"
for _ in {1..100}; do [ -f refreshed ] && break; sleep .05; done
test -f refreshed
./chessctl stop streamer
./chessctl stop metadata
