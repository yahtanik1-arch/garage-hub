"""Bench controls: Telegram admins and an explicitly enabled public website mode."""
import os
import time

from aiohttp import web

from api.routes import error_response, ok
from core.a6 import A6Controller, ControllerError
from core.config import ADMIN_IDS, APP_ENV


def allowed_ids():
    value = os.getenv("A6_ADMIN_IDS", "").strip()
    return {int(x) for x in value.replace(",", " ").split() if x.isdigit()} if value else set(ADMIN_IDS)


async def handle(request, public_action=None):
    public = request.path.startswith("/api/public/controller/")
    if public:
        if os.getenv("A6_PUBLIC_CONTROLS", "") != "1":
            return error_response("forbidden", "Откройте панель через Telegram: публичное управление выключено.", 403)
        actor_id, user_name = "website-public", "Посетитель сайта"
        if request.method == "POST":
            from api.website import check_origin
            check_origin(request)
            current = time.monotonic()
            throttle = request.app["a6_public_control_state"]
            if current - throttle["last_command"] < 1:
                return error_response("a6_rate_limit", "Подождите секунду перед следующей командой.", 429)
            throttle["last_command"] = current
    else:
        user = request["user"]  # Existing middleware verified Telegram's signature.
        if user.id not in allowed_ids():
            return error_response("forbidden", "У вас нет доступа к тесту контроллера.", 403)
        actor_id, user_name = user.id, user.name
    controller = request.app["a6_controller"]
    try:
        action = public_action or request.match_info.get("action")
        if action:
            return ok(await controller.command(action, actor_id))
        if request.path.endswith("/config"):
            controller.check_config()
            return ok({"configured": True, "address": controller.base_url,
                "user_name": user_name, "access_mode": "public" if public else "admin"})
        return ok(await controller.status())
    except ControllerError as e:
        return error_response(e.code, e.message, e.status)


def add_routes(app: web.Application):
    app["a6_public_control_state"] = {"last_command": float("-inf")}
    app["a6_controller"] = A6Controller(os.getenv("A6_BASE_URL", "").strip(),
        os.getenv("A6_USERNAME", "garage"), os.getenv("A6_PASSWORD", ""), local=APP_ENV == "local",
        ssh_tunnel=os.getenv("A6_TRANSPORT", "") == "ssh")
    app.router.add_get("/api/admin/controller/config", handle)
    app.router.add_get("/api/admin/controller/status", handle)
    app.router.add_post("/api/admin/controller/{action}", handle)
    app.router.add_get("/api/public/controller/config", handle)
    app.router.add_get("/api/public/controller/status", handle)
    for action in ("unlock", "lamp_on", "lamp_off"):
        app.router.add_post("/api/public/controller/" + action, public_command)


async def public_command(request):
    # Exact paths only: the browser cannot select a destination URL or an arbitrary API path.
    return await handle(request, request.path.rsplit("/", 1)[-1])
