import datetime
import os
import threading
import json
import re

LOG_DIR = "logs"

_LOCK = threading.RLock()
HISTORY_DIR = os.path.join(LOG_DIR, "history")
HISTORY_INDEX = os.path.join(HISTORY_DIR, "all.jsonl")

LOG_FILES = {
    "market": "market.log",
    "moderation": "moderation.log",
    "biz": "business.log",
    "admin": "admin.log"
}


def ensure_logs():
    os.makedirs(LOG_DIR, exist_ok=True)


def _get_log_file(log_type):
    log_type = str(log_type).lower().strip()
    filename = LOG_FILES.get(log_type, LOG_FILES["admin"])
    return os.path.join(LOG_DIR, filename)


def log_action(user_id: int, user_name: str, action: str, log_type: str = "admin"):
    ensure_logs()
    timestamp = datetime.datetime.now().strftime("%d.%m.%Y %H:%M:%S")
    safe_name = str(user_name)[:100]
    safe_action = str(action)[:1000]
    line = f"[{timestamp}] ID: {user_id} | Имя: {safe_name} | Действие: {safe_action}\n"
    log_file = _get_log_file(log_type)
    with _LOCK:
        try:
            with open(log_file, "a", encoding="utf-8") as f:
                f.write(line)
        except OSError as e:
            print(f"[LOGGER] Не удалось записать лог: {e}")


def get_logs(log_type="admin", limit=30):
    ensure_logs()
    try:
        limit = int(limit)
    except (ValueError, TypeError):
        limit = 30
    if limit <= 0:
        return "Количество строк должно быть больше нуля."
    log_file = _get_log_file(log_type)
    with _LOCK:
        if not os.path.exists(log_file):
            return "Логов пока нет."
        try:
            with open(log_file, "r", encoding="utf-8") as f:
                lines = f.readlines()
            if not lines:
                return "Логов пока нет."
            return "".join(lines[-limit:])
        except OSError as e:
            return f"Ошибка чтения логов: {e}"


def log_player_action(actor_id, actor_name, action,
                     target_id=None, target_name=None, category="general"):
    os.makedirs(HISTORY_DIR, exist_ok=True)
    entry = {
        "timestamp": datetime.datetime.now().isoformat(timespec="seconds"),
        "actor_id": str(actor_id),
        "actor_name": str(actor_name or "Неизвестно")[:100],
        "target_id": str(target_id) if target_id is not None else None,
        "target_name": str(target_name)[:100] if target_name else None,
        "category": str(category or "general")[:40],
        "action": str(action)[:1000],
    }
    line = json.dumps(entry, ensure_ascii=False) + "\n"
    safe_category = re.sub(r"[^a-zA-Z0-9_-]", "_", entry["category"].lower())
    with _LOCK:
        for path in (HISTORY_INDEX, os.path.join(HISTORY_DIR, f"{safe_category}.jsonl")):
            try:
                with open(path, "a", encoding="utf-8") as f:
                    f.write(line)
            except OSError as e:
                print(f"[LOGGER] Не удалось записать историю: {e}")


def search_player_history(player_id, limit=50):
    player_id = str(player_id)
    try:
        limit = max(1, min(int(limit), 200))
    except (TypeError, ValueError):
        limit = 50
    if not os.path.exists(HISTORY_INDEX):
        return []
    found = []
    with _LOCK:
        try:
            with open(HISTORY_INDEX, "r", encoding="utf-8") as f:
                for line in f:
                    try:
                        item = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if item.get("actor_id") == player_id or item.get("target_id") == player_id:
                        found.append(item)
        except OSError:
            return []
    return found[-limit:]