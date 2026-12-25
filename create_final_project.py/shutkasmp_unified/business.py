import json
import os
import time
import random
import tempfile
import threading

from economy import resolve_user_id

BIZ_DIR = "businesses"
BIZ_FILE = os.path.join(BIZ_DIR, "biz_data.json")
RAIDS_FILE = os.path.join(BIZ_DIR, "raids_cooldown.json")

_LOCK = threading.RLock()

LEVEL_DATA = {
    1: {"income": 500, "upgrade_cost": 30000, "theft_chance": 15, "raid_chance": 50},
    2: {"income": 1000, "upgrade_cost": 60000, "theft_chance": 10, "raid_chance": 40},
    3: {"income": 1500, "upgrade_cost": 150000, "theft_chance": 7, "raid_chance": 30},
    4: {"income": 2500, "upgrade_cost": 300000, "theft_chance": 4, "raid_chance": 20},
    5: {"income": 4000, "upgrade_cost": 0, "theft_chance": 2, "raid_chance": 10}
}

TAX_RATE = 0.10
MAX_LEVEL = 5
COLLECT_COOLDOWN = 86400
RAID_COOLDOWN = 86400


def _resolve(identifier):
    if identifier is None:
        return None
    return resolve_user_id(identifier)


def _load(file):
    os.makedirs(BIZ_DIR, exist_ok=True)
    with _LOCK:
        if not os.path.exists(file):
            return {}
        try:
            with open(file, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (json.JSONDecodeError, OSError):
            try:
                os.replace(file, file + ".corrupt")
            except OSError:
                pass
            return {}


def _save(file, data):
    os.makedirs(BIZ_DIR, exist_ok=True)
    with _LOCK:
        temp_file = None
        try:
            fd, temp_file = tempfile.mkstemp(dir=BIZ_DIR, suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=4)
                f.flush()
                os.fsync(f.fileno())
            os.replace(temp_file, file)
        finally:
            if temp_file and os.path.exists(temp_file):
                os.remove(temp_file)


def _get_business(data, user_id):
    uid = _resolve(user_id)
    if uid is None:
        return None, None
    return uid, data.get(uid)


def _valid_business(biz):
    if not isinstance(biz, dict):
        return False
    try:
        level = int(biz.get("level", 0))
        cash = int(biz.get("cash", 0))
        debt = int(biz.get("debt", 0))
        last_collect = int(biz.get("last_collect", 0))
        return level in LEVEL_DATA and cash >= 0 and debt >= 0 and last_collect >= 0
    except (ValueError, TypeError):
        return False


def get_user_biz(user_id: int):
    with _LOCK:
        data = _load(BIZ_FILE)
        uid, biz = _get_business(data, user_id)
        if biz is None:
            return None
        return dict(biz)


def create_biz(user_id: int, biz_type: str):
    uid = _resolve(user_id)
    if uid is None or not isinstance(biz_type, str):
        return False
    biz_type = biz_type.strip()
    if not biz_type:
        return False
    with _LOCK:
        data = _load(BIZ_FILE)
        if uid in data:
            return False
        data[uid] = {"type": biz_type, "level": 1, "cash": 0, "debt": 0, "last_collect": int(time.time())}
        _save(BIZ_FILE, data)
    return True


def collect_biz(user_id: int):
    uid = _resolve(user_id)
    if uid is None:
        return {"error": "Пользователь не найден"}
    with _LOCK:
        data = _load(BIZ_FILE)
        if uid not in data:
            return {"error": "Бизнес не найден"}
        biz = data[uid]
        if not _valid_business(biz):
            return {"error": "Данные бизнеса повреждены"}
        if biz["debt"] > 0:
            return {"error": f"Бизнес заблокирован из-за долга ({biz['debt']} монет)! Оплатите налог."}
        now = int(time.time())
        elapsed = now - biz["last_collect"]
        if elapsed < COLLECT_COOLDOWN:
            remaining = COLLECT_COOLDOWN - elapsed
            hours = remaining // 3600
            minutes = (remaining % 3600) // 60
            return {"error": f"Прибыль еще не накопилась. Осталось: {hours} ч. {minutes} мин."}
        lvl_info = LEVEL_DATA[biz["level"]]
        income = lvl_info["income"]
        tax = int(income * TAX_RATE)
        income_after_tax = income - tax
        biz["last_collect"] = now
        if random.randint(1, 100) <= lvl_info["theft_chance"]:
            lost_cash = income_after_tax
            _save(BIZ_FILE, data)
            return {"theft": True, "lost_cash": lost_cash, "tax": tax}
        biz["cash"] += income_after_tax
        _save(BIZ_FILE, data)
        return {"success": True, "income": income_after_tax, "tax": tax, "cash": biz["cash"]}


def upgrade_biz(user_id: int):
    uid = _resolve(user_id)
    if uid is None:
        return {"error": "Пользователь не найден"}
    with _LOCK:
        data = _load(BIZ_FILE)
        if uid not in data:
            return {"error": "Бизнес не найден"}
        biz = data[uid]
        if not _valid_business(biz):
            return {"error": "Данные бизнеса повреждены"}
        level = biz["level"]
        if level >= MAX_LEVEL:
            return {"error": "Максимальный уровень!"}
        cost = LEVEL_DATA[level]["upgrade_cost"]
        return {"success": True, "cost": cost, "next_level": level + 1}


def apply_upgrade(user_id: int):
    uid = _resolve(user_id)
    if uid is None:
        return False
    with _LOCK:
        data = _load(BIZ_FILE)
        if uid not in data:
            return False
        biz = data[uid]
        if not _valid_business(biz):
            return False
        if biz["level"] >= MAX_LEVEL:
            return False
        biz["level"] += 1
        _save(BIZ_FILE, data)
    return True


def upgrade_biz_atomic(user_id: int):
    """Атомарно: списывает деньги и повышает уровень в одной критической секции."""
    from economy import remove_money, get_balance
    uid = _resolve(user_id)
    if uid is None:
        return {"error": "Пользователь не найден"}
    with _LOCK:
        data = _load(BIZ_FILE)
        if uid not in data:
            return {"error": "Бизнес не найден"}
        biz = data[uid]
        if not _valid_business(biz):
            return {"error": "Данные бизнеса повреждены"}
        level = biz["level"]
        if level >= MAX_LEVEL:
            return {"error": "Максимальный уровень!"}
        cost = LEVEL_DATA[level]["upgrade_cost"]
        if get_balance(uid) < cost:
            return {"error": f"❌ Нужно {cost} монет для прокачки!"}
        if not remove_money(uid, cost, "Прокачка бизнеса"):
            return {"error": f"❌ Не удалось списать {cost} монет."}
        biz["level"] = level + 1
        _save(BIZ_FILE, data)
        return {"success": True, "cost": cost, "next_level": level + 1}


def pay_tax(user_id: int):
    uid = _resolve(user_id)
    if uid is None:
        return False
    with _LOCK:
        data = _load(BIZ_FILE)
        if uid not in data:
            return False
        biz = data[uid]
        if not _valid_business(biz):
            return False
        if biz["debt"] <= 0:
            return "no_debt"
        return {"success": True, "debt": biz["debt"]}


def clear_debt(user_id: int):
    uid = _resolve(user_id)
    if uid is None:
        return False
    with _LOCK:
        data = _load(BIZ_FILE)
        if uid not in data:
            return False
        data[uid]["debt"] = 0
        _save(BIZ_FILE, data)
    return True


def pay_tax_atomic(user_id: int):
    """Атомарно: списывает деньги и обнуляет долг в одной критической секции."""
    from economy import remove_money, get_balance
    uid = _resolve(user_id)
    if uid is None:
        return {"error": "Пользователь не найден"}
    with _LOCK:
        data = _load(BIZ_FILE)
        if uid not in data:
            return {"error": "Бизнес не найден"}
        biz = data[uid]
        if not _valid_business(biz):
            return {"error": "Данные бизнеса повреждены"}
        if biz["debt"] <= 0:
            return "no_debt"
        debt = biz["debt"]
        if get_balance(uid) < debt:
            return {"error": f"❌ Недостаточно монет. Нужно {debt}."}
        if not remove_money(uid, debt, "Оплата налога"):
            return {"error": "❌ Не удалось списать деньги."}
        biz["debt"] = 0
        _save(BIZ_FILE, data)
        return {"success": True, "debt": debt}


def get_raid_cooldown(user_id: int) -> int:
    uid = _resolve(user_id)
    if uid is None:
        return RAID_COOLDOWN
    with _LOCK:
        data = _load(RAIDS_FILE)
        try:
            last_raid = int(data.get(uid, 0))
        except (ValueError, TypeError):
            return 0
        time_passed = int(time.time()) - last_raid
        if time_passed < RAID_COOLDOWN:
            return RAID_COOLDOWN - max(0, time_passed)
        return 0


def set_raid_cooldown(user_id: int):
    uid = _resolve(user_id)
    if uid is None:
        return False
    with _LOCK:
        data = _load(RAIDS_FILE)
        data[uid] = int(time.time())
        _save(RAIDS_FILE, data)
    return True


def raid_biz(attacker_id: int, target_id: int):
    attacker = _resolve(attacker_id)
    target = _resolve(target_id)
    if attacker is None or target is None:
        return {"error": "Пользователь не найден"}
    if attacker == target:
        return {"error": "Нельзя ограбить собственный бизнес"}
    with _LOCK:
        cooldown_data = _load(RAIDS_FILE)
        try:
            last_raid = int(cooldown_data.get(attacker, 0))
        except (ValueError, TypeError):
            last_raid = 0
        now = int(time.time())
        remaining = RAID_COOLDOWN - (now - last_raid)
        if remaining > 0:
            hours = remaining // 3600
            minutes = (remaining % 3600) // 60
            return {"error": f"Вы уже грабили за последние 24 часа. Осталось: {hours} ч. {minutes} мин."}
        data = _load(BIZ_FILE)
        if target not in data:
            return {"error": "Бизнес не найден"}
        biz = data[target]
        if not _valid_business(biz):
            return {"error": "Данные бизнеса повреждены"}
        if biz["cash"] <= 0:
            return {"error": "В кассе бизнеса нет денег"}
        lvl_info = LEVEL_DATA[biz["level"]]
        attempted_stolen = int(biz["cash"] * 0.20)
        cooldown_data[attacker] = now
        _save(RAIDS_FILE, cooldown_data)
        if random.randint(1, 100) <= lvl_info["raid_chance"]:
            stolen = attempted_stolen
            biz["cash"] -= stolen
            _save(BIZ_FILE, data)
            return {"success": True, "stolen": stolen}
        penalty = int(attempted_stolen * 0.07)
        return {"success": False, "penalty": penalty}

def seize_biz(user_id: int):
    """Конфискует бизнес игрока при нарушении условий кредитного договора."""
    uid = _resolve(user_id)
    if uid is None:
        return False
    with _LOCK:
        data = _load(BIZ_FILE)
        if uid not in data:
            return False
        data.pop(uid, None)
        _save(BIZ_FILE, data)
    return True
