#!/usr/bin/python3
"""Update channel metadata from the chess director, independently of GStreamer."""
import argparse
import base64
import hashlib
import hmac
import json
import os
import secrets
import sys
import tempfile
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
STATE = Path(os.environ.get("CHESS_CONFIG_DIR", ROOT))
CONFIG = STATE / "chess-metadata.json"
PROGRAMME = os.environ.get("CHESS_DIRECTOR_BASE_URL", "http://127.0.0.1:3000").rstrip("/") + "/api/programme"
CALLBACK = "http://localhost:8765/callback"
TWITCH = "https://api.twitch.tv/helix"
YOUTUBE = "https://www.googleapis.com/youtube/v3/liveBroadcasts"
AUTH = {
    "twitch": ("https://id.twitch.tv/oauth2/authorize", "https://id.twitch.tv/oauth2/token",
               "channel:manage:broadcast"),
    "youtube": ("https://accounts.google.com/o/oauth2/v2/auth", "https://oauth2.googleapis.com/token",
                "https://www.googleapis.com/auth/youtube.force-ssl"),
}


def request(url, *, method="GET", headers=None, body=None, form=None):
    headers = dict(headers or {})
    data = None
    if form is not None:
        data = urlencode(form).encode()
    elif body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode()
    with urlopen(Request(url, data=data, headers=headers, method=method), timeout=10) as response:
        content = response.read()
    return json.loads(content) if content else {}


def render(snapshot):
    game = snapshot.get("game")
    state = snapshot.get("state")
    if snapshot.get("mode") != "REAL" or not game or snapshot.get("interrupted"):
        return None
    match = f"{game['white']['name']} vs {game['black']['name']}"
    label = game["label"]
    event = snapshot["eventName"]
    if state == "waiting":
        phase = "Waiting for first move"
        start = game.get("scheduledStart")
        if start:
            local = datetime.fromisoformat(start.replace("Z", "+00:00")).astimezone(ZoneInfo("Europe/London"))
            phase = f"Starts {local:%d %b %H:%M %Z}"
        previous = (snapshot.get("waiting") or {}).get("previous") or {}
        if previous.get("replay"):
            phase += f" · {previous['game']['label']} replay"
    elif state == "underway":
        phase = "LIVE"
    elif state == "finished":
        result = (snapshot.get("summary") or {}).get("result")
        if result not in ("1-0", "0-1", "1/2-1/2"):
            return None
        phase = f"{result} · Replay & analysis"
    else:
        return None
    title = f"{label} · {match} · {phase}"
    full = f"{title} · {event}"
    return (full if len(full) <= 100 else title[:100],
            f"{event} · {label} · {match} · {phase}")


PREFIX = "Chess broadcast status: "


def description(old, status):
    first, separator, rest = old.partition("\n")
    if first.startswith(PREFIX):
        return PREFIX + status + separator + rest
    return PREFIX + status + ("\n\n" + old if old else "")


def config():
    settings = json.loads(CONFIG.read_text())
    for name in AUTH:
        if name in settings and not isinstance(settings[name], dict):
            raise ValueError(f"Invalid {name} configuration.")
    return settings


def token_file(name):
    return STATE / f".chess-{name}-oauth.json"


def store_token(name, token, previous=None):
    if not token.get("refresh_token"):
        if not previous:
            raise ValueError("No refresh token returned. Authorize again with offline access.")
        token["refresh_token"] = previous
    token["expires_at"] = time.time() + token["expires_in"]
    path = token_file(name)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, prefix=".chess-oauth-", delete=False) as out:
        json.dump(token, out)
    os.replace(out.name, path)
    return token


def oauth_client(name, settings):
    fields = {"client_id": settings["clientId"]}
    if settings.get("clientSecret"):
        fields["client_secret"] = settings["clientSecret"]
    elif name == "youtube":
        raise ValueError("The YouTube web OAuth client requires clientSecret.")
    return fields


def authorize(name, settings):
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(48)
    auth_url, token_url, scope = AUTH[name]
    params = dict(client_id=settings["clientId"], redirect_uri=CALLBACK, response_type="code",
                  scope=scope, state=state)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    params.update(code_challenge=challenge, code_challenge_method="S256")
    exchange = dict(oauth_client(name, settings), redirect_uri=CALLBACK,
                    grant_type="authorization_code", code_verifier=verifier)
    if name == "youtube":
        params.update(access_type="offline", prompt="consent")

    class Callback(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            parts = urlsplit(self.path)
            query = parse_qs(parts.query)
            if parts.path != "/callback" or not hmac.compare_digest(query.get("state", [""])[0], state):
                self.send_error(400)
                return
            self.server.code = query.get("code", [""])[0]
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"Return to the terminal to see the authorization result.")

    with HTTPServer(("127.0.0.1", 8765), Callback) as server:
        server.code = None
        server.timeout = 2
        print("Open this link on the computer running the SSH tunnel:\n" + auth_url + "?" + urlencode(params), flush=True)
        deadline = time.monotonic() + 300
        while server.code is None and time.monotonic() < deadline:
            server.handle_request()
        if not server.code:
            raise ValueError("Authorization cancelled or expired.")
        exchange["code"] = server.code
    store_token(name, request(token_url, method="POST", form=exchange))
    print(f"Authorized {name}.")


def access_token(name, settings, refresh_now=False):
    token = json.loads(token_file(name).read_text())
    if refresh_now or token["expires_at"] <= time.time() + 90:
        refresh = token["refresh_token"]
        form = dict(oauth_client(name, settings),
                    grant_type="refresh_token", refresh_token=refresh)
        token = store_token(name, request(AUTH[name][1], method="POST", form=form), refresh)
    return token["access_token"]


def active_youtube_broadcast(access):
    params = {"part": "id", "broadcastStatus": "active", "broadcastType": "all", "maxResults": 2}
    page = request(YOUTUBE + "?" + urlencode(params), headers={"Authorization": "Bearer " + access})
    items = page["items"]
    if len(items) > 1 or page.get("nextPageToken"):
        return None, "Multiple active broadcasts; set broadcastId to select one, or wait for only one."
    if not items:
        return None, "Waiting for an active YouTube broadcast."
    return items[0]["id"], None


def sync(name, settings, metadata, access):
    title, status = metadata
    headers = {"Authorization": "Bearer " + access}
    if name == "twitch":
        headers["Client-Id"] = settings["clientId"]
        user = request(TWITCH + "/users", headers=headers)["data"][0]
        url = TWITCH + "/channels?" + urlencode({"broadcaster_id": user["id"]})
        current = request(url, headers=headers)["data"][0]
        if current["title"] == title and current["game_name"] == "Chess":
            return
        chess = request(TWITCH + "/games?name=Chess", headers=headers)["data"][0]
        request(url, method="PATCH", headers=headers, body={"title": title, "game_id": chess["id"]})
    else:
        broadcast = settings["broadcastId"]
        result = request(YOUTUBE + "?" + urlencode({"part": "snippet,status", "id": broadcast}), headers=headers)
        if not result["items"]:
            raise ValueError("YouTube broadcast ID was not found.")
        item = result["items"][0]
        if item["status"]["lifeCycleStatus"] in ("complete", "revoked"):
            raise ValueError("YouTube event has ended. Configure the next scheduled event.")
        snippet = item["snippet"]
        desc = description(snippet.get("description", ""), status)
        if title == snippet["title"] and desc == snippet.get("description"):
            return
        if len(desc.encode()) > 5000:
            raise ValueError("YouTube description is too long to preserve all existing text.")
        body = {"id": broadcast, "snippet": {"scheduledStartTime": snippet["scheduledStartTime"],
                "title": title, "description": desc}}
        if "scheduledEndTime" in snippet:
            body["snippet"]["scheduledEndTime"] = snippet["scheduledEndTime"]
        request(YOUTUBE + "?part=snippet", method="PUT", headers=headers, body=body)


def watch(settings):
    providers = [name for name in AUTH if settings.get(name, {}).get("enabled")]
    if not providers:
        raise ValueError("Enable at least one provider in chess-metadata.json.")
    last, retry, failures = {}, {}, {}
    discover_at = 0
    discovery_notice = None
    validate_at = 0
    refresh_needed = set()
    while True:
        try:
            snapshot = request(PROGRAMME)
            metadata = render(snapshot)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            print(f"Director unavailable ({type(exc).__name__}).", file=sys.stderr, flush=True)
            metadata = None
        for name in providers:
            provider = settings[name]
            due = name == "twitch" and time.monotonic() >= validate_at
            eligible = metadata and (not provider.get("gameId") or provider["gameId"] == snapshot["game"]["id"])
            auto = name == "youtube" and not provider.get("broadcastId")
            # Recheck the active event even when the chess title has not changed.
            target = provider.get("broadcastId")
            previous_target, previous_metadata = last.get(name, (None, None))
            changed = metadata != previous_metadata or target != previous_target and not auto
            discovery_due = auto and time.monotonic() >= discover_at
            if not due and not (eligible and (changed or discovery_due)):
                continue
            if time.monotonic() < retry.get(name, 0):
                continue
            try:
                access = access_token(name, provider, name in refresh_needed)
                refresh_needed.discard(name)
                if due:
                    request("https://id.twitch.tv/oauth2/validate", headers={"Authorization": "OAuth " + access})
                    validate_at = time.monotonic() + 3500
                if not eligible:
                    continue
                if auto:
                    target, notice = active_youtube_broadcast(access)
                    discover_at = time.monotonic() + 60
                    if notice != discovery_notice and notice:
                        print(f"youtube: {notice}", flush=True)
                    discovery_notice = notice
                    if target is None:
                        last[name] = (None, metadata)
                        continue
                    provider = dict(provider, broadcastId=target)
                if last.get(name) == (target, metadata):
                    continue
                sync(name, provider, metadata, access)
                last[name] = (target, metadata)
                failures[name] = 0
                print(f"{name}: {metadata[0]}", flush=True)
            except (OSError, ValueError, KeyError, IndexError, TypeError) as exc:
                if isinstance(exc, HTTPError) and exc.code == 401:
                    refresh_needed.add(name)
                failures[name] = min(6, failures.get(name, 0) + 1)
                delay = min(600, 10 * 2 ** failures[name])
                retry[name] = time.monotonic() + delay
                reason = f"HTTP {exc.code}" if isinstance(exc, HTTPError) else str(exc)
                print(f"{name}: {reason}; retry in {delay}s", file=sys.stderr, flush=True)
        time.sleep(10)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("preview")
    sub.add_parser("watch")
    sub.add_parser("authorize").add_argument("provider", choices=AUTH)
    args = parser.parse_args()
    if args.command == "preview":
        data = render(request(PROGRAMME))
        if data:
            print("Twitch / YouTube title:", data[0], "\nYouTube description first line:", PREFIX + data[1])
        else:
            print("No public update for the current programme state.")
    elif args.command == "authorize":
        authorize(args.provider, config()[args.provider])
    else:
        watch(config())


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError) as error:
        sys.exit(str(error))
