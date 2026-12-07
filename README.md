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
