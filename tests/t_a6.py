"""Controller protocol and access checks. No physical hardware, Telegram or database calls."""
import asyncio
import hashlib
import hmac
import json
import os
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch
from urllib.parse import urlencode
from urllib.request import parse_http_list, parse_keqv_list

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.update(TELEGRAM_BOT_TOKEN="123456:TESTTOKENTESTTOKENTESTTOKEN", ADMIN_ID="101",
    EXTRA_ADMIN_IDS="102", A6_ADMIN_IDS="101", APP_ENV="local", MINIAPP_DEV="",
    POSTGREST_URL="http://127.0.0.1:3000", SUPABASE_SECRET_KEY="test-key", TELEGRAM_PROXY_URL="")

import httpx
from aiohttp.test_utils import TestClient, TestServer
from api.server import build_app
from core.a6 import A6Controller, ControllerError
from core.config import TOKEN
from tools.a6_local import run as run_local

CHALLENGE = 'Digest realm="garage-a6", nonce="bench-nonce", algorithm=MD5, qop="auth"'


class Board:
    def __init__(self):
        self.calls = []
        self.post_result = 200
        self.values = {"/binary_sensor/door_1": False, "/binary_sensor/door_2": True, "/switch/lamp": False}

    def digest_valid(self, request):
        header = request.headers.get("Authorization", "")
        if not header.startswith("Digest "):
            return False
        p = parse_keqv_list(parse_http_list(header[7:]))
        md5 = lambda s: hashlib.md5(s.encode()).hexdigest()
        a1 = md5("garage:garage-a6:test-password")
        a2 = md5(request.method + ":" + request.url.raw_path.decode())
        expected = md5(":".join([a1, "bench-nonce", p["nc"], p["cnonce"], "auth", a2]))
        return p["response"] == expected and p["uri"] == request.url.raw_path.decode()

    async def __call__(self, request):
        self.calls.append((request.method, request.url.path))
        if not self.digest_valid(request):
            return httpx.Response(401, headers={"WWW-Authenticate": CHALLENGE})
        if request.method == "POST":
            if self.post_result == "timeout":
                raise httpx.ReadTimeout("response lost", request=request)
            return httpx.Response(self.post_result, headers={"WWW-Authenticate": CHALLENGE})
        return httpx.Response(200, json={"value": self.values[request.url.path]})


def controller(board):
    return A6Controller("http://172.20.10.1", "garage", "test-password", local=True,
        transport=httpx.MockTransport(board))


def telegram_header(user_id):
    pairs = {"auth_date": str(int(time.time())), "user": json.dumps({"id": user_id, "first_name": "Test"})}
    secret = hmac.new(b"WebAppData", TOKEN.encode(), hashlib.sha256).digest()
    pairs["hash"] = hmac.new(secret, "\n".join(f"{k}={v}" for k, v in sorted(pairs.items())).encode(), hashlib.sha256).hexdigest()
    return {"Authorization": "tma " + urlencode(pairs)}


class ControllerTests(unittest.IsolatedAsyncioTestCase):
    async def test_local_status_and_lamp_only(self):
        board = Board()
        device = controller(board)
        with patch("builtins.print"):
            await run_local(device, "status")
            with self.assertRaises(ValueError):
                await run_local(device, "unlock")
            with self.assertRaises(SystemExit):
                await run_local(device, "lamp_on")  # relay still reports off
            await run_local(device, "lamp_off")
        self.assertEqual([path for method, path in board.calls if method == "POST"],
                         ["/switch/lamp/turn_on", "/switch/lamp/turn_off"])

    async def test_real_digest_exchange_and_boolean_states(self):
        board = Board()
        result = await controller(board).status()
        self.assertIs(result["door_1"], False)
        self.assertIs(result["door_2"], True)
        self.assertIs(result["lamp"], False)
        self.assertIn("observed_at", result)
        self.assertTrue(all(method == "GET" for method, _ in board.calls))

    async def test_empty_successful_post_means_accepted_not_physical_open(self):
        board = Board()
        result = await controller(board).command("unlock", 101)
        self.assertTrue(result["accepted"])
        self.assertFalse(result["physical_open_confirmed"])
        self.assertEqual([x for x in board.calls if x[0] == "POST"], [("POST", "/button/unlock/press")])

    async def test_timeout_and_digest_rechallenge_never_repeat_post(self):
        for outcome in ("timeout", 401, 503, 302):
            with self.subTest(outcome=outcome):
                board = Board()
                board.post_result = outcome
                with self.assertRaises(ControllerError):
                    await controller(board).command("unlock", 101)
                self.assertEqual(len([x for x in board.calls if x[0] == "POST"]), 1)

    async def test_stale_or_invalid_values_are_never_returned(self):
        board = Board()
        a6 = controller(board)
        await a6.status()
        board.values["/binary_sensor/door_2"] = "OFF"
        with self.assertRaises(ControllerError) as error:
            await a6.status()
        self.assertEqual(error.exception.code, "a6_state")
        async def offline(request):
            raise httpx.ConnectError("offline", request=request)
        a6.transport = httpx.MockTransport(offline)
        with self.assertRaises(ControllerError) as error:
            await a6.status()
        self.assertEqual(error.exception.code, "a6_unavailable")

    async def test_unlock_cooldown_does_not_send_another_post(self):
        board = Board()
        a6 = controller(board)
        await a6.command("unlock", 101)
        with self.assertRaises(ControllerError) as error:
            await a6.command("unlock", 101)
        self.assertEqual(error.exception.status, 429)
        self.assertEqual(len([x for x in board.calls if x[0] == "POST"]), 1)

    async def test_failed_or_missing_digest_handshake_never_sends_post(self):
        for status in (200, 401):
            calls = []
            async def no_digest(request):
                calls.append(request.method)
                return httpx.Response(status)
            a6 = A6Controller("http://172.20.10.1", "garage", "test-password",
                transport=httpx.MockTransport(no_digest))
            with self.assertRaises(ControllerError):
                await a6.command("unlock", 101)
            self.assertNotIn("POST", calls)

    async def test_only_fixed_commands_are_allowed(self):
        board = Board()
        for action in ("http://example.com", "../../reboot", "lamp/toggle"):
            with self.assertRaises(ControllerError):
                await controller(board).command(action, 101)
        self.assertEqual(board.calls, [])
        for url in ("http://example.com", "http://172.20.10.1/path", "http://secret@172.20.10.1", "https://172.20.10.1?x=1"):
            with self.assertRaises(ControllerError):
                A6Controller(url, "garage", "test-password").check_config()

    async def test_production_ssh_transport_only_allows_the_reserved_loopback_port(self):
        A6Controller("http://127.0.0.1:18080", "garage", "test-password", ssh_tunnel=True).check_config()
        for url, enabled in (("http://127.0.0.1:18080", False),
                             ("http://127.0.0.1:5432", True), ("http://127.0.0.2:18080", True),
                             ("http://[::1]:18080", True)):
            with self.assertRaises(ControllerError):
                A6Controller(url, "garage", "test-password", ssh_tunnel=enabled).check_config()

    async def test_website_auth_and_allowlist_before_any_hardware_call(self):
        board = Board()
        app = build_app(website=True)
        app["a6_controller"] = controller(board)
        async with TestClient(TestServer(app)) as client:
            for headers, status in (({}, 401), ({"Authorization": "dev admin"}, 401),
                                    (telegram_header(999), 403), (telegram_header(102), 403)):
                response = await client.post("/api/admin/controller/unlock", headers=headers)
                self.assertEqual(response.status, status)
            self.assertEqual(board.calls, [])
            response = await client.get("/api/admin/controller/config", headers=telegram_header(101))
            self.assertEqual(response.status, 200)
            self.assertNotIn("test-password", await response.text())
            self.assertEqual(board.calls, [])
            response = await client.get("/api/admin/controller/status", headers=telegram_header(101))
            self.assertEqual(response.status, 200)
            response = await client.post("/api/admin/controller/lamp_on", headers=telegram_header(101))
            self.assertEqual(response.status, 200)

    async def test_public_controls_disabled_by_default(self):
        board = Board()
        app = build_app(website=True)
        app["a6_controller"] = controller(board)
        with patch.dict(os.environ, {"A6_PUBLIC_CONTROLS": ""}):
            async with TestClient(TestServer(app)) as client:
                for path in ("config", "status"):
                    response = await client.get("/api/public/controller/" + path)
                    self.assertEqual(response.status, 403)
                response = await client.post("/api/public/controller/unlock")
                self.assertEqual(response.status, 403)
        self.assertEqual(board.calls, [])

    async def test_public_controls_explicitly_enabled_and_origin_checked(self):
        board = Board()
        app = build_app(website=True)
        app["a6_controller"] = controller(board)
        with patch.dict(os.environ, {"A6_PUBLIC_CONTROLS": "1"}):
            async with TestClient(TestServer(app)) as client:
                response = await client.get("/api/public/controller/config")
                self.assertEqual(response.status, 200)
                config = await response.json()
                self.assertEqual(config["access_mode"], "public")
                self.assertNotIn("test-password", json.dumps(config))
                response = await client.post("/api/public/controller/lamp_on", headers={"Origin": "https://evil.invalid"})
                self.assertEqual(response.status, 403)
                self.assertEqual(board.calls, [])
                response = await client.post("/api/public/controller/lamp_on")
                self.assertEqual(response.status, 200)
                self.assertEqual([x for x in board.calls if x[0] == "POST"], [("POST", "/switch/lamp/turn_on")])
                response = await client.post("/api/public/controller/unlock")
                self.assertEqual(response.status, 429)
                self.assertFalse(any(path == "/button/unlock/press" for _, path in board.calls))


if __name__ == "__main__":
    unittest.main()
