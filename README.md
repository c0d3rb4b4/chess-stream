# Chess stream

Run the chess director in Docker and the macOS broadcaster in a logged-in Mac desktop session. The broadcaster opens one WebKit window per layout, captures the window video through ScreenCaptureKit and takes stereo audio directly from the programme’s Web Audio output, encodes H.264 and AAC, and uses FFmpeg to publish.

## Start the director

With Docker running on your Mac, clone both repositories into the same parent directory.

```sh
git clone https://github.com/c0d3rb4b4/championship-chess-director.git
git clone https://github.com/c0d3rb4b4/chess-stream.git
cd championship-chess-director
docker compose up --build -d
open http://127.0.0.1:3000/operator
```

Select the game in the operator. The broadcaster reads the landscape page at `/programme` and the portrait page at `/programmevertical`.

## Preview on macOS

Use macOS 13 or later with Xcode Command Line Tools, Python 3.9+ and FFmpeg on your PATH. To install the command line tools, run `xcode-select --install`. With Homebrew, install FFmpeg using `brew install ffmpeg`.

```sh
cd ../chess-stream
python3 chess-mac.py preview --seconds 30
```

The first run compiles the Swift helper. When macOS prompts, allow screen and system audio recording in System Settings → Privacy & Security, then restart the terminal application if prompted. Keep the Mac awake and logged in. Play the two timestamped MKV files in this directory to check picture, sound and sync before publishing. The capture windows play music into the recording while keeping the Mac speakers quiet. Speaker volume and mute can be set independently. Preview requires no stream keys.

## Go live

On first setup, copy the template and open it for editing.

```sh
install -m 600 chess-stream.example.json chess-stream.json
open -e chess-stream.json
```

Keep only the destinations you intend to use, enter each stream key, and remove optional backup URLs you do not need. Use the matching horizontal and vertical keys from your streaming platform.

```sh
python3 chess-mac.py live
```

Use `--layout wide` or `--layout vertical` for a single output layout. Ctrl-C stops the broadcaster. To reload the programme windows after a director update, run the reload command printed at startup from another terminal.

The Linux launcher is `chess-stream.py`. For automatic platform titles and descriptions see [METADATA.md](METADATA.md).

## Two-container broadcast on the director network

The broadcaster container runs Chromium on a private Xvfb display per layout, with FFmpeg software x264
encoding and isolated PulseAudio outputs, plus one metadata watcher. The director stays in its
existing container. Neither the Mac screen nor its speakers are captured.
Chromium runs with its inner sandbox disabled inside Docker's
non-root container isolation. Only use this with your trusted director pages;
media and metadata share the container user and its mounted credentials.
Colima and the Mac must stay running. Detached Compose services survive an SSH
disconnect; `restart: unless-stopped` restarts the broadcaster when Docker starts.

In the Mac checkout, discover the director's network and build the native image.
The build user matches your Mac UID so private bind-mounted credentials remain
readable and refreshed OAuth tokens can be atomically replaced.

```sh
cd ~/chess-stream
export STREAM_UID=$(id -u)
export DIRECTOR_NETWORK=$(docker inspect chess-director --format '{{range $k, $v := .NetworkSettings.Networks}}{{println $k}}{{end}}' | head -1)
mkdir -p recordings
install -d -m 700 container-settings
docker-compose build
docker-compose run --rm broadcaster preview both --height 1080 --seconds 30
```

Inspect both files in `recordings/` for smooth transitions and music. Preview
does not publish or update metadata. If both encodes put too much load on the
VM, repeat at `--height 720`. For 720p live, set the service command to
`["live", "--height", "720"]`. Preview can compete for CPU with an on-air encoder.

For cutover, stop the native video publisher with Ctrl-C in its terminal.
Stop the native metadata watcher (if started using the saved PID) and copy
its latest settings and tokens. Keep this private directory for future starts;
the container updates tokens there. Do not copy older tokens over them.

```sh
kill "$(cat "$HOME/chess-metadata.pid")"
install -d -m 700 container-settings
install -m 600 chess-stream.json chess-metadata.json .chess-twitch-oauth.json .chess-youtube-oauth.json container-settings/
docker-compose up -d
docker-compose logs -f --tail=40 broadcaster
```

Only enabled providers need their token file. Ctrl-C exits the **log viewer**.
Use `docker-compose stop broadcaster` to stop both workers. To return to native
capture, stop the container first and copy its newest OAuth files back to the
checkout before restarting the Mac watcher. Host port 3100 remains available
for the operator; inside the shared network both workers use `director:3000`.
For a non-default director network, keep DIRECTOR_NETWORK exported for later
Compose commands or set it and STREAM_UID in the checkout's Compose .env file.

## Control the native broadcast from SSH

Keep the two checkouts side by side. Run `./chessctl status` from chess-stream
for Docker container state, director API readiness, and native worker PIDs. It
recognises the existing Python live/watch processes for this checkout, including
those launched with nohup. Publisher status describes the local process; use
the platform dashboards for ingest health.

```sh
./chessctl start all
./chessctl stop metadata
./chessctl start metadata
./chessctl restart streamer
./chessctl update web
./chessctl reload
```

Start, stop, restart and update take `web`, `streamer`, `metadata`, or `all`.
Starting the streamer publishes to the configured destinations. Update pulls
the current tracking branch with --ff-only, then restarts the selected running
services. Streamer and metadata share a checkout; update all to apply new code
to both workers. Updating web rebuilds the director and reloads both programme
pages once the API is ready. The helper uses compose.chess-3100.yaml if present.
It defaults to http://127.0.0.1:3100 and the sibling championship-chess-director
checkout. Override CHESS_DIRECTOR_BASE_URL or CHESS_DIRECTOR_DIR if needed.
Native workers started by the helper survive SSH disconnects. Logs are in
~/chess-live.log and ~/chess-metadata.log.

From Windows PowerShell, forward a PC-local port to the director on the Mac:

```powershell
ssh -N -T -o ExitOnForwardFailure=yes -L 127.0.0.1:3100:127.0.0.1:3100 lalitsharma@192.168.68.78
```

Open http://127.0.0.1:3100/operator on the PC. Close the tunnel when finished.

### Open the broadcast control page

Run these commands from the Mac account that owns the director and broadcaster.

```sh
cd ~/chess-stream
./chessctl ctlweb start
./chessctl ctlweb status
./chessctl ctlweb restart
./chessctl ctlweb stop
```

`./chessctl serve` is a shortcut for `./chessctl ctlweb start`. The dashboard returns the prompt once it is listening and stays running after you close the terminal. It runs independently of the three broadcast services. Start it again after a Mac reboot. Open [Broadcast control](http://127.0.0.1:8766/) on the Mac. To use another local port, add `--port` to the start command.

- **Services** polls the Mac about every three seconds. The web row shows Docker state and director API readiness. The worker rows show local process state and PID. Use a row to start, stop, restart or update one service, or **Manage all** for the whole stack. Starting the streamer publishes to your configured destinations.
- **Latest command** shows the current operation and its result. The page accepts one command at a time and keeps polling while it runs. Refreshing or closing the browser lets the command continue on the Mac. On the Mac, read the underlying output in `~/Library/Application Support/chess-stream/ctlweb.log`.
- **Capture quality** saves frame rate, landscape and portrait bitrates, and constant bitrate mode. Restart the streamer to apply those settings to a running broadcast.
- **Programme controls** reloads the streamer's pages or records a timed preview. Both preview files are written to the Mac checkout. Preview and live capture share encoder capacity.

### Open the operator and dashboard on your home LAN

Both services listen on the Mac's loopback address by default. Use the bundled Caddy configuration to give them LAN addresses while retaining their local ports. Run this from the Mac checkout after installing Caddy with `brew install caddy`.

```sh
curl -fsS -o /dev/null http://127.0.0.1:3100/api/programme
curl -fsS -o /dev/null http://127.0.0.1:8766/api/status
CHESS_LAN_IP=192.168.68.78 caddy start --config docs/Caddyfile.lan --adapter caddyfile
```

Use the Mac's current LAN IP in place of `192.168.68.78`. If either curl fails, start the corresponding service on the Mac first. Start the director with `./chessctl start web` and the dashboard with `./chessctl ctlweb start`. The sample expects the director's existing local port 3100.

On another device on the same network, open [Operator](http://192.168.68.78:3140/operator) or [Broadcast control](http://192.168.68.78:8770/). These HTTP listeners are for a trusted LAN. Anyone on that LAN who can reach the ports can operate the broadcast. Leave them off your router's port-forwarding rules.

Stop just the LAN proxy with `caddy stop --address 127.0.0.1:2029`.

The proxy accepts browser writes only from the matching LAN origin before forwarding them with the local Host and Origin expected by each backend. The director's clipboard button can require a secure browser context. If it is unavailable, copy the URL from the address bar.

### Reach the Mac's web services from outside the LAN

Keep the dashboard bound to loopback and put it behind a private or authenticated reverse proxy. Give each service its own hostname or HTTPS port so its root-level assets and API paths work. Allow only broadcast operators to reach the control dashboard.

- **ZeroTier and Caddy.** Join the Mac and viewers to your existing private ZeroTier network. Bind Caddy's listeners to the Mac's ZeroTier IP. Proxy a dedicated HTTPS name to `http://127.0.0.1:8766` for the dashboard, and another to the director's local port (3100 in this setup). Configure DNS and TLS on the proxy. [ZeroTier setup](https://docs.zerotier.com/start/) · [Caddy reverse proxy](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy)
- **Tailscale Serve.** For devices signed into the same tailnet, use private HTTPS listeners for the two local services. Give the dashboard a separate HTTPS port, for example `tailscale serve --bg --https=8443 http://127.0.0.1:8766`, and use access rules to restrict that port to operators. [Tailscale Serve](https://tailscale.com/docs/reference/tailscale-cli/serve)
- **Cloudflare Tunnel with Access.** For browser-only access, protect a dedicated dashboard hostname with an Access policy limited to your operators, then route it to the Mac's loopback service. Enable origin token validation for the route. [Cloudflare Access](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/self-hosted-public-app/)

Use the dashboard's browser origin exactly as shown by the proxy, including the port when it differs from 443.

```sh
./chessctl ctlweb restart --origin https://control.example.com
```

The director's `/programme` and `/programmevertical` viewer routes are separate from its `/operator` controls. The current director expects HTTP same-origin requests for operator writes. Verify those controls separately before relying on an HTTPS proxy for the director. Leave the proxy's streaming responses unbuffered for the programme's event stream.

### Test native video quality

The default uses the existing 30 fps capture limit and 6000 kbps average per
layout. Save settings for subsequent helper previews and starts:

```sh
./chessctl quality --fps 60 --wide-kbps 6000 --vertical-kbps 6800 --cbr
./chessctl preview --seconds 60
```

The wide encode is shared by all wide destinations, including Twitch. Set
its bitrate within the limits of all those destinations. Each destination
adds its own video and audio bitrate to the Mac's upload requirement.
At 60 fps, capture requests up to 60 fresh frames per second and the hardware
encoder writes a fixed timeline, repeating the latest frame while the page
is idle. Preview prints the measured rate and checks the expected frame count.
CBR requests hardware constant bitrate; hardware/OS support and real-time
dual-layout throughput require a test on the target Mac. The independent
30 fps mode continues to encode changed frames. Use `./chessctl restart streamer`
to apply the saved settings on air. Run previews between broadcasts to avoid
competing with the live encoders. To restore the original profile:

```sh
./chessctl quality --fps 30 --wide-kbps 6000 --vertical-kbps 6000
```

### Read-only native analysis diagnostics

With a compatible director, `./chessctl analysis status` reports its cached shadow connection, engine state, actual segment depth and stored event cursor. Broadcast Control polls the same report independently of service actions. An older director reports the interface as unsupported.

Run `./chessctl analysis doctor` for an explicit check. It identifies the host platform, reads the configured director and asks the **director runtime** to authenticate to its installed deep-worker routes. It checks whether those routes identify the same worker boot. The command exits nonzero when a configured path cannot be verified or no installation exists. It does not start a search, acquire a lease, install services, issue SSH commands or change stream state. A pass does not establish which physical interface carried traffic or whether the Mac can sustain its broadcast load.

The [streamer analysis progress record](docs/ANALYSIS_CLUSTER_PROGRESS.md) describes required versions and outstanding installation work.

### Rehearsing local Stockfish ownership

`./chessctl analysis owner` reads the current local owner, any pending target and the revision. On an explicitly rehearsal-configured director, `./chessctl analysis transfer native --expected-revision N` reserves native ownership after proving the worker is parked. A separately enabled director demand coordinator can then arm it for shadow computation. Local programme scoring is unavailable in this rehearsal stage. Use `legacy` to reverse the transfer or `none` to release both allocations. Read the revision before each command. A timeout is ambiguous. Read the owner again before retrying.

These commands contact only the configured director. They do not acquire a worker lease, use SSH, install services or take a stream-control lock. An older director reports unsupported. [Director protocol and recovery](https://github.com/c0d3rb4b4/championship-chess-director/blob/feat/native-analysis-worker/docs/ANALYSIS_LOCAL_QUEUE.md).
