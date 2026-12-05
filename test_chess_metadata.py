import importlib.util
import tempfile
import json
import unittest
from pathlib import Path
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("metadata", Path(__file__).with_name("chess-metadata.py"))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def snapshot(state="underway", **extra):
    return {"mode": "REAL", "state": state, "eventName": "World Championship",
            "game": {"id": "game-10", "label": "Game 10", "white": {"name": "Gukesh"},
                     "black": {"name": "Sindarov"}, "scheduledStart": "2026-12-06T14:00:00Z"}, **extra}


class MetadataTests(unittest.TestCase):
    def test_transitions(self):
        waiting = snapshot("waiting", waiting={"previous": {"game": {"label": "Game 9"}, "replay": {"ply": 1}}})
        title, _ = m.render(waiting)
        for text in ("Game 10", "14:00 GMT", "Game 9 replay"):
            self.assertIn(text, title)
        self.assertIn("LIVE", m.render(snapshot())[0])
        self.assertIn("1/2-1/2", m.render(snapshot("finished", summary={"result": "1/2-1/2"}))[0])
        for event in [snapshot("finished"), snapshot(mode="DEMO"), snapshot(interrupted=True),
                      *(snapshot(state) for state in ["pending", "hold", "unselected", "unavailable", "buffering"])]:
            self.assertIsNone(m.render(event))

    def test_youtube_preserves_user_text_and_schedule(self):
        original = "Stream credits\nhttps://example.com"
        item = {"snippet": {"description": original, "title": "Scheduled", "scheduledStartTime": "2026-12-06T14:00:00Z",
                            "scheduledEndTime": "2026-12-06T21:00:00Z"}, "status": {"lifeCycleStatus": "live"}}
        metadata = m.render(snapshot())
        with patch.object(m, "request", side_effect=[{"items": [item]}, {}]) as api:
            m.sync("youtube", {"broadcastId": "event"}, metadata, "access")
            body = api.call_args.kwargs["body"]
            self.assertEqual(body["id"], "event")
            self.assertEqual(body["snippet"]["scheduledEndTime"], item["snippet"]["scheduledEndTime"])
            updated = body["snippet"]["description"]
            self.assertEqual(updated, m.PREFIX + metadata[1] + "\n\n" + original)
            self.assertEqual(m.description(updated, "Result"), m.PREFIX + "Result\n\n" + original)
        item["snippet"].update(body["snippet"])
        with patch.object(m, "request", return_value={"items": [item]}) as api:
            m.sync("youtube", {"broadcastId": "event"}, metadata, "access")
            self.assertEqual(api.call_count, 1)

    def test_twitch_sets_only_title_and_chess_category(self):
        with patch.object(m, "request", side_effect=[
            {"data": [{"id": "42"}]}, {"data": [{"title": "Old", "game_name": "Other"}]},
            {"data": [{"id": "chess"}]}, {}
        ]) as api:
            m.sync("twitch", {"clientId": "client"}, ("New", "Status"), "access")
            self.assertEqual(api.call_args.args[0], m.TWITCH + "/channels?broadcaster_id=42")
            self.assertEqual(api.call_args.kwargs["method"], "PATCH")
            self.assertEqual(api.call_args.kwargs["body"], {"title": "New", "game_id": "chess"})

    def test_refresh_keeps_or_rotates_refresh_token(self):
        for name in ("twitch", "youtube"):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as temp, patch.object(m, "ROOT", Path(temp)):
                m.store_token(name, {"access_token": "expired", "expires_in": 0, "refresh_token": "original"})
                response = {"access_token": "next", "expires_in": 3600}
                if name == "twitch":
                    response["refresh_token"] = "rotated"
                with patch.object(m, "request", return_value=response) as api:
                    self.assertEqual(m.access_token(name, {"clientId": "id", "clientSecret": "secret"}), "next")
                    self.assertEqual(api.call_args.kwargs["form"]["refresh_token"], "original")
                    file = m.token_file(name)
                    self.assertEqual(file.stat().st_mode & 0o777, 0o600)
                    self.assertEqual(json.loads(file.read_text())["refresh_token"], "rotated" if name == "twitch" else "original")

    def test_worker_skips_wrong_event_and_deduplicates(self):
        events = [snapshot("waiting"), snapshot(), snapshot(), snapshot(mode="DEMO"),
                  snapshot("finished", summary={"result": "1-0"}), snapshot(game=dict(snapshot()["game"], id="other"))]
        with patch.object(m, "request", side_effect=events), patch.object(m, "access_token", return_value="access"), \
                patch.object(m, "sync") as sync, patch.object(m.time, "sleep", side_effect=[None]*5 + [KeyboardInterrupt]):
            with self.assertRaises(KeyboardInterrupt):
                m.watch({"youtube": {"enabled": True, "gameId": "game-10"}})
            self.assertEqual(sync.call_count, 3)


if __name__ == "__main__":
    unittest.main()
