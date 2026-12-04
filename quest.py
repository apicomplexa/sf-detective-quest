"""Small stdlib WSGI server for the detective quest."""
from __future__ import annotations

import argparse
import csv
import contextlib
import json
import os
import re
import secrets
import sqlite3
import sys
import threading
import time
import tomllib
from pathlib import Path
from urllib.parse import unquote
from wsgiref.simple_server import make_server

ROOT = Path(__file__).resolve().parent
COOKIE = "quest_browser"


class ConfigError(ValueError):
    pass


def load_config(board_path: Path | None = None, puzzles_path: Path | None = None):
    board_path = board_path or Path(os.environ.get("QUEST_BOARD_CONFIG", ROOT / "config/board.toml"))
    puzzles_path = puzzles_path or Path(os.environ.get("QUEST_PUZZLES_CONFIG", ROOT / "config/puzzles.toml"))
    try:
        board = tomllib.loads(board_path.read_text(encoding="utf-8"))
        puzzle_data = tomllib.loads(puzzles_path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"Не удалось загрузить конфигурацию квеста: {exc}") from exc
    suspects = board.get("suspects", {})
    clues = board.get("clues", {})
    incident = board.get("incident")
    profiles = board.get("profiles", {})
    if not incident or not isinstance(incident.get("title"), str) or not isinstance(incident.get("text"), str):
        raise ConfigError("В config/board.toml требуется секция [incident] с title и text")
    if set(profiles) != set(suspects):
        raise ConfigError("Секция [profiles] должна содержать текст для каждого подозреваемого")
    if not suspects or not clues:
        raise ConfigError("В конфигурации должны быть подозреваемые и улики")
    for key, clue in clues.items():
        if not isinstance(clue.get("text"), str) or any(sid not in suspects for sid in clue.get("suspect_ids", [])):
            raise ConfigError(f"Некорректная улика: {key}")
    puzzles = puzzle_data.get("puzzles", [])
    ids = [p.get("id") for p in puzzles]
    if not puzzles or any(not isinstance(i, str) or not i for i in ids) or len(set(ids)) != len(ids):
        raise ConfigError("Загадки должны иметь непустые уникальные id")
    clue_ids = set(clues)
    for p in puzzles:
        if not isinstance(p.get("prompt"), str) or not isinstance(p.get("hint", ""), str):
            raise ConfigError(f"Некорректный текст загадки: {p['id']}")
        if not p.get("answers") or any(not isinstance(a, str) or not a.strip() for a in p["answers"]):
            raise ConfigError(f"У загадки {p['id']} должен быть непустой список answers")
        if p.get("correct") not in clue_ids or p.get("incorrect") not in clue_ids:
            raise ConfigError(f"У загадки {p['id']} есть ссылка на неизвестную улику")
    return board, puzzles


def _open_db(db_path: str | Path):
    db = sqlite3.connect(str(db_path), timeout=30, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    return db


def _initialize_db(db_path: str | Path):
    with contextlib.closing(_open_db(db_path)) as db:
        db.execute("PRAGMA journal_mode = WAL")
        db.executescript("""
      CREATE TABLE IF NOT EXISTS teams(code TEXT PRIMARY KEY, name TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS browsers(id TEXT PRIMARY KEY, created REAL NOT NULL);
      CREATE TABLE IF NOT EXISTS attempts(
        id INTEGER PRIMARY KEY, browser TEXT NOT NULL, team TEXT NOT NULL REFERENCES teams(code),
        puzzle TEXT NOT NULL, answer TEXT NOT NULL, correct INTEGER NOT NULL,
        clue TEXT NOT NULL, created REAL NOT NULL, UNIQUE(browser, puzzle));
    """)


def connect(db_path: str | Path):
    """Open a database after ensuring its schema exists (CLI and maintenance use)."""
    _initialize_db(db_path)
    return _open_db(db_path)


def create_app(db_path: str | Path | None = None, *, board_path: Path | None = None,
               puzzles_path: Path | None = None, web_dir: Path | None = None,
               secure_cookie: bool | None = None):
    """Return a WSGI app. Database and scenario are loaded lazily per request."""
    db_path = db_path or os.environ.get("QUEST_DB", ROOT / "quest.sqlite3")
    web_dir = Path(web_dir or ROOT / "web").resolve()
    secure_cookie = (
        os.environ.get("QUEST_COOKIE_SECURE", "").lower() in ("1", "true", "yes")
        if secure_cookie is None else secure_cookie
    )
    cache_lock = threading.Lock()
    db_lock = threading.Lock()
    cached_config = None
    initialized = False

    def get_config():
        nonlocal cached_config
        if cached_config is None:
            with cache_lock:
                if cached_config is None:
                    cached_config = load_config(board_path, puzzles_path)
        return cached_config

    def get_db():
        nonlocal initialized
        if not initialized:
            with db_lock:
                if not initialized:
                    _initialize_db(db_path)
                    initialized = True
        return _open_db(db_path)

    def parse_body(environ):
        raw_length = environ.get("CONTENT_LENGTH", "")
        if not raw_length or not raw_length.isdecimal():
            raise ValueError("Проверьте отправленные данные")
        length = int(raw_length)
        if length <= 0 or length > 65536:
            raise ValueError("Проверьте отправленные данные")
        try:
            data = json.loads(environ["wsgi.input"].read(length))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise ValueError("Проверьте отправленные данные") from exc
        if not isinstance(data, dict):
            raise ValueError("Проверьте отправленные данные")
        return data

    def json_bytes(value):
        return json.dumps(value, ensure_ascii=False).encode("utf-8")

    def app(environ, start_response):
        method = environ.get("REQUEST_METHOD", "GET")
        path = unquote(environ.get("PATH_INFO", "/"))
        headers = [("Cache-Control", "no-store")]
        cookies = {}
        for item in environ.get("HTTP_COOKIE", "").split(";"):
            if "=" in item:
                key, value = item.strip().split("=", 1)
                cookies[key] = value
        browser = cookies.get(COOKIE)
        valid_browser = bool(browser and re.fullmatch(r"[A-Za-z0-9_-]{43}", browser))
        is_public_get = method == "GET" and (path == "/" or path.startswith("/q/") or path.startswith("/api/q/"))
        if is_public_get and valid_browser:
            with contextlib.closing(get_db()) as db:
                valid_browser = db.execute("SELECT 1 FROM browsers WHERE id=?", (browser,)).fetchone() is not None
        if is_public_get and not valid_browser:
            browser = secrets.token_urlsafe(32)
            cookie = f"{COOKIE}={browser}; Path=/; HttpOnly; SameSite=Lax; Max-Age=31536000"
            if secure_cookie:
                cookie += "; Secure"
            headers.append(("Set-Cookie", cookie))
            with contextlib.closing(get_db()) as db:
                db.execute("INSERT INTO browsers(id,created) VALUES(?,?)", (browser, time.time()))
        elif method == "POST" and path.startswith("/api/q/") and valid_browser:
            with contextlib.closing(get_db()) as db:
                valid_browser = db.execute("SELECT 1 FROM browsers WHERE id=?", (browser,)).fetchone() is not None

        try:
            status, payload, content_type = "200 OK", b"", "application/json; charset=utf-8"

            if method == "GET" and path == "/health":
                get_config()
                with contextlib.closing(get_db()) as db:
                    db.execute("SELECT 1 FROM teams LIMIT 1").fetchone()
                payload = json_bytes({"ready": True})
            elif method == "GET" and (path == "/" or (path.startswith("/q/") and path[3:])):
                page = "board.html" if path == "/" else "puzzle.html"
                payload = (web_dir / page).read_bytes()
                content_type = "text/html; charset=utf-8"
            elif method == "GET" and path.startswith("/q/"):
                status, payload = "404 Not Found", json_bytes({"error": "Загадка не найдена"})
            elif method == "GET" and path.startswith("/static/"):
                relative_path = Path(path[len("/static/"):])
                allowed_types = {
                    ".css": "text/css; charset=utf-8",
                    ".js": "text/javascript; charset=utf-8",
                    ".png": "image/png",
                    ".svg": "image/svg+xml",
                    ".jpg": "image/jpeg",
                    ".jpeg": "image/jpeg",
                    ".webp": "image/webp",
                    ".ico": "image/x-icon",
                }
                extension = relative_path.suffix.lower()
                target = (web_dir / relative_path).resolve()
                if (".." in relative_path.parts or extension not in allowed_types
                        or not target.is_relative_to(web_dir) or not target.is_file()):
                    status, payload = "404 Not Found", json_bytes({"error": "Файл не найден"})
                else:
                    payload = target.read_bytes()
                    content_type = allowed_types[extension]
            elif method == "GET" and path.startswith("/api/q/"):
                puzzle_id = path[len("/api/q/"):]
                _, puzzles = get_config()
                puzzle = next((item for item in puzzles if item["id"] == puzzle_id), None)
                if puzzle is None:
                    status, payload = "404 Not Found", json_bytes({"error": "Загадка не найдена"})
                else:
                    with contextlib.closing(get_db()) as db:
                        submitted = db.execute(
                            "SELECT 1 FROM attempts WHERE browser=? AND puzzle=?", (browser, puzzle_id)
                        ).fetchone()
                    response = {
                        "prompt": puzzle["prompt"],
                        "hint": puzzle.get("hint", ""),
                        "submitted": bool(submitted),
                    }
                    if puzzle.get("image"):
                        response["image"] = puzzle["image"]
                    payload = json_bytes(response)
            elif method == "POST" and path == "/api/board":
                data = parse_body(environ)
                code = data.get("team")
                if not isinstance(code, str) or not code.strip():
                    status, payload = "400 Bad Request", json_bytes({"error": "Введите код команды"})
                else:
                    code = code.strip()
                    board, _ = get_config()
                    with contextlib.closing(get_db()) as db:
                        team = db.execute("SELECT 1 FROM teams WHERE code=?", (code,)).fetchone()
                        if team is None:
                            status, payload = "400 Bad Request", json_bytes({"error": "Неизвестный код команды"})
                        else:
                            revealed = {
                                row[0] for row in db.execute(
                                    "SELECT DISTINCT clue FROM attempts WHERE team=?", (code,)
                                )
                            }
                            slots = board.get("slots", {})
                            payload = json_bytes({
                                "incident": {"id": "incident", **board["incident"]},
                                "suspects": [
                                    {"id": suspect_id, "title": title, "text": board["profiles"][suspect_id]}
                                    for suspect_id, title in board["suspects"].items()
                                ],
                                "clues": [
                                    {
                                        "id": clue_id,
                                        "text": board["clues"][clue_id]["text"],
                                        "suspect_ids": board["clues"][clue_id].get("suspect_ids", []),
                                        "slot": int(slots.get(clue_id, index)),
                                    }
                                    for index, clue_id in enumerate(board["clues"])
                                    if clue_id in revealed
                                ],
                            })
            elif method == "POST" and path.startswith("/api/q/"):
                if not valid_browser:
                    status, payload = "400 Bad Request", json_bytes({"error": "Откройте страницу загадки заново и разрешите cookie"})
                else:
                    puzzle_id = path[len("/api/q/"):]
                    data = parse_body(environ)
                    code = data.get("team")
                    answer = data.get("answer")
                    if not isinstance(code, str) or not isinstance(answer, str):
                        status, payload = "400 Bad Request", json_bytes({"error": "Введите код команды и ответ"})
                    else:
                        code, answer = code.strip(), answer.strip()
                        if not code or not answer:
                            status, payload = "400 Bad Request", json_bytes({"error": "Введите код команды и ответ"})
                        else:
                            _, puzzles = get_config()
                            puzzle = next((item for item in puzzles if item["id"] == puzzle_id), None)
                            if puzzle is None:
                                status, payload = "404 Not Found", json_bytes({"error": "Загадка не найдена"})
                            else:
                                with contextlib.closing(get_db()) as db:
                                    db.execute("BEGIN IMMEDIATE")
                                    team = db.execute("SELECT 1 FROM teams WHERE code=?", (code,)).fetchone()
                                    if team is None:
                                        db.rollback()
                                        status, payload = "400 Bad Request", json_bytes({"error": "Неизвестный код команды"})
                                    else:
                                        exists = db.execute(
                                            "SELECT 1 FROM attempts WHERE browser=? AND puzzle=?", (browser, puzzle_id)
                                        ).fetchone()
                                        if exists is None:
                                            correct = int(answer in puzzle["answers"])
                                            clue = puzzle["correct"] if correct else puzzle["incorrect"]
                                            db.execute(
                                                "INSERT INTO attempts(browser,team,puzzle,answer,correct,clue,created) "
                                                "VALUES(?,?,?,?,?,?,?)",
                                                (browser, code, puzzle_id, answer, correct, clue, time.time()),
                                            )
                                        db.commit()
                                        payload = json_bytes({"submitted": True})
            else:
                status, payload = "404 Not Found", json_bytes({"error": "Страница не найдена"})
        except ConfigError:
            status, payload = "500 Internal Server Error", json_bytes({"error": "Конфигурация квеста недоступна"})
        except ValueError as exc:
            status, payload = "400 Bad Request", json_bytes({"error": str(exc)})
        except FileNotFoundError:
            status, payload = "404 Not Found", json_bytes({"error": "Страница не найдена"})
        except sqlite3.IntegrityError:
            status, payload = "409 Conflict", json_bytes({"error": "Не удалось записать ответ"})
        except Exception:
            status, payload = "500 Internal Server Error", json_bytes({"error": "Внутренняя ошибка сервера"})

        headers.extend([("Content-Type", content_type), ("Content-Length", str(len(payload)))])
        start_response(status, headers)
        return [payload]
    return app


# Ready-to-use WSGI callable; Gunicorn can load it as ``quest:application``.
application = create_app()


def main(argv=None):
    parser = argparse.ArgumentParser(description="Сервер командного детективного квеста")
    parser.add_argument("--db", default=os.environ.get("QUEST_DB", str(ROOT / "quest.sqlite3")))
    sub = parser.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    add = sub.add_parser("add-team")
    add.add_argument("code")
    add.add_argument("name", nargs="?")
    sub.add_parser("export")
    args = parser.parse_args(argv)
    if args.command == "serve":
        with make_server(args.host, args.port, create_app(args.db)) as server:
            print(f"Serving on http://{args.host}:{args.port}")
            server.serve_forever()
    elif args.command == "add-team":
        code = args.code.strip()
        if not code: parser.error("код команды не может быть пустым")
        db = connect(args.db)
        try:
            db.execute("INSERT INTO teams(code,name) VALUES(?,?)", (code, args.name or code))
        except sqlite3.IntegrityError:
            parser.error("код команды уже существует")
        finally:
            db.close()
    else:
        db = connect(args.db)
        out = csv.writer(sys.stdout)
        out.writerow(["id", "created", "team", "puzzle", "browser", "answer", "correct", "clue"])
        out.writerows(
            tuple(row)
            for row in db.execute(
                "SELECT id,created,team,puzzle,browser,answer,correct,clue FROM attempts ORDER BY id"
            )
        )
        db.close()


if __name__ == "__main__":
    main()
