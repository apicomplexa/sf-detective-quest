"""Rehearse the included demo scenario through its WSGI interface."""
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import tomllib
import unittest

import quest


class FullGame(unittest.TestCase):
    def test_all_stations_and_both_outcomes(self):
        puzzles = tomllib.loads((quest.ROOT / "config/puzzles.toml").read_text())["puzzles"]
        board = tomllib.loads((quest.ROOT / "config/board.toml").read_text())
        self.assertEqual(len(puzzles), 2)
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "game.sqlite3"
            env = dict(os.environ, QUEST_DB=str(db_path))
            for team in ("alpha", "beta"):
                subprocess.run([sys.executable, str(quest.ROOT / "quest.py"), "add-team", team],
                               check=True, env=env)
            app = quest.create_app(db_path)
            def request(path, data=None, cookie=""):
                raw = json.dumps(data).encode() if data is not None else b""
                environ = {"REQUEST_METHOD": "POST" if data is not None else "GET",
                           "PATH_INFO": path, "CONTENT_LENGTH": str(len(raw)),
                           "CONTENT_TYPE": "application/json", "wsgi.input": io.BytesIO(raw),
                           "HTTP_COOKIE": cookie}
                reply = {}
                def start(status, headers):
                    reply.update(status=status, headers=dict(headers))
                body = b"".join(app(environ, start))
                self.assertEqual(reply["status"].split()[0], "200", (path, body[:100]))
                if reply["headers"]["Content-Type"].startswith("application/json"):
                    body = json.loads(body)
                return reply["headers"], body

            cookie = lambda: request("/")[0]["Set-Cookie"].split(";")[0]
            good, bad = cookie(), cookie()
            expected = set()
            for puzzle in puzzles:
                path = "/api/q/" + puzzle["id"]
                _, html = request("/q/" + puzzle["id"])
                self.assertIn(b"<form", html)
                _, public = request(path, cookie=good)
                self.assertFalse(public["submitted"])
                self.assertFalse({"correct", "incorrect", "answers"} & public.keys())
                for browser, answer, outcome in ((good, puzzle["answers"][0], "correct"),
                                                  (bad, "ошибочный ответ", "incorrect")):
                    _, ack = request(path, {"team": "alpha", "answer": answer}, browser)
                    self.assertEqual(ack, {"submitted": True})
                    expected.add(puzzle[outcome])
                    _, snapshot = request("/api/board", {"team":"alpha"}, browser)
                    self.assertEqual({c["id"] for c in snapshot["clues"]}, expected)
                self.assertTrue(request(path, cookie=good)[1]["submitted"])
                request(path, {"team": "beta", "answer": "попытка сменить команду"}, good)
            self.assertEqual(expected, set(board["clues"]))
            # A fresh application instance uses the same durable state after restart.
            app = quest.create_app(db_path)
            _, isolated = request("/api/board", {"team":"beta"}, bad)
            self.assertEqual(len(isolated["suspects"]), 2)
            self.assertEqual(isolated["clues"], [])
            _, result = request("/api/board", {"team":"alpha"}, good)
            revealed = {c["id"]: c for c in result["clues"]}
            self.assertEqual(set(revealed), expected)
            for clue_id, clue in revealed.items():
                self.assertEqual(clue["suspect_ids"], board["clues"][clue_id]["suspect_ids"])
            with sqlite3.connect(db_path) as db:
                self.assertEqual(db.execute("SELECT COUNT(*), SUM(correct) FROM attempts").fetchone(), (4, 2))
            export = subprocess.check_output([sys.executable, str(quest.ROOT / "quest.py"), "export"], env=env)
            self.assertEqual(len(export.splitlines()), 5)
