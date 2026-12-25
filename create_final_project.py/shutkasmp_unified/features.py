import json
import os
import time
import random
import threading
import logging

from economy import get_balance, add_money, remove_money, transfer_money as economy_transfer_money, MAX_BALANCE

DEPOSITS_FILE = "deposits.json"
CREDITS_FILE = "credits.json"
CLANS_FILE = "clans.json"
DAILY_FILE = "daily.json"
QUESTS_FILE = "quests_data.json"
QUESTS_CONFIG = "quests.json"

_FEATURES_LOCK = threading.RLock()


def _load(file):
    if not os.path.exists(file):
        return {}
    try:
        with open(file, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        try:
            os.replace(file, file + ".corrupt")
        except OSError:
            pass
        return {}


def _save(file, data):
    temp = file + ".tmp"
    try:
        with open(temp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=4)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, file)
    finally:
        if os.path.exists(temp):
            try:
                os.remove(temp)
            except OSError:
                pass


def load_quests_config():
    return _load(QUESTS_CONFIG)


def get_quest_data(uid):
    data = _load(QUESTS_FILE)
    uid = str(uid)
    quests_config = load_quests_config()
    if uid not in data:
        data[uid] = {branch: {"level_idx": 0, "progress": 0} for branch in quests_config}
        _save(QUESTS_FILE, data)
    return data[uid]


def add_quest_progress(uid, branch, amount):
    quests_config = load_quests_config()
    if branch not in quests_config:
        return
    data = _load(QUESTS_FILE)
    uid = str(uid)
    if uid not in data:
        data[uid] = {b: {"level_idx": 0, "progress": 0} for b in quests_config}
    if branch not in data[uid]:
        data[uid][branch] = {"level_idx": 0, "progress": 0}
    q = data[uid][branch]
    levels = quests_config[branch].get("levels", [])
    reqs = quests_config[branch].get("reqs", [])
    max_idx = len(levels) - 1
    if max_idx < 0 or q.get("level_idx", 0) > max_idx:
        return
    q["progress"] = q.get("progress", 0) + amount
    while q["level_idx"] <= max_idx:
        idx = q["level_idx"]
        if idx >= len(reqs):
            break
        req = reqs[idx]
        if q["progress"] < req:
            break
        q["progress"] -= req
        q["level_idx"] += 1
        if q["level_idx"] > max_idx:
            add_money(int(uid), 500000, f"Звание {quests_config[branch]['champ_title']}")
            break
    _save(QUESTS_FILE, data)


def get_champions(uid):
    quests_config = load_quests_config()
    data = _load(QUESTS_FILE).get(str(uid), {})
    champs = []
    for branch, quest in data.items():
        if branch in quests_config:
            levels_count = len(quests_config[branch].get("levels", []))
            if quest.get("level_idx", 0) >= levels_count:
                champs.append(quests_config[branch]["champ_title"])
    return champs


def add_invite_progress(uid):
    add_quest_progress(uid, "inviter", 1)


def get_total_deposits():
    data = _load(DEPOSITS_FILE)
    total = 0
    for d in data.values():
        if isinstance(d, dict):
            try:
                total += int(d.get("amount", 0))
            except (ValueError, TypeError):
                continue
    return total


def get_total_loans():
    data = _load(CREDITS_FILE)
    total = 0
    for c in data.values():
        if isinstance(c, dict):
            try:
                total += int(c.get("remaining_debt", c.get("debt", 0)))
            except (ValueError, TypeError):
                continue
    return total


def get_current_interest_rate():
    total_dep = get_total_deposits()
    total_loans = get_total_loans()
    if total_dep > 0 and total_loans > total_dep * 0.30:
        return 0.10, True
    return 0.05, False


def get_deposit(uid):
    data = _load(DEPOSITS_FILE)
    uid = str(uid)
    if uid not in data or not isinstance(data[uid], dict):
        data[uid] = {"amount": 0, "last_update": time.time()}
        _save(DEPOSITS_FILE, data)
    rate, _ = get_current_interest_rate()
    weeks_passed = int((time.time() - data[uid]["last_update"]) / 604800)
    if weeks_passed > 0 and data[uid]["amount"] > 0:
        interest = int(data[uid]["amount"] * rate * weeks_passed)
        data[uid]["amount"] += interest
        data[uid]["last_update"] += weeks_passed * 604800
        _save(DEPOSITS_FILE, data)
    return data[uid]["amount"]


def deposit_money(uid, amount):
    try:
        amount = int(amount)
    except (TypeError, ValueError):
        return False
    if amount <= 0:
        return False
    key = str(uid)
    with _FEATURES_LOCK:
        if not remove_money(uid, amount, "Депозит"):
            return False
        try:
            current = get_deposit(uid)
            # Перечитываем после get_deposit: он мог начислить проценты и
            # обновить last_update. Использование старого снимка дублировало проценты.
            data = _load(DEPOSITS_FILE)
            entry = data.get(key, {})
            data[key] = {
                "amount": int(current) + amount,
                "last_update": entry.get("last_update", time.time()),
            }
            _save(DEPOSITS_FILE, data)
        except Exception:
            # Не оставляем списанные монеты без записи депозита.
            logging.exception("Не удалось сохранить депозит пользователя %s", uid)
            add_money(uid, amount, "Возврат: ошибка пополнения депозита")
            return False
    try:
        add_quest_progress(uid, "banker", amount)
    except Exception:
        pass
    return True


def withdraw_deposit(uid):
    key = str(uid)
    with _FEATURES_LOCK:
        current = get_deposit(uid)
        if current <= 0:
            return 0
        data = _load(DEPOSITS_FILE)
        old_entry = dict(data.get(key, {"amount": current, "last_update": time.time()}))
        data[key] = {"amount": 0, "last_update": old_entry.get("last_update", time.time())}
        try:
            _save(DEPOSITS_FILE, data)
        except Exception:
            raise
        try:
            credited = add_money(int(uid), current, "Снятие депозита")
            if credited is False:
                raise RuntimeError("Не удалось зачислить депозит")
        except Exception:
            logging.exception("Не удалось зачислить снятый депозит пользователя %s", uid)
            rollback = _load(DEPOSITS_FILE)
            rollback[key] = old_entry
            _save(DEPOSITS_FILE, rollback)
            return 0
        return current


def _normalize_credit(credit):
    if not isinstance(credit, dict):
        return None
    if "remaining_debt" not in credit:
        old_debt = int(credit.get("debt", 0))
        credit["initial_amount"] = int(round(old_debt / 1.10))
        credit["remaining_debt"] = old_debt
        credit["paid_so_far"] = 0
        credit.setdefault("time", time.time())
        credit.setdefault("defaulted", False)
        credit.setdefault("bad_history", "")
    credit.setdefault("initial_amount", credit.get("remaining_debt", 0))
    credit.setdefault("paid_so_far", 0)
    credit.setdefault("time", time.time())
    credit.setdefault("defaulted", False)
    credit.setdefault("bad_history", "")
    credit["debt"] = credit["remaining_debt"]
    return credit


def get_user_credit(uid, username=None):
    data = _load(CREDITS_FILE)
    key = str(uid)
    credit = data.get(key)
    if not credit:
        return 0
    credit = _normalize_credit(credit)
    should_default = False
    try:
        age = max(0, time.time() - float(credit.get("time", time.time())))
        initial = int(credit.get("initial_amount", 0))
        paid = int(credit.get("paid_so_far", 0))
    except (TypeError, ValueError):
        age, initial, paid = 0, 0, 0
    if not credit.get("defaulted") and age >= 30 * 86400 and paid < (initial / 2):
        credit["defaulted"] = True
        credit["bad_history"] = (
            f"Просрочка: за 30 дней выплачено {paid} из необходимых "
            f"{(initial + 1) // 2} монет. Кредитная история испорчена."
        )
        should_default = True
    data[key] = credit
    _save(CREDITS_FILE, data)
    if should_default:
        try:
            import business
            business.seize_biz(uid)
        except Exception:
            logging.exception("Не удалось конфисковать бизнес при дефолте кредита пользователя %s", uid)
    return credit


def take_credit(uid, amount):
    try:
        amount = int(amount)
    except (TypeError, ValueError):
        return False, "Сумма должна быть целым числом."
    if amount > 50000:
        return False, "Максимальная сумма кредита: 50000"
    if amount <= 0:
        return False, "Сумма должна быть больше 0."
    key = str(uid)
    with _FEATURES_LOCK:
        data = _load(CREDITS_FILE)
        existing = data.get(key)
        if existing:
            existing = _normalize_credit(existing)
            if existing and existing.get("remaining_debt", 0) > 0:
                return False, "У вас уже есть непогашенный кредит!"
        current_balance = get_balance(uid)
        if current_balance + amount > MAX_BALANCE:
            return False, "Баланс достиг максимального значения, кредит такого размера зачислить нельзя."
        credited = add_money(int(uid), amount, "Получение кредита")
        if credited is False:
            return False, "Не удалось зачислить кредит. Попробуйте позже."
        debt = int(round(amount * 1.10))
        data[key] = {
            "initial_amount": amount,
            "remaining_debt": debt,
            "paid_so_far": 0,
            "debt": debt,
            "time": time.time(),
            "defaulted": False,
            "bad_history": ""
        }
        try:
            _save(CREDITS_FILE, data)
        except Exception:
            logging.exception("Не удалось сохранить кредит пользователя %s", uid)
            remove_money(int(uid), amount, "Возврат: ошибка оформления кредита")
            return False, "Не удалось сохранить кредит. Начисление отменено."
    try:
        add_quest_progress(uid, "creditor", amount)
    except Exception:
        pass
    return True, f"Вы взяли {amount} монет. К возврату: {debt} монет."


def pay_credit(uid, amount: int):
    try:
        amount = int(amount)
    except (TypeError, ValueError):
        return False, "Сумма должна быть целым числом."
    key = str(uid)
    with _FEATURES_LOCK:
        data = _load(CREDITS_FILE)
        if key not in data:
            return False, "У вас нет активных кредитов."
        credit = _normalize_credit(data[key])
        if credit.get("defaulted"):
            return False, "Кредит уже испорчен — оплата невозможна."
        if amount <= 0:
            return False, "Сумма должна быть больше 0."
        debt = int(credit["remaining_debt"])
        if amount > debt:
            return False, f"Сумма больше долга ({debt} монет)."
        if not remove_money(int(uid), amount, "Погашение кредита"):
            return False, f"У вас недостаточно средств. Нужно {amount} монет."
        credit["remaining_debt"] -= amount
        credit["debt"] = credit["remaining_debt"]
        credit["paid_so_far"] += amount
        if credit["remaining_debt"] <= 0:
            del data[key]
            success_message = "🎉 Кредит полностью погашен!"
        else:
            data[key] = credit
            success_message = f"Оплачено {amount}. Остаток долга: {credit['remaining_debt']} монет."
        try:
            _save(CREDITS_FILE, data)
        except Exception:
            logging.exception("Не удалось сохранить погашение кредита пользователя %s", uid)
            add_money(int(uid), amount, "Возврат: ошибка погашения кредита")
            return False, "Не удалось сохранить оплату. Деньги возвращены." 
        return True, success_message


def claim_daily(uid):
    key = str(uid)
    with _FEATURES_LOCK:
        data = _load(DAILY_FILE)
        last_claim = float(data.get(key, 0) or 0)
        now = time.time()
        if now - last_claim < 86400:
            return False, 0, int(86400 - (now - last_claim))
        reward = random.randint(1500, 3500)
        credited = add_money(int(uid), reward, "Ежедневный бонус")
        if credited is False:
            return False, 0, 0
        data[key] = now
        try:
            _save(DAILY_FILE, data)
        except Exception:
            logging.exception("Не удалось сохранить ежедневную награду пользователя %s", uid)
            remove_money(int(uid), reward, "Возврат: ошибка ежедневной награды")
            return False, 0, 0
    try:
        add_quest_progress(uid, "grinder", 1)
    except Exception:
        pass
    return True, reward, 0


def play_casino(uid, amount):
    if amount < 100:
        return "min", 0
    if not remove_money(uid, amount, "Ставка в казино"):
        return "no_money", 0
    add_quest_progress(uid, "gambler", amount)
    roll = random.choices([1, 2, 3, 4, 5, 6], weights=[18, 18, 18, 18, 4, 4], k=1)[0]
    if roll in (5, 6):
        win = amount * 2
        add_money(uid, win, "Выигрыш в казино")
        return f"win_{roll}", win
    return f"lose_{roll}", 0


def create_clan(uid, name):
    try:
        uid = int(uid)
    except (TypeError, ValueError):
        return False, "Не удалось определить пользователя."
    name = str(name or "").strip()
    if not name:
        return False, "Название клана не может быть пустым."
    with _FEATURES_LOCK:
        data = _load(CLANS_FILE)
        if get_clan(uid):
            return False, "Вы уже состоите в клане!"
        if any(str(clan.get("name", "")).strip().casefold() == name.casefold() for clan in data.values() if isinstance(clan, dict)):
            return False, "Клан с таким названием уже существует!"
        if not remove_money(uid, 50000, "Создание клана"):
            return False, "Недостаточно монет! Создание клана стоит 50,000."
        data[str(uid)] = {"name": name, "leader": uid, "members": [uid], "bank": 0}
        try:
            _save(CLANS_FILE, data)
        except Exception:
            logging.exception("Не удалось сохранить клан пользователя %s", uid)
            add_money(uid, 50000, "Возврат: ошибка создания клана")
            return False, "Не удалось сохранить клан. 50,000 монет возвращены."
    return True, f"Клан '{name}' успешно создан!"


def get_clan(uid):
    data = _load(CLANS_FILE)
    uid = str(uid)
    for clan in data.values():
        members = [str(member) for member in clan.get("members", [])]
        if uid in members:
            return clan
    return None


def join_clan(uid, clan_name: str):
    try:
        uid = int(uid)
    except (TypeError, ValueError):
        return False, "Не удалось определить пользователя."
    clan_name = str(clan_name or "").strip()
    if not clan_name:
        return False, "Укажи название клана."
    with _FEATURES_LOCK:
        data = _load(CLANS_FILE)
        if get_clan(uid):
            return False, "Вы уже состоите в клане!"
        for clan in data.values():
            if not isinstance(clan, dict) or str(clan.get("name", "")).strip().casefold() != clan_name.casefold():
                continue
            members = clan.setdefault("members", [])
            if str(uid) in [str(member) for member in members]:
                return False, "Вы уже в этом клане."
            if len(members) >= 20:
                return False, "Клан переполнен (макс. 20)."
            members.append(uid)
            _save(CLANS_FILE, data)
            return True, f"Ты вступил в клан «{clan['name']}»!"
    return False, f"Клан «{clan_name}» не найден."


def transfer_money(sender_id, target_id, amount):
    try:
        amount = int(amount)
    except (TypeError, ValueError):
        return False
    if amount <= 0 or not economy_transfer_money(sender_id, target_id, amount):
        return False
    try:
        add_quest_progress(sender_id, "philanthropist", amount)
    except Exception:
        pass
    return True

