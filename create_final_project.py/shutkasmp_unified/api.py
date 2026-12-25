import hmac
import logging
import time

from aiohttp import web

import moderation

from economy import (
    get_balance,
    add_money,
    remove_money,
    resolve_user_id
)

from logger import log_action, log_player_action

from config import (
    API_HOST,
    API_PORT,
    API_TOKEN
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("api")


def _norm(key):
    if key is None:
        return ""
    value = str(key).strip()
    if not value:
        return ""
    resolved = resolve_user_id(value)
    if resolved is not None:
        return str(resolved)
    return value.lower().lstrip("@")


def _json_error(message, status=400):
    return web.json_response({"ok": False, "error": message}, status=status)


def _auth(request):
    if not API_TOKEN:
        return False
    auth_header = request.headers.get("Authorization", "")
    expected = f"Bearer {API_TOKEN}"
    return hmac.compare_digest(auth_header, expected)


def _unauth():
    return _json_error("Unauthorized", 401)


async def _get_data(request):
    try:
        data = await request.json()
        if not isinstance(data, dict):
            return None
        return data
    except (ValueError, TypeError):
        return None


def _get_identifier(data):
    return (data.get("nick") or data.get("username") or data.get("user_id") or data.get("id"))


def _get_admin(data):
    return str(data.get("admin", "API"))[:100]


def _get_reason(data):
    return str(data.get("reason", "не указана"))[:500]


def _get_duration(data):
    try:
        duration = int(data.get("duration", 0))
    except (ValueError, TypeError):
        return None
    if duration < 0:
        return None
    return duration


def _log(user_id, action, admin="API"):
    try:
        log_action(user_id=0, user_name=admin, action=action, log_type="moderation")
    except Exception:
        logger.exception("Не удалось записать действие в лог")


def _history(identifier, action, admin="API", category="api"):
    try:
        target_id = resolve_user_id(identifier)
        log_player_action(
            actor_id=0,
            actor_name=admin,
            action=action,
            target_id=target_id if target_id is not None else None,
            target_name=str(identifier),
            category=category,
        )
    except Exception:
        logger.exception("Не удалось записать действие API в историю")


async def ban_handler(request):
    if not _auth(request):
        return _unauth()
    data = await _get_data(request)
    if data is None:
        return _json_error("Некорректный JSON")
    identifier = _get_identifier(data)
    if not identifier:
        return _json_error("Не указан пользователь")
    duration = _get_duration(data)
    if duration is None:
        return _json_error("Некорректная длительность бана")
    reason = _get_reason(data)
    admin = _get_admin(data)
    success = moderation.add_ban(identifier, reason, admin, duration, "api")
    if not success:
        return _json_error("Не удалось выдать бан")
    _log(identifier, f"Бан: {reason}; длительность: {duration}", admin)
    _history(identifier, f"API: бан; причина: {reason}; длительность: {duration}", admin, "moderation")
    return web.json_response({"ok": True, "message": "Бан выдан", "user": _norm(identifier), "duration": duration})


async def unban_handler(request):
    if not _auth(request):
        return _unauth()
    data = await _get_data(request)
    if data is None:
        return _json_error("Некорректный JSON")
    identifier = _get_identifier(data)
    if not identifier:
        return _json_error("Не указан пользователь")
    success = moderation.remove_ban(identifier)
    if not success:
        return _json_error("Активный бан не найден", 404)
    admin = _get_admin(data)
    _log(identifier, "Разбан", admin)
    _history(identifier, "API: снял бан", admin, "moderation")
    return web.json_response({"ok": True, "message": "Бан снят"})


async def mute_handler(request):
    if not _auth(request):
        return _unauth()
    data = await _get_data(request)
    if data is None:
        return _json_error("Некорректный JSON")
    identifier = _get_identifier(data)
    if not identifier:
        return _json_error("Не указан пользователь")
    duration = _get_duration(data)
    if duration is None or duration <= 0:
        return _json_error("Длительность мута должна быть больше нуля")
    success = moderation.set_mute(identifier, duration)
    if not success:
        return _json_error("Не удалось выдать мут")
    admin = _get_admin(data)
    _log(identifier, f"Мут на {duration} секунд", admin)
    _history(identifier, f"API: мут на {duration} секунд", admin, "moderation")
    return web.json_response({"ok": True, "message": "Мут выдан", "duration": duration})


async def unmute_handler(request):
    if not _auth(request):
        return _unauth()
    data = await _get_data(request)
    if data is None:
        return _json_error("Некорректный JSON")
    identifier = _get_identifier(data)
    if not identifier:
        return _json_error("Не указан пользователь")
    success = moderation.remove_mute(identifier)
    if not success:
        return _json_error("Активный мут не найден", 404)
    admin = _get_admin(data)
    _log(identifier, "Размут", admin)
    _history(identifier, "API: снял мут", admin, "moderation")
    return web.json_response({"ok": True, "message": "Мут снят"})


async def warn_handler(request):
    if not _auth(request):
        return _unauth()
    data = await _get_data(request)
    if data is None:
        return _json_error("Некорректный JSON")
    identifier = _get_identifier(data)
    if not identifier:
        return _json_error("Не указан пользователь")
    admin = _get_admin(data)
    reason = _get_reason(data)
    count = moderation.add_warn(identifier, reason, admin)
    if count is False:
        return _json_error("Не удалось выдать предупреждение")
    _log(identifier, f"Предупреждение: {reason}", admin)
    _history(identifier, f"API: предупреждение; причина: {reason}", admin, "moderation")
    return web.json_response({"ok": True, "message": "Предупреждение выдано", "warns": count})


async def banlist_handler(request):
    if not _auth(request):
        return _unauth()
    identifier = (request.query.get("nick") or request.query.get("username") or request.query.get("user_id"))
    if not identifier:
        return _json_error("Не указан пользователь")
    history = moderation.get_ban_history(identifier)
    return web.json_response({"ok": True, "user": _norm(identifier), "history": history})


async def check_handler(request):
    if not _auth(request):
        return _unauth()
    identifier = (request.query.get("nick") or request.query.get("username") or request.query.get("user_id"))
    if not identifier:
        return _json_error("Не указан пользователь")
    return web.json_response({
        "ok": True,
        "user": _norm(identifier),
        "banned": moderation.is_banned(identifier),
        "muted": moderation.is_muted(identifier),
        "warns": moderation.get_warns(identifier)
    })


async def balance_handler(request):
    if not _auth(request):
        return _unauth()
    identifier = (request.query.get("nick") or request.query.get("username") or request.query.get("user_id"))
    if not identifier:
        return _json_error("Не указан пользователь")
    try:
        balance = get_balance(identifier)
    except Exception:
        logger.exception("Ошибка получения баланса")
        return _json_error("Не удалось получить баланс", 500)
    return web.json_response({"ok": True, "user": _norm(identifier), "balance": balance})


async def add_money_handler(request):
    if not _auth(request):
        return _unauth()
    data = await _get_data(request)
    if data is None:
        return _json_error("Некорректный JSON")
    identifier = _get_identifier(data)
    if not identifier:
        return _json_error("Не указан пользователь")
    try:
        amount = int(data.get("amount", 0))
    except (ValueError, TypeError):
        return _json_error("Некорректная сумма")
    if amount <= 0:
        return _json_error("Сумма должна быть больше нуля")
    try:
        add_money(identifier, amount)
    except Exception:
        logger.exception("Ошибка начисления денег")
        return _json_error("Не удалось начислить деньги", 500)
    admin = _get_admin(data)
    _log(identifier, f"Начислено {amount} денег", admin)
    _history(identifier, f"API: начислено {amount} монет", admin, "economy")
    return web.json_response({"ok": True, "message": "Деньги начислены", "amount": amount, "balance": get_balance(identifier)})


async def remove_money_handler(request):
    if not _auth(request):
        return _unauth()
    data = await _get_data(request)
    if data is None:
        return _json_error("Некорректный JSON")
    identifier = _get_identifier(data)
    if not identifier:
        return _json_error("Не указан пользователь")
    try:
        amount = int(data.get("amount", 0))
    except (ValueError, TypeError):
        return _json_error("Некорректная сумма")
    if amount <= 0:
        return _json_error("Сумма должна быть больше нуля")
    try:
        success = remove_money(identifier, amount)
    except Exception:
        logger.exception("Ошибка списания денег")
        return _json_error("Не удалось списать деньги", 500)
    if not success:
        return _json_error("Недостаточно средств или пользователь не найден")
    admin = _get_admin(data)
    _log(identifier, f"Списано {amount} денег", admin)
    _history(identifier, f"API: списано {amount} монет", admin, "economy")
    return web.json_response({"ok": True, "message": "Деньги списаны", "amount": amount, "balance": get_balance(identifier)})


async def health_handler(request):
    return web.json_response({"ok": True, "status": "online", "time": int(time.time())})


def build_app():
    app = web.Application(client_max_size=1024 * 1024)
    app.router.add_post("/api/ban", ban_handler)
    app.router.add_post("/api/unban", unban_handler)
    app.router.add_post("/api/mute", mute_handler)
    app.router.add_post("/api/unmute", unmute_handler)
    app.router.add_post("/api/warn", warn_handler)
    app.router.add_get("/api/banlist", banlist_handler)
    app.router.add_get("/api/check", check_handler)
    app.router.add_get("/api/balance", balance_handler)
    app.router.add_post("/api/addmoney", add_money_handler)
    app.router.add_post("/api/removemoney", remove_money_handler)
    app.router.add_get("/api/health", health_handler)
    return app


async def start_api_server():
    app = build_app()
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, API_HOST, API_PORT)
    await site.start()
    logger.info("API server started on http://%s:%s", API_HOST, API_PORT)
    return runner