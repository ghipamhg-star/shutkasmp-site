
import json
import os
import time
import tempfile
import threading

from economy import resolve_user_id

MUTES_FILE = "mutes.json"
BANS_FILE = "bans.json"
WARNS_FILE = "warns.json"
WARN_HISTORY_FILE = "warn_history.json"

_LOCK = threading.RLock()


# ---------- JSON ----------

def _load(file):
    with _LOCK:
        if not os.path.exists(file):
            return {}

        try:
            with open(file, "r", encoding="utf-8") as f:
                data = json.load(f)

            return data if isinstance(data, dict) else {}

        except (json.JSONDecodeError, OSError):
            raise RuntimeError(
                f"Не удалось прочитать {file}. Файл не был перезаписан."
            )


def _save(file, data):
    temp_file = None

    with _LOCK:
        try:
            fd, temp_file = tempfile.mkstemp(
                dir=os.path.dirname(file) or ".",
                suffix=".tmp"
            )

            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=4)
                f.flush()
                os.fsync(f.fileno())

            os.replace(temp_file, file)

        finally:
            if temp_file and os.path.exists(temp_file):
                os.remove(temp_file)


# ---------- ИДЕНТИФИКАЦИЯ ----------

def _norm(key) -> str:
    if key is None:
        return ""

    value = str(key).strip()

    if not value:
        return ""

    # Telegram ID или сохранённый username.
    resolved = resolve_user_id(value)

    if resolved is not None:
        return str(resolved)

    # Minecraft-ники и другие текстовые идентификаторы.
    return value.lower().lstrip("@")


# ---------- МУТЫ ----------

def set_mute(user_id, duration_sec):
    key = _norm(user_id)

    if not key:
        return False

    try:
        duration_sec = int(duration_sec)
    except (ValueError, TypeError):
        return False

    if duration_sec <= 0:
        return False

    with _LOCK:
        data = _load(MUTES_FILE)
        data[key] = int(time.time()) + duration_sec
        _save(MUTES_FILE, data)

    return True


def remove_mute(user_id):
    key = _norm(user_id)

    if not key:
        return False

    with _LOCK:
        data = _load(MUTES_FILE)

        if key not in data:
            return False

        del data[key]
        _save(MUTES_FILE, data)

    return True


def is_muted(user_id):
    key = _norm(user_id)

    if not key:
        return False

    with _LOCK:
        data = _load(MUTES_FILE)

        if key not in data:
            return False

        try:
            unmute_time = int(data[key])
        except (ValueError, TypeError):
            del data[key]
            _save(MUTES_FILE, data)
            return False

        if int(time.time()) < unmute_time:
            return True

        del data[key]
        _save(MUTES_FILE, data)

    return False


# ---------- БАНЫ ----------

def _migrate_value(value):
    if isinstance(value, list):
        return value

    if value is True:
        return [{
            "reason": "не указана",
            "admin": "legacy",
            "date": int(time.time()),
            "duration": 0,
            "source": "legacy",
            "active": True
        }]

    return []


def _load_bans():
    data = _load(BANS_FILE)
    changed = False

    for key in list(data.keys()):
        new_value = _migrate_value(data[key])

        if new_value != data[key]:
            data[key] = new_value
            changed = True

    if changed:
        _save(BANS_FILE, data)

    return data


def add_ban(
    identifier,
    reason="не указана",
    admin="system",
    duration=0,
    source="telegram"
):
    key = _norm(identifier)

    if not key:
        return False

    try:
        duration = int(duration)
    except (ValueError, TypeError):
        return False

    if duration < 0:
        return False

    with _LOCK:
        data = _load_bans()
        entries = data.get(key, [])

        if not isinstance(entries, list):
            entries = []

        entries.append({
            "reason": str(reason),
            "admin": str(admin),
            "date": int(time.time()),
            "duration": duration,
            "source": str(source),
            "active": True
        })

        data[key] = entries
        _save(BANS_FILE, data)

    return True


def set_ban(user_id):
    return add_ban(
        user_id,
        "не указана",
        "system",
        0,
        "legacy"
    )


def remove_ban(user_id):
    key = _norm(user_id)

    if not key:
        return False

    with _LOCK:
        data = _load_bans()

        if key not in data:
            return False

        changed = False

        for entry in data[key]:
            if isinstance(entry, dict) and entry.get("active"):
                entry["active"] = False
                entry["unbanned_at"] = int(time.time())
                changed = True

        if changed:
            _save(BANS_FILE, data)

    return changed


def is_banned(user_id):
    key = _norm(user_id)

    if not key:
        return False

    with _LOCK:
        data = _load_bans()
        entries = data.get(key, [])
        now = int(time.time())
        changed = False
        banned = False

        for entry in entries:
            if not isinstance(entry, dict):
                continue

            if not entry.get("active"):
                continue

            try:
                duration = int(entry.get("duration", 0))
                ban_date = int(entry.get("date", 0))
            except (ValueError, TypeError):
                entry["active"] = False
                changed = True
                continue

            if duration > 0 and now >= ban_date + duration:
                entry["active"] = False
                entry["expired_at"] = now
                changed = True
                continue

            banned = True

        if changed:
            _save(BANS_FILE, data)

        return banned


def get_ban_history(identifier):
    key = _norm(identifier)

    if not key:
        return []

    return _load_bans().get(key, [])


# ---------- ВАРНЫ ----------

def add_warn(user_id, reason="не указана", admin="system"):
    key = _norm(user_id)

    if not key:
        return False

    with _LOCK:
        data = _load(WARNS_FILE)

        try:
            current = int(data.get(key, 0))
        except (ValueError, TypeError):
            current = 0

        data[key] = current + 1
        _save(WARNS_FILE, data)
        history = _load(WARN_HISTORY_FILE)
        entries = history.get(key, [])
        if not isinstance(entries, list):
            entries = []
        entries.append({
            "date": int(time.time()),
            "reason": str(reason)[:500],
            "admin": str(admin)[:100],
            "number": data[key]
        })
        history[key] = entries[-200:]
        _save(WARN_HISTORY_FILE, history)
        return data[key]


def get_warns(user_id):
    key = _norm(user_id)

    if not key:
        return 0

    try:
        return int(_load(WARNS_FILE).get(key, 0))
    except (ValueError, TypeError):
        return 0


def clear_warns(user_id):
    key = _norm(user_id)

    if not key:
        return False

    with _LOCK:
        data = _load(WARNS_FILE)

        if key not in data:
            return False

        del data[key]
        _save(WARNS_FILE, data)

    return True


def get_warn_history(user_id):
    key = _norm(user_id)
    if not key:
        return []
    entries = _load(WARN_HISTORY_FILE).get(key, [])
    return entries if isinstance(entries, list) else []
