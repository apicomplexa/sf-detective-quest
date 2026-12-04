import io
import json
import tempfile
import threading
import unittest
from pathlib import Path

import quest


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.db = root / "test.sqlite3"
        self.board = root / "board.toml"
        self.puzzles = root / "puzzles.toml"
        self.web = root / "web"
        self.web.mkdir()
        (self.web / "board.html").write_text("board")
        (self.web / "puzzle.html").write_text("puzzle")
        (self.web / "style.css").write_text("body {}")
        (self.web / "puzzles").mkdir()
        (self.web / "puzzles" / "p1.png").write_bytes(b"png-data")
        (self.web / "secret.txt").write_text("private")
        self.board.write_text('''
[incident]
title = "Событие"
text = "Описание"
[suspects]
one = "Персонаж"
[profiles]
one = "Профиль закрытого подозреваемого"
[clues.first]
text = "Улика верного ответа"
suspect_ids = ["one"]
[clues.second]
text = "Улика ошибки"
suspect_ids = []
''', encoding="utf-8")
        self.puzzles.write_text('''
[[puzzles]]
id = "p1"
prompt = "Вопрос"
hint = "Подсказка"
answers = ["Верно"]
correct = "first"
incorrect = "second"
''', encoding="utf-8")
        self.app = quest.create_app(self.db, board_path=self.board, puzzles_path=self.puzzles,
                                    web_dir=self.web, secure_cookie=True)
        db = quest.connect(self.db)
        db.executemany("INSERT INTO teams(code,name) VALUES(?,?)", [("A", "Команда А"), ("B", "Команда Б")])
        db.close()

    def tearDown(self):
        self.tmp.cleanup()

    def request(self, method, path, body=None, cookie="", content_length=None):
        raw = json.dumps(body).encode() if body is not None else b""
        environ = {"REQUEST_METHOD": method, "PATH_INFO": path,
                   "CONTENT_LENGTH": str(len(raw)) if content_length is None else content_length,
                   "wsgi.input": io.BytesIO(raw),
                   "HTTP_COOKIE": cookie}
        result = {}
        def start(status, headers): result.update(status=status, headers=dict(headers))
        payload = b"".join(self.app(environ, start))
        try: data = json.loads(payload)
        except (json.JSONDecodeError, UnicodeDecodeError): data = payload.decode()
        return result, data

    def browser(self):
        response, _ = self.request("GET", "/")
        cookie = response["headers"]["Set-Cookie"]
        self.assertIn("Secure", cookie)
        return cookie.split(";", 1)[0]

    def test_public_page_and_puzzle_route(self):
        res, body = self.request("GET", "/q/p1")
        self.assertEqual(body, "puzzle")
        self.assertIn("Set-Cookie", res["headers"])
        res, _ = self.request("GET", "/q/../etc/passwd")
        self.assertTrue(res["status"].startswith("200"))  # route serves the common puzzle shell

    def test_unknown_team_does_not_spend_attempt_and_invalid_puzzle_is_404(self):
        cookie = self.browser()
        res, data = self.request("POST", "/api/q/p1", {"team": "missing", "answer": "Верно"}, cookie)
        self.assertTrue(res["status"].startswith("400")); self.assertIn("error", data)
        db = quest.connect(self.db)
        self.assertEqual(db.execute("SELECT count(*) FROM attempts").fetchone()[0], 0); db.close()
        res, _ = self.request("POST", "/api/q/nope", {"team": "A", "answer": "x"}, cookie)
        self.assertTrue(res["status"].startswith("404"))

    def test_submit_requires_cookie_issued_by_page_get(self):
        for cookie in ("", "quest_browser=" + "a" * 43):
            res, data = self.request("POST", "/api/q/p1", {"team": "A", "answer": "Верно"}, cookie)
            self.assertTrue(res["status"].startswith("400"))
            self.assertNotIn("Set-Cookie", res["headers"])
            self.assertIn("cookie", data["error"])
        db = quest.connect(self.db)
        self.assertEqual(db.execute("SELECT count(*) FROM attempts").fetchone()[0], 0)
        db.close()

    def test_static_files_map_from_web_root_with_explicit_mime_types(self):
        res, body = self.request("GET", "/static/style.css")
        self.assertEqual(body, "body {}")
        self.assertEqual(res["headers"]["Content-Type"], "text/css; charset=utf-8")
        res, body = self.request("GET", "/static/puzzles/p1.png")
        self.assertEqual(body, "png-data")
        self.assertEqual(res["headers"]["Content-Type"], "image/png")
        res, _ = self.request("GET", "/static/secret.txt")
        self.assertTrue(res["status"].startswith("404"))
        res, _ = self.request("GET", "/static/../secret.txt")
        self.assertTrue(res["status"].startswith("404"))

    def test_rejects_non_string_fields_and_bad_content_lengths(self):
        cookie = self.browser()
        for value in (None, 42, ["A"]):
            res, _ = self.request("POST", "/api/q/p1", {"team": value, "answer": "yes"}, cookie)
            self.assertTrue(res["status"].startswith("400"))
        for length in ("invalid", "65537", "0", "-1"):
            res, _ = self.request("POST", "/api/q/p1", {"team": "A", "answer": "yes"}, cookie, length)
            self.assertTrue(res["status"].startswith("400"))
        db = quest.connect(self.db)
        self.assertEqual(db.execute("SELECT count(*) FROM attempts").fetchone()[0], 0)
        db.close()

    def test_internal_configuration_error_is_not_exposed(self):
        broken_app = quest.create_app(self.db, board_path=self.board, puzzles_path=self.puzzles.with_name("missing.toml"),
                                      web_dir=self.web)
        raw = b""
        environ = {"REQUEST_METHOD": "GET", "PATH_INFO": "/api/q/p1", "CONTENT_LENGTH": "0",
                   "wsgi.input": io.BytesIO(raw), "HTTP_COOKIE": ""}
        response = {}
        def start(status, headers): response.update(status=status, headers=dict(headers))
        payload = b"".join(broken_app(environ, start))
        data = json.loads(payload)
        self.assertTrue(response["status"].startswith("500"))
        self.assertEqual(data["error"], "Конфигурация квеста недоступна")
        self.assertNotIn("missing.toml", payload.decode())

    def test_mixed_results_repeat_and_team_isolation(self):
        c1, c2 = self.browser(), self.browser()
        _, response = self.request("POST", "/api/q/p1", {"team": "A", "answer": "Верно"}, c1)
        self.assertEqual(response, {"submitted": True})
        # A browser's second submission is acknowledged but cannot switch its team or result.
        self.request("POST", "/api/q/p1", {"team": "B", "answer": "wrong"}, c1)
        self.request("POST", "/api/q/p1", {"team": "B", "answer": "wrong"}, c2)
        _, a = self.request("POST", "/api/board", {"team": "A"}, c1)
        _, b = self.request("POST", "/api/board", {"team": "B"}, c2)
        self.assertEqual([x["id"] for x in a["clues"]], ["first"])
        self.assertEqual([x["id"] for x in b["clues"]], ["second"])
        self.assertNotIn("answers", json.dumps(a))
        self.assertEqual(self.request("GET", "/api/q/p1", cookie=c1)[1]["submitted"], True)
        self.assertTrue(self.request("GET", "/api/q/p1", cookie=c2)[1]["submitted"])
        db = quest.connect(self.db)
        self.assertEqual(db.execute("SELECT count(*) FROM attempts").fetchone()[0], 2); db.close()

    def test_simultaneous_requests_same_browser_only_record_once(self):
        cookie = self.browser(); barrier = threading.Barrier(2); results = []
        def send(answer):
            barrier.wait()
            results.append(self.request("POST", "/api/q/p1", {"team": "A", "answer": answer}, cookie))
        threads = [threading.Thread(target=send, args=(answer,)) for answer in ("Верно", "wrong")]
        for t in threads: t.start()
        for t in threads: t.join()
        db = quest.connect(self.db)
        rows = db.execute("SELECT answer,correct,clue FROM attempts").fetchall(); db.close()
        self.assertEqual(len(rows), 1)
        self.assertTrue(all(result[1] == {"submitted": True} for result in results))


if __name__ == "__main__":
    unittest.main()
