"""Privileged website bench controls; separate from customer booking access."""
import os

from aiohttp import web

from api.routes import error_response, ok
from core.a6 import A6Controller, ControllerError
from core.config import ADMIN_IDS, APP_ENV


def allowed_ids():
    value = os.getenv("A6_ADMIN_IDS", "").strip()
    return {int(x) for x in value.replace(",", " ").split() if x.isdigit()} if value else set(ADMIN_IDS)


async def handle(request):
    user = request["user"]  # Existing auth middleware has verified Telegram's signature.
    if user.id not in allowed_ids():
        return error_response("forbidden", "У вас нет доступа к тесту контроллера.", 403)
    controller = request.app["a6_controller"]
    try:
        if request.match_info.get("action"):
            return ok(await controller.command(request.match_info["action"], user.id))
        if request.path.endswith("/config"):
            controller.check_config()
            return ok({"configured": True, "address": controller.base_url,
                "user_name": user.name})
        return ok(await controller.status())
    except ControllerError as e:
        return error_response(e.code, e.message, e.status)


def add_routes(app: web.Application):
    app["a6_controller"] = A6Controller(os.getenv("A6_BASE_URL", "").strip(),
        os.getenv("A6_USERNAME", "garage"), os.getenv("A6_PASSWORD", ""), local=APP_ENV == "local",
        ssh_tunnel=os.getenv("A6_TRANSPORT", "") == "ssh")
    app.router.add_get("/api/admin/controller/config", handle)
    app.router.add_get("/api/admin/controller/status", handle)
    app.router.add_post("/api/admin/controller/{action}", handle)
