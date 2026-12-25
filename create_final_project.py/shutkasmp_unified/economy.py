import json
import os
import time
import threading
import tempfile

DATA_FILE = "player_data.json"
ROLES_LIMIT_FILE = "roles_limit.json"
USERNAMES_FILE = "usernames.json"
ADMINS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "admins.json")

MONEY_DIR = "money"
BALANCES_FILE = os.path.join(MONEY_DIR, "balances.json")
FORBES_FILE = os.path.join(MONEY_DIR, "forbes.json")

MAX_BALANCE = 10 ** 15

_FILE_LOCK = threading.RLock()


def ensure_money_dir():
    os.makedirs(MONEY_DIR, exist_ok=True)


def _load_json(file, default=None):
    if default is None:
        default = {}
    with _FILE_LOCK:
        if not os.path.exists(file):
            return default.copy() if isinstance(default, (dict, list)) else default
        try:
            with open(file, "r", encoding="utf-8") as f:
                result = json.load(f)
            if isinstance(result, type(default)):
                return result
            return default.copy() if isinstance(default, (dict, list)) else default
        except (json.JSONDecodeError, OSError):
            try:
                backup = file + ".corrupt"
                if os.path.exists(file):
                    os.replace(file, backup)
            except OSError:
                pass
            return default.copy() if isinstance(default, (dict, list)) else default


def _save_json(file, data):
    directory = os.path.dirname(file)
    if directory:
        os.makedirs(directory, exist_ok=True)
    with _FILE_LOCK:
        temp_file = None
        try:
            fd, temp_file = tempfile.mkstemp(dir=directory or ".", suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=4)
                f.flush()
                os.fsync(f.fileno())
            os.replace(temp_file, file)
        finally:
            if temp_file and os.path.exists(temp_file):
                os.remove(temp_file)


def load_data() -> dict:
    return _load_json(DATA_FILE, {})


def save_data(data: dict):
    _save_json(DATA_FILE, data)


def update_player_username(user_id: int, username: str = None):
    uid = str(user_id)
    with _FILE_LOCK:
        data = load_data()
        if uid not in data or not isinstance(data.get(uid), dict):
            data[uid] = {"role": "🥉 Новичок", "history": [], "packs_sold": 0, "reg_status": "new"}
        data[uid]["username"] = username
        save_data(data)
        if username:
            save_username(user_id, username)
    return True


def load_balances() -> dict:
    ensure_money_dir()
    return _load_json(BALANCES_FILE, {})


def save_balances(data: dict):
    ensure_money_dir()
    _save_json(BALANCES_FILE, data)


def _normalize_username(username: str) -> str:
    return str(username).strip().lower().lstrip("@")


def get_id_by_username(username: str):
    if not username:
        return None
    normalized = _normalize_username(username)
    if not normalized:
        return None
    usernames = _load_json(USERNAMES_FILE, {})
    result = usernames.get(normalized)
    return str(result) if result is not None else None


def resolve_user_id(identifier):
    if identifier is None:
        return None
    value = str(identifier).strip()
    if not value:
        return None
    if value.isdigit():
        return value
    return get_id_by_username(value)


def save_username(user_id: int, username: str):
    if not username:
        return False
    uid = str(user_id)
    normalized = _normalize_username(username)
    if not normalized:
        return False
    with _FILE_LOCK:
        usernames = _load_json(USERNAMES_FILE, {})
        for name, saved_id in list(usernames.items()):
            if str(saved_id) == uid:
                del usernames[name]
        usernames[normalized] = uid
        _save_json(USERNAMES_FILE, usernames)
    return True


def get_player(user_id: int) -> dict:
    uid = str(user_id)
    with _FILE_LOCK:
        data = load_data()
        if uid not in data or not isinstance(data.get(uid), dict):
            data[uid] = {"role": "🥉 Новичок", "history": [], "packs_sold": 0, "reg_status": "new"}
            save_data(data)
        player = data[uid]
        if "balance" in player:
            old_balance = player.pop("balance", 0)
            save_data(data)
            try:
                old_balance = int(old_balance)
                if old_balance > 0:
                    add_money(uid, old_balance, "Миграция")
            except (ValueError, TypeError):
                pass
        return player


def get_reg_status(user_id: int) -> str:
    return get_player(user_id).get("reg_status", "new")


def set_reg_status(user_id: int, status: str):
    with _FILE_LOCK:
        data = load_data()
        uid = str(user_id)
        if uid not in data or not isinstance(data.get(uid), dict):
            data[uid] = {"role": "🥉 Новичок", "history": [], "packs_sold": 0, "reg_status": "new"}
        data[uid]["reg_status"] = status
        if status == "rejected":
            data[uid]["reject_time"] = int(time.time())
        save_data(data)


def get_reject_time(user_id: int) -> int:
    return get_player(user_id).get("reject_time", 0)


def set_invited_by(user_id: int, inviter_id: int):
    with _FILE_LOCK:
        data = load_data()
        uid = str(user_id)
        if uid not in data or not isinstance(data.get(uid), dict):
            data[uid] = {"role": "🥉 Новичок", "history": [], "packs_sold": 0, "reg_status": "new"}
        data[uid]["invited_by"] = int(inviter_id)
        save_data(data)


def get_and_clear_invited_by(user_id: int):
    with _FILE_LOCK:
        data = load_data()
        uid = str(user_id)
        if uid in data and isinstance(data[uid], dict) and "invited_by" in data[uid]:
            inviter = data[uid].pop("invited_by")
            save_data(data)
            return inviter
    return None


def get_balance(user_id) -> int:
    resolved = resolve_user_id(user_id)
    if resolved is None:
        return 0
    balances = load_balances()
    try:
        return int(balances.get(str(resolved), 0))
    except (ValueError, TypeError):
        return 0


def add_money(user_id, amount: int, reason: str = "Начисление"):
    resolved = resolve_user_id(user_id)
    if resolved is None:
        return False
    try:
        amount = int(amount)
    except (ValueError, TypeError):
        return False
    if amount <= 0:
        return False
    with _FILE_LOCK:
        balances = load_balances()
        uid = str(resolved)
        try:
            current = int(balances.get(uid, 0))
        except (ValueError, TypeError):
            current = 0
        new_balance = current + amount
        if new_balance > MAX_BALANCE:
            new_balance = MAX_BALANCE
        balances[uid] = new_balance
        save_balances(balances)
    return balances[uid]


def remove_money(user_id, amount: int, reason: str = "Списание") -> bool:
    resolved = resolve_user_id(user_id)
    if resolved is None:
        return False
    try:
        amount = int(amount)
    except (ValueError, TypeError):
        return False
    if amount <= 0:
        return False
    with _FILE_LOCK:
        balances = load_balances()
        uid = str(resolved)
        try:
            current = int(balances.get(uid, 0))
        except (ValueError, TypeError):
            return False
        if current < amount:
            return False
        balances[uid] = current - amount
        save_balances(balances)
    return True


def transfer_money(sender_id, receiver_id, amount: int) -> bool:
    sender = resolve_user_id(sender_id)
    receiver = resolve_user_id(receiver_id)
    if sender is None or receiver is None:
        return False
    if sender == receiver:
        return False
    try:
        amount = int(amount)
    except (ValueError, TypeError):
        return False
    if amount <= 0:
        return False
    with _FILE_LOCK:
        balances = load_balances()
        try:
            sender_balance = int(balances.get(sender, 0))
            receiver_balance = int(balances.get(receiver, 0))
        except (ValueError, TypeError):
            return False
        if sender_balance < amount:
            return False
        if receiver_balance + amount > MAX_BALANCE:
            return False
        balances[sender] = sender_balance - amount
        balances[receiver] = receiver_balance + amount
        save_balances(balances)
    return True


def get_role(user_id: int) -> str:
    return get_player(user_id).get("role", "🥉 Новичок")


def set_role(user_id: int, role: str):
    with _FILE_LOCK:
        data = load_data()
        uid = str(user_id)
        if uid not in data or not isinstance(data.get(uid), dict):
            data[uid] = {"role": "🥉 Новичок", "history": [], "packs_sold": 0, "reg_status": "new"}
        data[uid]["role"] = role
        save_data(data)


def del_role(user_id: int):
    with _FILE_LOCK:
        data = load_data()
        uid = str(user_id)
        if uid not in data or not isinstance(data.get(uid), dict):
            return False
        current_role = data[uid].get("role", "🥉 Новичок")
        if current_role == "🥉 Новичок":
            return False
        data[uid].setdefault("history", [])
        data[uid]["history"].append(current_role)
        data[uid]["role"] = "🥉 Новичок"
        save_data(data)
    return True


def get_history(user_id: int) -> list:
    return get_player(user_id).get("history", [])


def get_top_players(limit=10) -> list:
    try:
        limit = max(0, int(limit))
    except (ValueError, TypeError):
        limit = 10
    balances = load_balances()

    def _safe_int(v):
        try:
            return int(v)
        except (ValueError, TypeError):
            return 0

    sorted_players = sorted(balances.items(), key=lambda x: _safe_int(x[1]), reverse=True)
    result = []
    for uid, balance in sorted_players[:limit]:
        if not str(uid).isdigit():
            continue
        result.append((str(uid), {"balance": _safe_int(balance), "role": get_role(int(uid))}))
    return result


def add_pack_sold(user_id: int):
    with _FILE_LOCK:
        data = load_data()
        uid = str(user_id)
        if uid not in data or not isinstance(data.get(uid), dict):
            data[uid] = {"role": "🥉 Новичок", "history": [], "packs_sold": 0, "reg_status": "new"}
        data[uid]["packs_sold"] = int(data[uid].get("packs_sold", 0)) + 1
        save_data(data)


def get_packs_sold(user_id: int) -> int:
    return get_player(user_id).get("packs_sold", 0)


def get_role_purchases(role_name: str) -> int:
    data = _load_json(ROLES_LIMIT_FILE, {})
    try:
        return int(data.get(role_name, 0))
    except (ValueError, TypeError):
        return 0


def add_role_purchase(role_name: str):
    with _FILE_LOCK:
        data = _load_json(ROLES_LIMIT_FILE, {})
        data[role_name] = int(data.get(role_name, 0)) + 1
        _save_json(ROLES_LIMIT_FILE, data)


def load_admins() -> set:
    data = _load_json(ADMINS_FILE, [])
    return {str(uid) for uid in data}


def save_admins(admins: set):
    normalized = {str(uid) for uid in admins}
    _save_json(ADMINS_FILE, sorted(normalized))


def add_admin_db(user_id: int):
    with _FILE_LOCK:
        admins = load_admins()
        admins.add(str(user_id))
        save_admins(admins)


def remove_admin_db(user_id: int):
    with _FILE_LOCK:
        admins = load_admins()
        uid = str(user_id)
        if uid not in admins:
            return False
        admins.remove(uid)
        save_admins(admins)
        return True


def load_forbes() -> dict:
    ensure_money_dir()
    return _load_json(FORBES_FILE, {})


def save_forbes(data: dict):
    ensure_money_dir()
    _save_json(FORBES_FILE, data)


def join_forbes(user_id: int, cost: int):
    resolved = resolve_user_id(user_id)
    if resolved is None:
        return False
    try:
        cost = int(cost)
    except (ValueError, TypeError):
        return False
    if cost <= 0:
        return False
    with _FILE_LOCK:
        balances = load_balances()
        uid = str(resolved)
        try:
            current = int(balances.get(uid, 0))
        except (ValueError, TypeError):
            return False
        if current < cost:
            return False
        data = load_forbes()
        balances[uid] = current - cost
        data[uid] = int(time.time()) + (30 * 86400)
        save_balances(balances)
        save_forbes(data)
    return True


def get_forbes_players() -> list:
    with _FILE_LOCK:
        data = load_forbes()
        now = int(time.time())
        valid = []
        for uid, expire in list(data.items()):
            try:
                if now > int(expire):
                    del data[uid]
                else:
                    valid.append(uid)
            except (ValueError, TypeError):
                del data[uid]
        save_forbes(data)
        balances = load_balances()

        def _safe_int(v):
            try:
                return int(v)
            except (ValueError, TypeError):
                return 0

        valid.sort(key=lambda x: _safe_int(balances.get(x, 0)), reverse=True)
    return valid