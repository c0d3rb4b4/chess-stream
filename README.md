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

The broadcaster container runs the Debian WPE/GStreamer renderer and software x264
encoder for each layout, plus one metadata watcher. The director stays in its
existing container. Neither the Mac screen nor its speakers are captured.
Docker's default namespace restrictions prevent WPE's nested browser sandbox
from starting. The media worker disables that inner sandbox and uses Docker's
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
