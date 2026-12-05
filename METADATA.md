# Stream titles and descriptions

The metadata worker runs separately from GStreamer. Start it before a game to set the upcoming title and leave it running through the first move and the result. It polls the director's local /api/programme snapshot every ten seconds. Demo, hold, buffering, unavailable and interrupted snapshots are skipped. Waiting titles use UK local time and mention a previous game when its replay is on screen. The finished title uses the director's published result.

## Preview

Run this inside the checkout on streamserver. It prints the proposed title and the generated line of the YouTube description without using any platform credentials.

```sh
./chess-metadata.py preview
```

## One-time account setup

1. Copy the example on your first install with `install -m 600 chess-metadata.example.json chess-metadata.json`. Enable the providers you use. The local settings and token files are ignored by Git.
2. For Twitch, register a confidential application in the [Twitch Developer Console](https://dev.twitch.tv/console/apps). Register the exact redirect URL `http://localhost:8765/callback`. Copy the client ID and client secret into the local Twitch settings. Sign in as the broadcaster during authorization. The worker updates the title and Chess category, leaving tags alone.
3. For YouTube, enable YouTube Data API v3 in [Google Cloud Console](https://console.cloud.google.com/apis/library/youtube.googleapis.com), configure the OAuth consent screen, add your Google account as a test user if the app is in testing, and create an OAuth client of type **Web application**. Add the same exact redirect URI. Enter the client ID and secret under YouTube. A Google external OAuth app in testing may require reauthorization after seven days.
4. Set YouTube's `broadcastId` to the video ID in the scheduled event's watch URL (the value after `v=`). Use the shared event ID for YouTube's paired horizontal and vertical feeds. Set `gameId` to the director's catalogue ID, e.g. `game-10`. This prevents an operator changing games from renaming the wrong scheduled event. Update both IDs and restart the worker for the next event. Twitch can also take an optional `gameId`.
5. From PowerShell on the computer where you will sign in, open a tunnel to the VM.

```powershell
ssh -L 8765:127.0.0.1:8765 lalit@192.168.68.23
```

In that SSH session, run each authorization separately. Open the printed link in your PC browser and finish signing in before running the next command. The token stays on the VM.

```sh
cd ~/chess-stream
./chess-metadata.py authorize twitch
```

```sh
./chess-metadata.py authorize youtube
```

## Start and stop publishing

Start one worker for both layouts and all ingest destinations. Run as your regular streaming user.

```sh
systemd-run --user --unit=chess-metadata --collect \
  --property=Restart=on-failure --property=RestartSec=10s \
  "$HOME/chess-stream/chess-metadata.py" watch
journalctl --user -u chess-metadata -f
```

Use `systemctl --user stop chess-metadata` to stop publishing metadata. Start the transient unit again after a reboot. Restart it after changing its configuration. The video broadcast has its own service and can continue independently.

The worker reads existing metadata before writing. It maintains the first description line beginning with `Chess broadcast status: ` and preserves the description below it. A completed YouTube event stays untouched. Updates are deduplicated by platform, and failed requests are retried with backoff against the latest eligible state.
