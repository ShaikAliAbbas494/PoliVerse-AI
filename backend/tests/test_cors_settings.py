"""
CORS_ALLOWED_ORIGINS parsing (app/cors_settings.py) and its use in main.py.

main.py is read as text, never imported (importing it loads the YouTube
service and the sentiment model). No database, network or .env access.
"""

import ast
import asyncio
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.cors_settings import (
    DEFAULT_ORIGINS,
    ENV_NAME,
    CorsConfigError,
    cors_allowed_origins,
    parse_allowed_origins,
)

BACKEND = Path(__file__).resolve().parent.parent
LOCAL = ["http://localhost:3000", "http://127.0.0.1:3000"]
LAN = "http://192.168.1.10:3000"


# -----------------------------------------
# DEFAULT
# -----------------------------------------

@pytest.mark.parametrize("value", [None, "", "   ", "\t"])
def test_unset_or_blank_means_localhost_only(value):
    assert parse_allowed_origins(value) == LOCAL
    assert list(DEFAULT_ORIGINS) == LOCAL


def test_reads_the_environment_mapping():
    assert cors_allowed_origins({}) == LOCAL
    assert cors_allowed_origins({ENV_NAME: f"{LOCAL[0]},{LOCAL[1]},{LAN}"}) == LOCAL + [LAN]


def test_reads_os_environ_by_default(monkeypatch):
    monkeypatch.delenv(ENV_NAME, raising=False)
    assert cors_allowed_origins() == LOCAL
    monkeypatch.setenv(ENV_NAME, LAN)
    assert cors_allowed_origins() == [LAN]


# -----------------------------------------
# VALID VALUES
# -----------------------------------------

def test_local_plus_lan_list_is_kept_in_order():
    value = "http://localhost:3000,http://127.0.0.1:3000,http://192.168.1.10:3000"
    assert parse_allowed_origins(value) == LOCAL + [LAN]


def test_a_value_replaces_the_default():
    assert parse_allowed_origins(LAN) == [LAN]


def test_spaces_trailing_comma_and_duplicates_are_tolerated():
    value = f" {LOCAL[0]} , {LAN},,{LOCAL[0]}, "
    assert parse_allowed_origins(value) == [LOCAL[0], LAN]


@pytest.mark.parametrize("entry, expected", [
    ("https://poliverse.example", "https://poliverse.example"),
    ("http://localhost", "http://localhost"),
    ("HTTP://LocalHost:3000", "http://localhost:3000"),        # browsers send lower case
    ("http://[::1]:3000", "http://[::1]:3000"),
    ("http://my-pc.local:3000", "http://my-pc.local:3000"),
])
def test_valid_origins(entry, expected):
    assert parse_allowed_origins(entry) == [expected]


# -----------------------------------------
# REJECTED VALUES
# -----------------------------------------

@pytest.mark.parametrize("entry", [
    "*",
    "http://*",
    "http://*.example.com",
    "https://*.local:3000",
    "null",
    "NULL",
    "localhost:3000",                         # no scheme
    "192.168.1.10:3000",
    "//localhost:3000",
    "ftp://localhost:3000",
    "ws://localhost:3000",
    "file:///C:/site",
    "http://",
    "http://:3000",
    "http://localhost:3000/",                 # trailing slash never matches an Origin
    "http://localhost:3000/app",
    "http://localhost:3000?x=1",
    "http://localhost:3000?",
    "http://localhost:3000#top",
    "http://localhost:3000#",
    "http://user@localhost:3000",
    "http://user:secret@localhost:3000",
    "http://localhost:",
    "http://localhost:0",
    "http://localhost:abc",
    "http://localhost:70000",
    "http://local host:3000",
])
def test_malformed_or_wildcard_entries_are_rejected(entry):
    with pytest.raises(CorsConfigError) as error:
        parse_allowed_origins(entry)
    assert ENV_NAME in str(error.value)


def test_one_bad_entry_rejects_the_whole_value():
    with pytest.raises(CorsConfigError, match="wildcards"):
        parse_allowed_origins(f"{LOCAL[0]},*")


@pytest.mark.parametrize("value", [",", " , ,"])
def test_a_value_with_no_origin_is_rejected(value):
    with pytest.raises(CorsConfigError, match="lists no origin"):
        parse_allowed_origins(value)


def test_error_is_a_value_error():
    assert issubclass(CorsConfigError, ValueError)


# -----------------------------------------
# BEHAVIOUR WITH STARLETTE'S CORS MIDDLEWARE
# -----------------------------------------

def cors_app(origins):
    app = FastAPI()
    app.add_middleware(CORSMiddleware, allow_origins=origins, allow_credentials=True,
                       allow_methods=["*"], allow_headers=["*"])

    @app.get("/ping")
    def ping():
        return {"ok": True}

    return app


def request(app, method, headers):
    """One in-process ASGI request (no server, no network)."""
    async def run():
        scope = {
            "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
            "method": method, "scheme": "http", "path": "/ping", "raw_path": b"/ping",
            "query_string": b"", "root_path": "", "client": ("127.0.0.1", 50000),
            "server": ("testserver", 80),
            "headers": [(b"host", b"testserver")]
                       + [(name.lower().encode(), value.encode()) for name, value in headers],
        }
        sent = {"status": None, "headers": {}}
        messages = [{"type": "http.request", "body": b"", "more_body": False}]

        async def receive():
            return messages.pop(0) if messages else {"type": "http.disconnect"}

        async def send(message):
            if message["type"] == "http.response.start":
                sent["status"] = message["status"]
                sent["headers"] = {k.decode().lower(): v.decode() for k, v in message["headers"]}

        await app(scope, receive, send)
        return sent

    return asyncio.run(run())


def allowed_origin_header(origins, origin):
    response = request(cors_app(origins), "GET", [("Origin", origin)])
    assert response["status"] == 200
    return response["headers"].get("access-control-allow-origin")


def preflight_status(origins, origin):
    response = request(cors_app(origins), "OPTIONS", [
        ("Origin", origin), ("Access-Control-Request-Method", "POST")])
    return response["status"], response["headers"].get("access-control-allow-origin")


def test_default_allows_local_frontend_and_refuses_lan_and_others():
    origins = parse_allowed_origins(None)
    assert allowed_origin_header(origins, "http://localhost:3000") == "http://localhost:3000"
    assert allowed_origin_header(origins, "http://127.0.0.1:3000") == "http://127.0.0.1:3000"
    assert allowed_origin_header(origins, LAN) is None
    assert allowed_origin_header(origins, "https://evil.example") is None
    assert preflight_status(origins, LAN) == (400, None)


def test_configured_lan_origin_is_allowed_exactly():
    origins = parse_allowed_origins(f"{LOCAL[0]},{LOCAL[1]},{LAN}")
    assert allowed_origin_header(origins, LAN) == LAN
    assert allowed_origin_header(origins, "http://localhost:3000") == "http://localhost:3000"
    assert allowed_origin_header(origins, "http://192.168.1.10:3001") is None
    assert allowed_origin_header(origins, "http://192.168.1.11:3000") is None
    assert preflight_status(origins, LAN) == (200, LAN)
    assert preflight_status(origins, "http://192.168.1.11:3000") == (400, None)


# -----------------------------------------
# main.py USES THE SETTING (read as text)
# -----------------------------------------

def test_main_takes_cors_origins_from_the_setting():
    source = (BACKEND / "main.py").read_text(encoding="utf-8")
    assert "from app.cors_settings import cors_allowed_origins" in source
    assert "192.168." not in source                     # no machine-specific address
    tree = ast.parse(source)
    middleware = [node for node in ast.walk(tree) if isinstance(node, ast.Call)
                  and getattr(node.func, "attr", None) == "add_middleware"]
    assert len(middleware) == 1
    keywords = {k.arg: k.value for k in middleware[0].keywords}
    origins = keywords["allow_origins"]
    assert isinstance(origins, ast.Call) and getattr(origins.func, "id", None) == "cors_allowed_origins"
    assert origins.args == [] and origins.keywords == []
    assert isinstance(keywords["allow_credentials"], ast.Constant) and keywords["allow_credentials"].value is True
    # the setting is read after backend/.env is loaded (app.database calls load_dotenv)
    imports = [node.module for node in tree.body if isinstance(node, ast.ImportFrom)]
    assert imports.index("app.database") < imports.index("app.cors_settings")


def test_env_example_documents_the_setting_without_enabling_a_lan_address():
    text = (BACKEND / ".env.example").read_text(encoding="utf-8")
    assert ENV_NAME in text
    active = [line for line in text.splitlines() if line.startswith(f"{ENV_NAME}=")]
    assert active == []                                  # commented out: default applies
