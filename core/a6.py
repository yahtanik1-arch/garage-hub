"""Bench controller API. Credentials and the fixed destination stay on the server."""
import asyncio
from datetime import datetime, timezone
import ipaddress
import logging
import time
from urllib.parse import urlsplit

import httpx

log = logging.getLogger(__name__)
ACTIONS = {
    "unlock": "/button/unlock/press",
    "lamp_on": "/switch/lamp/turn_on",
    "lamp_off": "/switch/lamp/turn_off",
}


class ControllerError(Exception):
    def __init__(self, code, message, status=503):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


class A6Controller:
    def __init__(self, base_url, username, password, *, local=False, transport=None, ssh_tunnel=False):
        self.base_url = base_url.rstrip("/")
        self.username, self.password = username, password
        self.local, self.transport = local, transport
        self.ssh_tunnel = ssh_tunnel
        self._busy = asyncio.Lock()
        self._last_unlock = float("-inf")

    def check_config(self):
        if not self.base_url or not self.username or not self.password:
            raise ControllerError("a6_not_configured", "Контроллер ещё не настроен на сервере.")
        try:
            u = urlsplit(self.base_url)
            ip = ipaddress.ip_address(u.hostname)
            tunnel_endpoint = self.ssh_tunnel and self.base_url == "http://127.0.0.1:18080"
            valid = (u.scheme == "http" and ip.is_private
                and (self.local or tunnel_endpoint or not ip.is_loopback)
                and not ip.is_unspecified and not ip.is_multicast
                and u.username is None and u.password is None
                and not u.query and not u.fragment and u.path in ("", "/")
                and (u.port is None or 0 < u.port < 65536))
        except (ValueError, TypeError):
            valid = False
        if not valid:
            raise ControllerError("a6_configuration", "Проверьте частный IP контроллера в настройках сервера.")

    def _client(self):
        self.check_config()
        return httpx.AsyncClient(base_url=self.base_url, trust_env=False,
            follow_redirects=False, timeout=httpx.Timeout(3, connect=2, pool=1),
            transport=self.transport or httpx.AsyncHTTPTransport(retries=0))

    @staticmethod
    def _check_response(response):
        if response.status_code in (401, 403):
            raise ControllerError("a6_auth", "Плата отклонила вход. Проверьте логин и пароль на сервере.", 502)
        if not 200 <= response.status_code < 300:
            raise ControllerError("a6_response", "Плата вернула ошибку HTTP %s." % response.status_code, 502)

    async def _read(self, client, auth, path):
        response = await client.get(path, auth=auth)
        self._check_response(response)
        try:
            data = response.json()
            value = data["value"]
        except (ValueError, TypeError, KeyError):
            value = None
        if type(value) is not bool:
            raise ControllerError("a6_state", "Плата не вернула достоверное состояние датчика.", 502)
        return value

    async def status(self):
        try:
            return await asyncio.wait_for(self._status(), timeout=12)
        except (httpx.RequestError, asyncio.TimeoutError):
            raise ControllerError("a6_unavailable", "Нет связи с платой. Проверьте питание, IP и подключение к её сети.") from None

    async def _status(self):
        async with self._client() as client:
            auth = httpx.DigestAuth(self.username, self.password)
            # Sequential requests avoid overloading the ESP32 web server.
            result = {}
            for name, path in (("door_1", "/binary_sensor/door_1"),
                               ("door_2", "/binary_sensor/door_2"), ("lamp", "/switch/lamp")):
                result[name] = await self._read(client, auth, path)
            result["observed_at"] = datetime.now(timezone.utc).isoformat()
            return result

    async def command(self, action, actor_id):
        if action not in ACTIONS:
            raise ControllerError("a6_action", "Неизвестная команда контроллера.", 400)
        self.check_config()
        if self._busy.locked():
            raise ControllerError("a6_busy", "Дождитесь ответа на предыдущую команду.", 409)
        async with self._busy:
            if action == "unlock":
                if time.monotonic() - self._last_unlock < 10:
                    raise ControllerError("a6_cooldown", "Перед следующим импульсом подождите 10 секунд.", 429)
                self._last_unlock = time.monotonic()
            log.info("A6 command requested: actor=%s action=%s", actor_id, action)
            try:
                result = await asyncio.wait_for(self._command(action), timeout=10)
            except (httpx.RequestError, asyncio.TimeoutError):
                # The POST may already have reached the board. Never retry it.
                log.warning("A6 command outcome unknown: actor=%s action=%s", actor_id, action)
                raise ControllerError("a6_unknown", "Ответ платы не получен. Команда могла выполниться. Автоматического повтора не будет.", 504) from None
            log.info("A6 command accepted: actor=%s action=%s", actor_id, action)
            return result

    async def _command(self, action):
        async with self._client() as client:
            auth = httpx.DigestAuth(self.username, self.password)
            # Learn the Digest challenge using a harmless GET, before sending a POST.
            try:
                response = await client.get("/switch/lamp", auth=auth)
            except httpx.RequestError:
                raise ControllerError("a6_unavailable", "Нет связи с платой. Команда не отправлена. Проверьте питание, IP и подключение к её сети.") from None
            self._check_response(response)
            request = client.build_request("POST", ACTIONS[action])
            flow = auth.sync_auth_flow(request)
            try:
                signed = next(flow)
                if not signed.headers.get("Authorization", "").startswith("Digest "):
                    raise ControllerError("a6_digest", "Плата не подтвердила вход Digest. Команда не отправлена.", 502)
                # Send exactly once: do not advance the auth flow on 401/stale nonce.
                response = await client.send(signed, auth=None, follow_redirects=False)
            finally:
                flow.close()
            self._check_response(response)
            return {"accepted": True, "action": action,
                "accepted_at": datetime.now(timezone.utc).isoformat(),
                "physical_open_confirmed": False}
