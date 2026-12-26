import os
import sys
import random
import datetime
import hmac
import html
import time
import re
import json
import logging
import tempfile
import threading
from collections import OrderedDict
from typing import Optional, Dict, Any

# --- ИМПОРТЫ AIОGRAM ---
from aiogram import Bot, Dispatcher, F, Router, BaseMiddleware
from aiogram.filters import Command, CommandObject, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton,
    LabeledPrice, PreCheckoutQuery, ChatPermissions, ChatJoinRequest
)
from aiogram.exceptions import TelegramBadRequest, TelegramServerError

# --- ИМПОРТ НАСТРОЕК ---
from config import (
    BOT_TOKEN, ADMIN_GROUP_ID, GENERAL_CHAT_ID, ADMIN_PASSWORD, CREATOR_ID,
    KASPI_NUMBER, KASPI_NAME, SERVER_LINK, SERVER_IP, SERVER_PORT, SERVER_PORTPC
)

# --- ИМПОРТ МОДУЛЕЙ БОТА ---
try:
    from questions import find_answer
    from economy import *
    import moderation
    import market
    import business
    import features
    import events
    import board
    import api as api_server
    from logger import log_action, get_logs, log_player_action, search_player_history
except ImportError as e:
    print(f"❌ ОШИБКА ИМПОРТА: {e}")
    print("Убедись, что все файлы (economy.py, market.py и т.д.) лежат в той же папке!")

    def find_answer(*args):
        return None

    def log_action(*args):
        pass

    def get_logs(*args):
        return []

    def log_player_action(*args):
        pass

    def search_player_history(*args):
        return []

# --- НАСТРОЙКА ЛОГГИРОВАНИЯ ---
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')
logger = logging.getLogger("ShutkaSMP_Bot")

# --- ИНИЦИАЛИЗАЦИЯ РОУТЕРА ---
router = Router()


# --- MIDDLEWARE ДЛЯ СОХРАНЕНИЯ ЮЗЕРНЕЙМОВ ---
class UsernameSaveMiddleware(BaseMiddleware):
    async def __call__(self, handler, event, data):
        user = getattr(event, "from_user", None)
        if user:
            update_player_username(user.id, user.username)
        return await handler(event, data)


router.message.outer_middleware(UsernameSaveMiddleware())
router.callback_query.outer_middleware(UsernameSaveMiddleware())

# --- КОНСТАНТЫ И ДАННЫЕ ---
SHOP_ROLES = {
    "🥉 Новичок": {"price": 5000, "limit": 0},
    "🥈 Боец": {"price": 15000, "limit": 0},
    "🥇 Ветеран": {"price": 50000, "limit": 0},
    "🔥 Крутой": {"price": 100000, "limit": 0},
    "💎 Богач": {"price": 250000, "limit": 0},
    "🦅 Элита": {"price": 500000, "limit": 0},
    "🚀 Легенда": {"price": 5000000, "limit": 0},
    "💎 ВЕЛИКИЙ СПОНСОР": {"price": 10000000, "limit": 10}
}
SHOP_ROLES_LIST = list(SHOP_ROLES.keys())

ALL_ROLES = [
    "🥉 Новичок", "🥈 Боец", "🥇 Ветеран", "🔥 Крутой", "💎 Богач", "🦅 Элита",
    "🚀 Легенда", "💎 ВЕЛИКИЙ СПОНСОР", "⚖️ Торговец", "👑 Медиа", "🛡 Админ",
    "⭐ Старший Админ", "👑 Создатель", "🤝 Помощник", "⚙️ Тех. Админ"
]


# --- ЗАГРУЗКА АДМИНОВ ---
def load_admins():
    try:
        with open("admins.json", "r", encoding="utf-8") as f:
            data = json.load(f)
            return data.get("admins", []) if isinstance(data, dict) else []
    except FileNotFoundError:
        return [CREATOR_ID]
    except Exception:
        return [CREATOR_ID]


admins = {str(admin_id) for admin_id in load_admins()}

# --- БАЗЫ ДАННЫХ ОЖИДАНИЙ ---
waiting_for_kaspi_check = OrderedDict()
processed_market_confirmations = OrderedDict()
processed_duels = OrderedDict()
user_spam_db = {}
user_current_theme = OrderedDict()
casino_cooldown = OrderedDict()
CASINO_COOLDOWN = 20
PAYMENT_DB_PATH = "processed_payments.json"
MAX_TRACKED = 2000
MAX_THEME_ENTRIES = 5000
ADMIN_LOGIN_ATTEMPTS = {}
ADMIN_LOGIN_MAX_ATTEMPTS = 5
ADMIN_LOGIN_LOCK_SECONDS = 15 * 60


def _trim_ordered(container: OrderedDict, max_size: int = MAX_TRACKED):
    while len(container) > max_size:
        container.popitem(last=False)


def _mark_processed(container: OrderedDict, key, max_size: int = MAX_TRACKED):
    container[key] = time.time()
    _trim_ordered(container, max_size)


def _is_processed(container: OrderedDict, key) -> bool:
    return key in container


def load_processed_payments():
    try:
        with open(PAYMENT_DB_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {"stars": [], "kaspi": []}
    except FileNotFoundError:
        return {"stars": [], "kaspi": []}
    except (json.JSONDecodeError, OSError):
        logging.exception("Не удалось прочитать журнал платежей")
        try:
            os.replace(PAYMENT_DB_PATH, PAYMENT_DB_PATH + ".corrupt")
        except OSError:
            pass
        return {"stars": [], "kaspi": []}


def save_processed_payments(data):
    temp_path = PAYMENT_DB_PATH + ".tmp"
    try:
        with open(temp_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp_path, PAYMENT_DB_PATH)
    finally:
        if os.path.exists(temp_path):
            os.remove(temp_path)


VIP_DB_PATH = "vip_members.json"
PAYMENT_HISTORY_PATH = "payments_history.json"


def _load_json_dict(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            value = json.load(f)
            return value if isinstance(value, dict) else {}
    except FileNotFoundError:
        return {}
    except (json.JSONDecodeError, OSError):
        logging.exception("Не удалось прочитать %s", path)
        try:
            os.replace(path, path + ".corrupt")
        except OSError:
            pass
        return {}


def _save_json_dict(path, data):
    temp = path + ".tmp"
    try:
        with open(temp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            try:
                os.remove(temp)
            except OSError:
                pass


def record_payment(user_id, amount, currency, source, payment_id):
    history = _load_json_dict(PAYMENT_HISTORY_PATH)
    history.setdefault("payments", [])
    history["payments"].append({
        "user_id": str(user_id), "amount": int(amount), "currency": str(currency),
        "source": str(source), "payment_id": str(payment_id), "confirmed_at": int(time.time())
    })
    _save_json_dict(PAYMENT_HISTORY_PATH, history)


def grant_vip_if_eligible(user_id, amount, currency, source, payment_id):
    eligible = (currency == "XTR" and int(amount) >= 100) or (currency == "KZT" and int(amount) >= 1000)
    if not eligible:
        return False
    vip = _load_json_dict(VIP_DB_PATH)
    users = vip.setdefault("users", {})
    users[str(user_id)] = {
        "active": True, "source": str(source), "amount": int(amount),
        "currency": str(currency), "payment_id": str(payment_id), "granted_at": int(time.time())
    }
    _save_json_dict(VIP_DB_PATH, vip)
    return True


def is_vip(user_id):
    return bool(_load_json_dict(VIP_DB_PATH).get("users", {}).get(str(user_id), {}).get("active"))


REJECTIONS_DB_PATH = "registration_rejections.json"


def load_rejections():
    try:
        with open(REJECTIONS_DB_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except (json.JSONDecodeError, OSError):
        logging.exception("Не удалось прочитать журнал отклонённых заявок")
        try:
            os.replace(REJECTIONS_DB_PATH, REJECTIONS_DB_PATH + ".corrupt")
        except OSError:
            pass
        return {}


def save_rejections(data):
    temp_path = REJECTIONS_DB_PATH + ".tmp"
    try:
        with open(temp_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp_path, REJECTIONS_DB_PATH)
    finally:
        if os.path.exists(temp_path):
            os.remove(temp_path)


# --- STATES ---
class RegForm(StatesGroup):
    q1 = State(); q2 = State(); q3 = State(); q4 = State(); q5 = State()
    q6 = State(); q7 = State(); q8 = State(); q9 = State(); q10 = State()
    q11 = State()


class CustomStarsForm(StatesGroup):
    waiting_amount = State()


class AdminGiveMoney(StatesGroup):
    waiting_data = State()


class AdminSetRole(StatesGroup):
    waiting_target = State()
    waiting_choice = State()


class SupportForm(StatesGroup):
    waiting_question = State()


class KaspiAdminForm(StatesGroup):
    waiting_amount = State()


class SellForm(StatesGroup):
    waiting_item_name = State()
    waiting_price = State()
    waiting_packs_count = State()


class BuyCustomForm(StatesGroup):
    waiting_count = State()


class BizForm(StatesGroup):
    waiting_type = State()
    waiting_raid_id = State()


class CharacterHistoryForm(StatesGroup):
    waiting_text = State()
    waiting_photo = State()


class BoardForm(StatesGroup):
    waiting_title = State()
    waiting_text = State()
    waiting_comment = State()


CHARACTER_HISTORY_PATH = "character_histories.json"


def load_character_histories():
    try:
        with open(CHARACTER_HISTORY_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
            if not isinstance(data, dict):
                raise ValueError("Формат character_histories.json должен быть объектом JSON")
            return data
    except FileNotFoundError:
        return {}
    except (json.JSONDecodeError, OSError, ValueError):
        try:
            os.replace(CHARACTER_HISTORY_PATH, CHARACTER_HISTORY_PATH + ".corrupt")
        except OSError:
            pass
        return {}


def save_character_histories(data):
    temp_path = CHARACTER_HISTORY_PATH + ".tmp"
    try:
        with open(temp_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp_path, CHARACTER_HISTORY_PATH)
    finally:
        if os.path.exists(temp_path):
            os.remove(temp_path)


def get_character_history(user_id):
    return load_character_histories().get(str(user_id))


def set_character_history(user_id, history_text, photo_id=None):
    histories = load_character_histories()
    histories[str(user_id)] = {
        "text": history_text,
        "photo": photo_id,
        "updated_at": datetime.datetime.now().strftime("%d.%m.%Y %H:%M")
    }
    save_character_histories(histories)


def escape_markdown(text) -> str:
    return re.sub(r"([_*`\[\]])", r"\\\1", str(text))


def resolve_user_id(text: str) -> int:
    if text is None:
        return None
    text = str(text).strip().lstrip("@")
    if not text:
        return None
    if text.isdigit():
        return int(text)
    user_id = get_id_by_username(text)
    if user_id is None:
        return None
    try:
        return int(user_id)
    except (TypeError, ValueError):
        return None


def parse_time(time_str: str) -> int:
    if not time_str:
        return 600
    match = re.match(r"(\d+)([mhd])", time_str.lower())
    if not match:
        return 600
    val, unit = int(match.group(1)), match.group(2)
    if unit == 'm':
        return val * 60
    if unit == 'h':
        return val * 3600
    if unit == 'd':
        return val * 86400
    return 600


def parse_punishment_text(text: str):
    if not text:
        return "Без причины", "(не указано)"
    match = re.search(r'\((.*?)\)', text)
    if match:
        return text.replace(match.group(0), '').strip(), f"({match.group(1)})"
    parts = text.split(maxsplit=1)
    return (parts[0] if parts else "Без причины"), f"({parts[1] if len(parts) > 1 else parts[0]})"


def is_admin(user_id: int) -> bool:
    try:
        uid = str(int(user_id))
    except (TypeError, ValueError):
        return False
    return uid in {str(admin_id) for admin_id in admins} or uid == str(CREATOR_ID)


def check_approved(user_id: int) -> bool:
    return is_admin(user_id) or get_reg_status(user_id) == "approved"


# --- СПРАВОЧНИК КОМАНД ---
HELP_TEXT = (
    "📚 **СПРАВОЧНИК БОТА**\n"
    "━━━━━━━━━━━━━━━━━━\n"
    "Выбери раздел кнопкой ниже. Для инструкции по одной команде напиши, например, /help profile.\n\n"
    "👤 Профиль и информация\n"
    "💰 Деньги и экономика\n"
    "🛒 Магазин и торговля\n"
    "🏰 Бизнес, кланы и активности\n"
    "📜 Истории и обращения\n"
    "🛡 Администраторам: /adminhelp"
)

HELP_SECTIONS = {
    "profile": "👤 **РАЗДЕЛ 1. ПРОФИЛЬ И ИНФОРМАЦИЯ**\n━━━━━━━━━━━━━━━━━━\n/start — запуск и главное меню.\n/profile — открыть свой профиль.\n/balance — баланс и статус.\n/top — рейтинг игроков.\n/forbes — книга Форбс.\n/rules — правила сервера.\n/ip — адрес и порт сервера.\n/100 — общая цель сервера.",
    "economy": "💰 **РАЗДЕЛ 2. ДЕНЬГИ И ЭКОНОМИКА**\n━━━━━━━━━━━━━━━━━━\n/daily — ежедневный бонус.\n/pay ID сумма — перевести монеты.\n/deposit — депозит.\n/withdraw — снять деньги с депозита.\n/credit — действия с кредитом.\n/mycredit — посмотреть свой кредит.\n/paycredit сумма — погасить кредит.\n/casino — казино.\n/donate — информация о донате.",
    "trade": "🛒 **РАЗДЕЛ 3. МАГАЗИН И ТОРГОВЛЯ**\n━━━━━━━━━━━━━━━━━━\n/shop — магазин званий.\n/market — рынок игроков.\n/sell — выставить товар на продажу.\n/myitems — свои объявления на рынке.\n/delitem ID — снять своё объявление с рынка.",
    "activities": "🏰 **РАЗДЕЛ 4. БИЗНЕС, КЛАНЫ И АКТИВНОСТИ**\n━━━━━━━━━━━━━━━━━━\n/biz — меню бизнеса.\n/clan — меню кланов.\n/duel — денежная дуэль: ответь на сообщение игрока и напиши /duel сумма.\n/quests — задания и прогресс.\n/champions — титулы чемпионов.\n/board — доска объявлений: обсуждения и предложения об удалении.",
    "stories": "📜 **РАЗДЕЛ 5. ИСТОРИИ И ОБРАЩЕНИЯ**\n━━━━━━━━━━━━━━━━━━\n/charhistory — посмотреть свою историю персонажа.\n/setcharhistory — самостоятельно создать или изменить свою историю.\n/charhistory ID — история другого игрока (только администрация).\n/support — написать в поддержку.\n/helpban текст — обращение по обжалованию.\n/cancel — отменить текущий ввод.\n\n✍️ **КАК ДОБАВИТЬ СВОЮ ИСТОРИЮ**\nИстория персонажа запрашивается автоматически в конце анкеты. Её также можно в любой момент создать или изменить самостоятельно командой /setcharhistory (без аргументов). Затем отправь текст и фото или /skip. Администратор может изменить историю другого игрока через /setcharhistory ID.",
    "help": "🧭 **РАЗДЕЛ 6. ПОМОЩЬ**\n━━━━━━━━━━━━━━━━━━\n/help — открыть справочник разделов.\n/help profile — инструкция по профилю.\n/help pay — инструкция по переводу монет.\n/cancel — отменить действие.\n/adminhelp — справка для администрации."
}

HELP_DETAILS = {
    "start": "🚀 **/start — запуск бота**\nЗапускает бота. При первом запуске предлагает регистрацию, а после одобрения показывает меню.",
    "profile": "👤 **/profile — профиль**\nОткрывает твой профиль: ID, статус, баланс и кнопки дополнительных разделов.",
    "balance": "💰 **/balance — баланс**\nПоказывает твой баланс и игровой статус.",
    "top": "🏆 **/top — рейтинг**\nПоказывает рейтинг игроков по богатству.",
    "forbes": "📖 **/forbes — книга Форбс**\nПоказывает список богатых игроков.",
    "rules": "📜 **/rules — правила**\nПоказывает правила сервера. Также работает /rule.",
    "rule": "📜 **/rule — правила**\nПоказывает правила сервера. Также работает /rules.",
    "ip": "🎮 **/ip — IP сервера**\nПоказывает адрес и порт сервера.",
    "100": "🎯 **/100 — общая цель**\nПоказывает общую цель сервера. Также работает /goal.",
    "goal": "🎯 **/goal — общая цель**\nПоказывает общую цель сервера. Также работает /100.",
    "daily": "🎁 **/daily — ежедневный бонус**\nЗабирает ежедневную награду, если она доступна.",
    "pay": "💸 **/pay — перевод монет**\nФормат: /pay ID сумма или /pay @ник сумма. Можно ответить на сообщение игрока и написать /pay сумма.",
    "deposit": "🏦 **/deposit — депозит**\nОткрывает управление депозитом. Следуй подсказкам бота.",
    "withdraw": "🏦 **/withdraw — снятие с депозита**\nЗапускает снятие денег с депозита.",
    "credit": "💳 **/credit — кредит**\nПоказывает доступные действия и условия кредита.",
    "mycredit": "💳 **/mycredit — мой кредит**\nПоказывает информацию о текущем кредите.",
    "paycredit": "💸 **/paycredit — погашение кредита**\nФормат: /paycredit сумма. Укажи сумму платежа.",
    "casino": "🎲 **/casino — казино**\nОткрывает игру. Допустимую ставку и формат подскажет бот.",
    "donate": "❤️ **/donate — донат**\nПоказывает информацию о поддержке проекта.",
    "shop": "🛒 **/shop — магазин**\nОткрывает магазин званий. Выбирай доступные варианты кнопками.",
    "market": "🛍 **/market — рынок**\nПоказывает товары, выставленные игроками.",
    "sell": "📦 **/sell — продажа товара**\nЗапускает оформление объявления. Отвечай на вопросы бота по очереди; /cancel отменяет оформление.",
    "myitems": "📦 **/myitems — мои товары**\nПоказывает твои объявления на рынке.",
    "delitem": "🗑 **/delitem — снять объявление**\nФормат: /delitem ID. ID своего объявления смотри в /myitems. Администратор может снять любое.",
    "board": "📋 **/board — доска объявлений**\nЕсли нужно что-то обсудить или предложить что-то удалить — сначала напиши об этом на доске. Игроки голосуют «за/против» и пишут комментарии, затем решение принимает администрация. Записи создаются в личных сообщениях с ботом (до 3 открытых записей на игрока).",
    "biz": "🏢 **/biz — бизнес**\nОткрывает меню управления бизнесом.",
    "clan": "🛡 **/clan — кланы**\nОткрывает меню кланов.",
    "duel": "⚔️ **/duel — дуэль**\nОтветь на сообщение игрока и напиши /duel сумма, чтобы вызвать его на дуэль.",
    "quests": "📜 **/quests — задания**\nОткрывает список заданий. Переключай страницы кнопками; для подробностей отправь номер задания.",
    "champions": "🏆 **/champions — чемпионы**\nПоказывает титулы чемпионов.",
    "charhistory": "📜 **/charhistory — история персонажа**\nПоказывает твою историю. Для другого игрока укажи ID или @ник: /charhistory 123456. История заполняется в конце анкеты. Самостоятельно создать или изменить её можно командой /setcharhistory без аргументов.",
    "support": "🤖 **/support — поддержка**\nПосле команды отправь вопрос следующим сообщением. Бот передаст его администрации.",
    "helpban": "⚖️ **/helpban — обжалование**\nНапиши текст сразу после команды. Пример: /helpban Прошу пересмотреть блокировку.",
    "cancel": "✖️ **/cancel — отмена**\nОтменяет текущий ввод, если бот ожидает от тебя ответ.",
    "help": "📚 **/help — справочник**\nОткрывает разделы команд. Можно запросить подсказку отдельно: /help profile, /help pay и т. д.",
    "adminhelp": "🛡 **/adminhelp — команды администрации**\nПоказывает справку для администраторов. Доступна только администрации.",
    "setcharhistory": "✍️ **/setcharhistory — своя история персонажа**\nБез аргументов команда позволяет любому игроку создать или изменить собственную историю. Отправь текст, затем фотографию персонажа или /skip. Администратор может указать ID другого игрока: /setcharhistory ID. /cancel отменяет ввод."
}


def get_adminhelp_text(user_id: int) -> str:
    text = (
        "🛡 СПИСОК АДМИНСКИХ КОМАНД\n\n"
        "🔑 /admin — открыть панель администратора\n"
        "🔐 /admin пароль — первый вход и сохранение прав\n"
        "👥 /admins — список админов\n\n"
        "👮 Модерация (в ответ на сообщение игрока):\n"
        "▪️ /mute [ID] [время] [причина] — мут в Telegram-группе (можно ответом)\n"
        "▪️ /unmute [ID/@ник] — снять мут\n"
        "▪️ /ban [ID] [время] [причина] — бан в Telegram-группе (можно ответом; без времени — навсегда)\n"
        "▪️ /unban [ID/@ник] — разбан\n"
        "▪️ /warn [причина] — предупреждение\n"
        "▪️ /warnhistory [ID/@ник] — история предупреждений\n"
        "▪️ /clearwarns [ID/@ник] — сбросить счётчик предупреждений\n"
        "▪️ /banhistory [ID/@ник] — история банов\n\n"
        "👑 Управление:\n"
        "▪️ /delrole [ID/@ник] — сбросить звание игрока до новичка\n"
        "▪️ /addadmin ID — добавить администратора (создатель)\n"
        "▪️ /deladmin ID — удалить администратора (создатель)\n"
        "▪️ /callall <текст> — рассылка\n"
        "▪️ /board — доска: принимать/отклонять/закрывать/удалять записи (кнопки в записи)\n"
        "⚙️ /logs [тип] [количество] — логи (только Создатель)"
    )
    if user_id == CREATOR_ID:
        text += "\n\n👑 **СОЗДАТЕЛЬ:**\n/addadmin <ID/@ник>\n/deladmin <ID/@ник>\n/vipgrant ID сумма_KZT номер_чека"
    return text


async def _show_profile(user_id: int, username: str, message: Message):
    bal = get_balance(user_id)
    role = get_role(user_id)
    status = get_reg_status(user_id)
    credit = features.get_user_credit(user_id, username)
    biz = business.get_user_biz(user_id)
    text = (
        f"👤 **ПРОФИЛЬ ИГРОКА**\n\n"
        f"🆔 ID: `{user_id}`\n"
        f"👑 Статус: {role}\n"
        f"💰 Баланс: {bal} монет\n"
        f"📊 Регистрация: {status}\n\n"
    )
    if credit and not credit.get("defaulted"):
        text += f"💳 Кредит: {credit['remaining_debt']} (к оплате)\n"
    elif credit and credit.get("defaulted"):
        text += "💳 Кредит: 🚫 Испорченная история\n"
    if biz:
        text += f"🏢 Бизнес: {escape_markdown(biz['type'])} (Ур. {biz['level']})\n"
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📖 Все команды (/help)", callback_data="show_help")],
        [InlineKeyboardButton(text="📨 Моя реферальная ссылка", callback_data="profile_ref")],
        [InlineKeyboardButton(text="💎 Команды Экономики", callback_data="profile_economy")],
        [InlineKeyboardButton(text="🛡 Команды Управления", callback_data="profile_management")]
    ])
    await message.answer(text, reply_markup=kb, parse_mode="Markdown")


@router.message(Command("profile"))
async def cmd_profile(message: Message):
    if not check_approved(message.from_user.id):
        return await message.answer("❌ /start")
    await _show_profile(message.from_user.id,
                        message.from_user.username or message.from_user.full_name,
                        message)


@router.callback_query(F.data == "profile_menu")
async def cb_profile_menu(callback: CallbackQuery):
    if callback.message is None:
        await callback.answer("Не удалось открыть профиль.", show_alert=True)
        return
    await _show_profile(callback.from_user.id,
                        callback.from_user.username or callback.from_user.full_name,
                        callback.message)
    await callback.answer()


@router.callback_query(F.data == "profile_ref")
async def cb_profile_ref(callback: CallbackQuery):
    bot_info = await callback.bot.get_me()
    ref_link = f"https://t.me/{bot_info.username}?start=ref_{callback.from_user.id}"
    text = (
        f"📨 **Ваша реферальная ссылка:**\n\n"
        f"`{ref_link}`\n\n"
        f"Отправьте эту ссылку другу. Как только он зайдет в бота и его одобрят, вам засчитается +1 приглашение в квесты!"
    )
    await callback.message.answer(text, parse_mode="Markdown")
    await callback.answer()


@router.callback_query(F.data == "profile_economy")
async def cb_profile_economy(callback: CallbackQuery):
    text = (
        "💎 **ЭКОНОМИКА И БАНК**\n\n"
        "🏦 `/deposit` — Положить деньги на депозит (5% в неделю)\n"
        "💳 `/credit` — Взять кредит\n"
        "💸 `/paycredit` — Погасить кредит\n"
        "🎲 `/casino` — Казино (ставка)\n"
        "🎁 `/daily` — Ежедневный бонус\n"
        "💸 `/pay` — Перевести монеты другому игроку"
    )
    await callback.message.answer(text, parse_mode="Markdown")
    await callback.answer()


@router.callback_query(F.data == "profile_management")
async def cb_profile_management(callback: CallbackQuery):
    text = (
        "🛡 **УПРАВЛЕНИЕ И АКТИВНОСТИ**\n\n"
        "🏢 `/biz` — Управление бизнесом\n"
        "🛡 `/clan` — Создать клан или посмотреть свой\n"
        "⚔️ `/duel` — Дуэль с игроком (реплай)\n"
        "📜 `/quests` — Квесты и задания\n"
        "🏆 `/champions` — Титулы Чемпионов\n"
        "📋 `/board` — Доска объявлений (обсуждения и предложения об удалении)"
    )
    await callback.message.answer(text, parse_mode="Markdown")
    await callback.answer()


@router.message(Command("quests"))
async def cmd_quests(message: Message):
    if not check_approved(message.from_user.id):
        return
    await show_quest_page(message, message.from_user.id, 0)


async def show_quest_page(message: Message, uid: int, page: int, edit=False):
    quests_config = features.load_quests_config()
    themes = list(quests_config.items())
    if not themes:
        return
    if page < 0:
        page = 0
    if page >= len(themes):
        page = len(themes) - 1
    user_current_theme[uid] = page
    user_current_theme.move_to_end(uid)
    _trim_ordered(user_current_theme, MAX_THEME_ENTRIES)
    theme_key, theme_info = themes[page]
    q_data = features.get_quest_data(uid)
    q_progress = q_data.get(theme_key, {"level_idx": 0, "progress": 0})
    text = f"📖 СТРАНИЦА {page + 1}/{len(themes)} (чтобы пролистнуть страницу нажмите на кнопку ниже)\n"
    text += "=============================================\n"
    text += f"ТЕМА ЗАДАНИЙ - {theme_info['name']}\n\n"
    for i, (task_text, req) in enumerate(zip(theme_info["levels"], theme_info["reqs"])):
        quest_num = i + 1
        if i < q_progress["level_idx"]:
            status = "✅ Выполнено"
        elif i == q_progress["level_idx"]:
            status = f"{task_text} (Прогресс: {q_progress['progress']} / {req})"
        else:
            status = f"🔒 Закрыто ({task_text})"
        text += f"задание {quest_num} (чтобы узнать подробности напишите {quest_num}) - {status}\n"
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="◀ Назад", callback_data=f"quest_page_{page - 1}"),
            InlineKeyboardButton(text="Вперед ▶", callback_data=f"quest_page_{page + 1}")
        ]
    ])
    if edit:
        await message.edit_text(text, reply_markup=kb)
    else:
        await message.answer(text, reply_markup=kb)


@router.callback_query(F.data.startswith("quest_page_"))
async def process_quest_page(callback: CallbackQuery):
    try:
        page = int(callback.data.split("_")[2])
    except (ValueError, IndexError):
        return await callback.answer("Ошибка страницы.", show_alert=True)
    try:
        await show_quest_page(callback.message, callback.from_user.id, page, edit=True)
    except TelegramBadRequest as exc:
        if "not modified" not in str(exc).lower():
            raise
        await callback.answer()


@router.message(StateFilter(None), F.text.regexp(r"^\d+$"))
async def cmd_quest_detail(message: Message):
    if not check_approved(message.from_user.id):
        return
    if events.is_participant(message.chat.id, message.from_user.id):
        events.check_answer(message.chat.id, message.from_user.id, message.text)
        return
    if message.from_user.id not in user_current_theme:
        return
    quest_num = int(message.text)
    quests_config = features.load_quests_config()
    themes = list(quests_config.items())
    page = user_current_theme.get(message.from_user.id, 0)
    if page >= len(themes):
        return
    theme_key, theme_info = themes[page]
    if quest_num < 1 or quest_num > len(theme_info["levels"]):
        return
    task_text = theme_info["levels"][quest_num - 1]
    req = theme_info["reqs"][quest_num - 1]
    q_progress = features.get_quest_data(message.from_user.id).get(theme_key, {"level_idx": 0, "progress": 0})
    if quest_num - 1 < q_progress["level_idx"]:
        return await message.answer("🏆 Вы уже выполнили это задание!")
    elif quest_num - 1 > q_progress["level_idx"]:
        return await message.answer("🔒 Это задание еще закрыто. Сначала выполните предыдущие.")
    text = (
        f"📜 **ПОДРОБНОСТИ ЗАДАНИЯ {quest_num}**\n"
        f"Тема: {theme_info['name']}\n\n"
        f"🎯 **Цель:** {task_text}\n"
        f"📊 **Прогресс:** {q_progress['progress']} / {req}\n"
        f"🏆 **Награда за всю ветку:** {theme_info['champ_title']} (+500,000 монет)\n\n"
        f"📝 **Описание:**\n_{theme_info.get('description', 'Нет описания.')}_\n\n"
    )
    if theme_key == "inviter":
        bot_info = await message.bot.get_me()
        invite_link = f"https://t.me/{bot_info.username}?start=ref_{message.from_user.id}"
        text += f"🔗 **Ваша ссылка для приглашения:**\n`{invite_link}`\n\n"
        text += "*(Отправьте эту ссылку другу. Как только он зайдет в бота по ней, вам засчитается +1 приглашение!)*"
    await message.answer(text, parse_mode="Markdown")


def get_help_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="👤 Профиль", callback_data="help_section_profile"),
         InlineKeyboardButton(text="💰 Экономика", callback_data="help_section_economy")],
        [InlineKeyboardButton(text="🛒 Торговля", callback_data="help_section_trade"),
         InlineKeyboardButton(text="🏰 Активности", callback_data="help_section_activities")],
        [InlineKeyboardButton(text="📜 Истории и обращения", callback_data="help_section_stories")],
        [InlineKeyboardButton(text="🧭 Помощь", callback_data="help_section_help")]
    ])


@router.callback_query(F.data.startswith("help_section_"))
async def cb_help_section(callback: CallbackQuery):
    section = callback.data.removeprefix("help_section_")
    section_text = HELP_SECTIONS.get(section)
    if not section_text:
        return await callback.answer("Раздел не найден.", show_alert=True)
    await callback.message.answer(section_text, parse_mode="Markdown")
    await callback.answer()


@router.callback_query(F.data == "show_help")
async def cb_show_help(callback: CallbackQuery):
    await callback.message.answer(HELP_TEXT, reply_markup=get_help_keyboard(), parse_mode="Markdown")
    await callback.answer()


@router.callback_query(F.data == "show_adminhelp")
async def cb_show_adminhelp(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return await callback.answer("❌ Нет доступа.", show_alert=True)
    await callback.message.answer(get_adminhelp_text(callback.from_user.id), parse_mode="Markdown")
    await callback.answer()


@router.message(Command("start"))
async def cmd_start(message: Message, state: FSMContext, command: CommandObject):
    if message.from_user.username:
        save_username(message.from_user.id, message.from_user.username)
    if command.args == "board" and check_approved(message.from_user.id):
        return await _send_board_list(message)
    if command.args and command.args.startswith("ref_"):
        try:
            inviter_id = int(command.args.split("_", 1)[1])
            if inviter_id > 0 and inviter_id != message.from_user.id:
                status = get_reg_status(message.from_user.id)
                if status != "approved":
                    set_invited_by(message.from_user.id, inviter_id)
        except (ValueError, IndexError):
            pass
    if is_admin(message.from_user.id):
        set_reg_status(message.from_user.id, "approved")
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="👤 Профиль (/profile)", callback_data="profile_menu")],
            [InlineKeyboardButton(text="📖 Меню игрока (/help)", callback_data="show_help")],
            [InlineKeyboardButton(text="🛡 Админ-панель (/adminhelp)", callback_data="show_adminhelp")]
        ])
        return await message.answer("👑 Привет, Админ!\nИспользуй кнопки ниже или напиши команды вручную.",
                                    reply_markup=kb)
    status = get_reg_status(message.from_user.id)
    if status == "approved":
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="👤 Мой профиль (/profile)", callback_data="profile_menu")],
            [InlineKeyboardButton(text="📖 Список команд (/help)", callback_data="show_help")]
        ])
        await message.answer("👋 С возвращением! Нажми на кнопку ниже или напиши /help.", reply_markup=kb)
    elif status == "pending":
        await message.answer("⏳ Анкета на рассмотрении. Жди.")
    elif status == "rejected":
        rejections = load_rejections()
        user_key = str(message.from_user.id)
        if user_key not in rejections:
            rejections[user_key] = time.time()
            save_rejections(rejections)
        rejected_at = float(rejections[user_key])
        remaining = 86400 - int(time.time() - rejected_at)
        if remaining > 0:
            hours, minutes = divmod(remaining, 3600)
            minutes //= 60
            return await message.answer(
                f"❌ Заявка отклонена. Повторная подача будет доступна через {hours} ч. {minutes} мин.")
        rejections.pop(user_key, None)
        save_rejections(rejections)
        await state.set_state(RegForm.q1)
        await message.answer(
            "👋 Теперь можно подать анкету заново.\n**Вопрос 1 из 11:**\nКак тебя зовут? (Или напиши /cancel для отмены)",
            parse_mode="Markdown")
    else:
        await state.set_state(RegForm.q1)
        await message.answer(
            "👋 Добро пожаловать!\n**Вопрос 1 из 11:**\nКак тебя зовут? (Или напиши /cancel для отмены)",
            parse_mode="Markdown")


@router.message(Command("help"))
async def cmd_help(message: Message, command: CommandObject):
    if not check_approved(message.from_user.id):
        return await message.answer("❌ /start")
    if command.args:
        command_name = command.args.strip().lower().lstrip("/")
        command_name = command_name.split("@", 1)[0].split()[0]
        details = HELP_DETAILS.get(command_name)
        if details:
            return await message.answer(details + "\n\n📖 Все команды: /help", parse_mode="Markdown")
        return await message.answer(
            f"❓ Не нашёл команду `{command_name}`.\nПосмотри список: /help",
            parse_mode="Markdown")
    await message.answer(HELP_TEXT, reply_markup=get_help_keyboard(), parse_mode="Markdown")


@router.message(Command("id", "myid", "айди"))
async def cmd_my_id(message: Message):
    """Показывает Telegram ID — нужно для входа на сайт."""
    uid = message.from_user.id
    username = message.from_user.username or "нет username"
    first = message.from_user.first_name or ""
    status = get_reg_status(uid)
    if status == "approved":
        hint = (
            "✅ Ты одобрен! Скопируй ID выше и вставь на странице входа:\n"
            "👉 <a href='https://localhost:55555/login'>localhost:55555/login</a>"
        )
    elif status == "pending":
        hint = "⏳ Заявка на рассмотрении. Жди ответа админов."
    elif status == "rejected":
        hint = "❌ Заявка отклонена. Напиши /start чтобы подать заново."
    else:
        hint = (
            "🆕 Ты ещё не регистрировался. Напиши /start чтобы подать заявку.\n"
            "После одобрения — возвращайся сюда за ID для входа на сайт."
        )
    await message.answer(
        f"🆔 <b>Твой Telegram ID:</b>\n"
        f"<code>{uid}</code>\n\n"
        f"👤 {first} (@{username})\n\n"
        f"{hint}",
        parse_mode="HTML",
        disable_web_page_preview=True
    )


@router.message(Command("cancel"))
async def cmd_cancel(message: Message, state: FSMContext):
    current = await state.get_state()
    await state.clear()
    if current == BizForm.waiting_type.state:
        return await message.answer("✖️ Создание бизнеса отменено. Монеты не списывались.")
    if current:
        return await message.answer("✖️ Текущий ввод отменён.")
    await message.answer("Сейчас нет активного действия для отмены.")


@router.message(Command("balance"))
async def cmd_balance(message: Message):
    if not message.from_user or not check_approved(message.from_user.id):
        return await message.answer("❌ Сначала пройди регистрацию: /start")
    uid = message.from_user.id
    await message.answer(
        f"💰 Баланс: <b>{get_balance(uid):,}</b> монет\n"
        f"🏷 Звание: {html.escape(get_role(uid))}",
        parse_mode="HTML",
    )


@router.message(Command("top"))
async def cmd_top(message: Message):
    if not message.from_user or not check_approved(message.from_user.id):
        return await message.answer("❌ Сначала пройди регистрацию: /start")
    rows = get_top_players(10)
    if not rows:
        return await message.answer("Пока рейтинг пуст.")
    data = load_data()
    lines = []
    for place, (uid, info) in enumerate(rows, 1):
        player = data.get(str(uid), {}) if isinstance(data, dict) else {}
        name = player.get("username") or f"Игрок {uid}"
        lines.append(f"{place}. {html.escape(str(name))} — <b>{int(info.get('balance', 0)):,}</b> монет")
    await message.answer("🏆 <b>ТОП-10 игроков</b>\n\n" + "\n".join(lines), parse_mode="HTML")


@router.message(Command("pay"))
async def cmd_pay(message: Message, command: CommandObject):
    if not message.from_user or not check_approved(message.from_user.id):
        return await message.answer("❌ Сначала пройди регистрацию: /start")
    parts = (command.args or "").split()
    reply_user = message.reply_to_message.from_user if message.reply_to_message else None
    if reply_user and len(parts) == 1:
        target = reply_user.id
        amount_raw = parts[0]
    elif len(parts) == 2:
        target = resolve_user_id(parts[0])
        amount_raw = parts[1]
    else:
        return await message.answer(
            "Использование: <code>/pay ID_или_ник сумма</code>\nили ответом на сообщение: <code>/pay сумма</code>",
            parse_mode="HTML")
    try:
        amount = int(amount_raw)
    except ValueError:
        amount = 0
    if target is None or amount <= 0:
        return await message.answer("❌ Проверь ID/ник и сумму. Сумма должна быть положительной.")
    if int(target) == message.from_user.id:
        return await message.answer("❌ Нельзя переводить монеты самому себе.")
    if reply_user and reply_user.is_bot:
        return await message.answer("❌ Ботам монеты переводить нельзя.")
    if not check_approved(int(target)):
        return await message.answer("❌ Получатель не зарегистрирован в боте — перевод отменён, монеты остались у тебя.")
    if not features.transfer_money(message.from_user.id, int(target), amount):
        return await message.answer(f"❌ Перевод не выполнен. Проверь баланс. Сейчас у тебя {get_balance(message.from_user.id):,} монет.")
    log_player_action(message.from_user.id, message.from_user.full_name,
                      f"Перевёл {amount} монет игроку {target}",
                      target_id=int(target), category="economy")
    await message.answer(f"✅ Перевод <b>{amount:,}</b> монет игроку <code>{target}</code> выполнен.", parse_mode="HTML")
    try:
        await message.bot.send_message(int(target), f"💰 Тебе поступило {amount:,} монет от {html.escape(message.from_user.full_name)}.", parse_mode="HTML")
    except Exception:
        logging.info("Не удалось уведомить получателя перевода %s", target)


@router.message(Command("donate"))
async def cmd_donate(message: Message):
    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⭐ Купить VIP за 100 Stars", callback_data="vip_buy")]
    ])
    await message.answer(
        "❤️ <b>Поддержка SHUTKA SMP</b>\n\n"
        "⭐ VIP-статус: 100 Telegram Stars (выдаётся автоматически после успешной оплаты).\n\n"
        f"Kaspi: <code>{html.escape(KASPI_NUMBER)}</code>\n"
        f"Получатель: {html.escape(KASPI_NAME)}\n\n"
        "При оплате через Kaspi отправь чек создателю для ручного подтверждения.",
        reply_markup=keyboard,
        parse_mode="HTML",
    )


@router.callback_query(F.data == "vip_buy")
async def cb_vip_buy(callback: CallbackQuery):
    if is_vip(callback.from_user.id):
        return await callback.answer("VIP уже активен.", show_alert=True)
    try:
        await callback.bot.send_invoice(
            chat_id=callback.from_user.id,
            title="VIP SHUTKA SMP",
            description="Единоразовая покупка VIP-статуса SHUTKA SMP.",
            payload="vip:100",
            provider_token="",
            currency="XTR",
            prices=[LabeledPrice(label="VIP SHUTKA SMP", amount=100)],
            start_parameter="shutka-vip",
        )
    except Exception:
        logging.exception("Не удалось отправить Telegram Stars invoice")
        return await callback.answer("Не удалось открыть оплату. Попробуй позже.", show_alert=True)
    await callback.answer("Счёт отправлен в личные сообщения.")


@router.pre_checkout_query()
async def process_pre_checkout(query: PreCheckoutQuery):
    if query.invoice_payload != "vip:100" or query.currency != "XTR" or query.total_amount != 100:
        return await query.answer(ok=False, error_message="Некорректный счёт. Обратись к администрации.")
    if is_vip(query.from_user.id):
        return await query.answer(ok=False, error_message="VIP уже активен.")
    await query.answer(ok=True)


@router.message(F.successful_payment)
async def process_successful_payment(message: Message):
    if not message.from_user or not message.successful_payment:
        return
    payment = message.successful_payment
    if payment.invoice_payload != "vip:100" or payment.currency != "XTR" or payment.total_amount != 100:
        logging.error("Получен неизвестный successful_payment от user_id=%s", message.from_user.id)
        try:
            await message.bot.send_message(CREATOR_ID, f"⚠️ Неизвестный платёж от {message.from_user.id}; payload={html.escape(payment.invoice_payload)}; charge={html.escape(payment.telegram_payment_charge_id)}")
        except Exception:
            logging.exception("Не удалось уведомить создателя о неизвестном платеже")
        return await message.answer("Платёж получен, но его тип не распознан. Администрация проверит его вручную.")
    charge_id = str(payment.telegram_payment_charge_id)
    processed = load_processed_payments()
    processed.setdefault("stars", [])
    processed.setdefault("kaspi", [])
    vip_info = _load_json_dict(VIP_DB_PATH).get("users", {}).get(str(message.from_user.id), {})
    if charge_id in processed["stars"] or vip_info.get("payment_id") == charge_id:
        return await message.answer("✅ Этот платёж уже обработан. VIP остаётся активным.")
    try:
        record_payment(message.from_user.id, payment.total_amount, payment.currency, "telegram_stars", charge_id)
        granted = grant_vip_if_eligible(message.from_user.id, payment.total_amount, payment.currency, "telegram_stars", charge_id)
        if not granted:
            raise RuntimeError("Платёж не прошёл условия выдачи VIP")
        processed["stars"].append(charge_id)
        processed["stars"] = processed["stars"][-5000:]
        save_processed_payments(processed)
    except Exception:
        logging.exception("Не удалось завершить обработку Telegram Stars платежа")
        try:
            await message.bot.send_message(CREATOR_ID, f"⚠️ Требуется проверить Stars-платёж. Пользователь: {message.from_user.id}; сумма: {payment.total_amount}; charge: {html.escape(charge_id)}")
        except Exception:
            logging.exception("Не удалось уведомить создателя о проблеме Stars платежа")
        return await message.answer("Платёж получен. Возникла ошибка автоматической выдачи VIP; администрация проверит оплату.")
    await message.answer("🎉 Оплата прошла успешно! VIP-статус SHUTKA SMP активирован. Проверить: /vip")


@router.message(Command("shop"))
async def cmd_shop(message: Message):
    if not message.from_user or not check_approved(message.from_user.id):
        return await message.answer("❌ Сначала пройди регистрацию: /start")
    rows = []
    text = "🛒 <b>МАГАЗИН ЗВАНИЙ</b>\n\n"
    for index, (role, info) in enumerate(SHOP_ROLES.items()):
        limit = int(info.get("limit", 0) or 0)
        sold = get_role_purchases(role)
        available = "" if not limit else f" · осталось {max(0, limit - sold)}"
        text += f"{index + 1}. {html.escape(role)} — <b>{int(info['price']):,}</b> монет{available}\n"
        rows.append([InlineKeyboardButton(text=f"Купить: {role}", callback_data=f"shop_buy:{index}")])
    await message.answer(text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows), parse_mode="HTML")


@router.callback_query(F.data.startswith("shop_buy:"))
async def cb_shop_buy(callback: CallbackQuery):
    uid = callback.from_user.id
    if not check_approved(uid):
        return await callback.answer("Сначала пройди регистрацию через /start", show_alert=True)
    try:
        index = int(callback.data.split(":", 1)[1])
        role = SHOP_ROLES_LIST[index]
    except (ValueError, IndexError):
        return await callback.answer("Неизвестное звание.", show_alert=True)
    info = SHOP_ROLES[role]
    price = int(info["price"])
    limit = int(info.get("limit", 0) or 0)
    current_role = get_role(uid)
    if current_role == role:
        return await callback.answer("У тебя уже есть это звание.", show_alert=True)
    if current_role in ALL_ROLES and current_role not in SHOP_ROLES:
        return await callback.answer("У тебя особое звание — магазин его не заменяет.", show_alert=True)
    current_info = SHOP_ROLES.get(current_role)
    if current_info and int(current_info["price"]) >= price:
        return await callback.answer("У тебя уже есть звание выше или равное этому.", show_alert=True)
    if limit and get_role_purchases(role) >= limit:
        return await callback.answer("Это звание больше недоступно.", show_alert=True)
    if get_balance(uid) < price:
        return await callback.answer(f"Недостаточно монет. Нужно {price:,}.", show_alert=True)
    if not remove_money(uid, price, f"Покупка звания {role}"):
        return await callback.answer("Не удалось списать монеты. Повтори попытку.", show_alert=True)
    previous_role = get_role(uid)
    try:
        set_role(uid, role)
        add_role_purchase(role)
    except Exception:
        logging.exception("Ошибка выдачи купленного звания")
        try:
            set_role(uid, previous_role)
        except Exception:
            logging.exception("Не удалось откатить звание после неудачной покупки")
        add_money(uid, price, "Возврат: ошибка покупки звания")
        return await callback.answer("Покупка не завершена, монеты возвращены.", show_alert=True)
    log_player_action(uid, callback.from_user.full_name, f"Купил звание {role} за {price}", target_id=uid, category="economy")
    await callback.message.answer(f"🎉 Поздравляем! Тебе выдано звание <b>{html.escape(role)}</b>.", parse_mode="HTML")
    await callback.answer("Покупка успешна!")


MAX_LISTINGS_PER_USER = 10
MARKET_PAGE_SIZE = 20


def _user_listings(user_id):
    try:
        items = market.get_all_items()
    except Exception:
        logging.exception("Не удалось прочитать рынок")
        return []
    return [(iid, item) for iid, item in items.items()
            if isinstance(item, dict) and str(item.get("seller_id")) == str(user_id)]


@router.message(Command("delitem"))
async def cmd_delitem(message: Message, command: CommandObject):
    if not message.from_user or not check_approved(message.from_user.id):
        return await message.answer("❌ Сначала пройди регистрацию: /start")
    item_id = (command.args or "").strip()
    if not item_id:
        return await message.answer("Использование: <code>/delitem ID</code>. ID смотри в /myitems.", parse_mode="HTML")
    try:
        item = market.get_all_items().get(item_id)
    except Exception:
        logging.exception("Не удалось прочитать рынок")
        return await message.answer("❌ Не удалось прочитать рынок. Попробуй позже.")
    if not isinstance(item, dict):
        return await message.answer("❌ Объявление не найдено.")
    if str(item.get("seller_id")) != str(message.from_user.id) and not is_admin(message.from_user.id):
        return await message.answer("❌ Это не твоё объявление.")
    if not market.remove_item(item_id):
        return await message.answer("❌ Не удалось снять объявление.")
    log_player_action(message.from_user.id, message.from_user.full_name,
                      f"Снял объявление {item.get('item_name')} (ID {item_id})", category="market")
    await message.answer(f"✅ Объявление <b>{html.escape(str(item.get('item_name', 'Товар')))}</b> снято с рынка.", parse_mode="HTML")


@router.message(Command("sell"))
async def cmd_sell(message: Message, command: CommandObject, state: FSMContext):
    if not message.from_user or not check_approved(message.from_user.id):
        return await message.answer("❌ Сначала пройди регистрацию: /start")
    if len(_user_listings(message.from_user.id)) >= MAX_LISTINGS_PER_USER:
        return await message.answer(
            f"❌ Достигнут лимит: {MAX_LISTINGS_PER_USER} объявлений. Сними лишнее командой /delitem ID (ID — в /myitems).")
    raw = (command.args or "").strip()
    if raw:
        parts = raw.rsplit(maxsplit=2)
        if len(parts) == 3:
            item_name, price_raw, quantity_raw = parts
            try:
                price, quantity = int(price_raw), int(quantity_raw)
            except ValueError:
                price = quantity = 0
            item_id = market.add_item(message.from_user.id, item_name, price, quantity)
            if item_id:
                return await message.answer(f"✅ Объявление создано. ID: <code>{item_id}</code>.", parse_mode="HTML")
            return await message.answer("❌ Проверь название, цену и количество. Цена и количество должны быть больше нуля.")
    await state.clear()
    await state.set_state(SellForm.waiting_item_name)
    await message.answer("📦 Что выставляем на продажу? Напиши название. /cancel — отмена.")


@router.message(SellForm.waiting_item_name, F.text, ~F.text.startswith("/"))
async def sell_item_name(message: Message, state: FSMContext):
    name = (message.text or "").strip()
    if not name or len(name) > 100:
        return await message.answer("Название должно содержать от 1 до 100 символов.")
    await state.update_data(item_name=name)
    await state.set_state(SellForm.waiting_price)
    await message.answer("Укажи цену за одну пачку (целое положительное число).")


@router.message(SellForm.waiting_price, F.text, ~F.text.startswith("/"))
async def sell_item_price(message: Message, state: FSMContext):
    try:
        price = int((message.text or "").strip())
    except ValueError:
        price = 0
    if price <= 0:
        return await message.answer("Цена должна быть целым числом больше нуля.")
    await state.update_data(price=price)
    await state.set_state(SellForm.waiting_packs_count)
    await message.answer("Сколько пачек выставить? Укажи целое положительное число.")


@router.message(SellForm.waiting_packs_count, F.text, ~F.text.startswith("/"))
async def sell_item_quantity(message: Message, state: FSMContext):
    try:
        quantity = int((message.text or "").strip())
    except ValueError:
        quantity = 0
    if quantity <= 0 or quantity > 100000:
        return await message.answer("Количество должно быть от 1 до 100000.")
    data = await state.get_data()
    item_id = market.add_item(message.from_user.id, data.get("item_name"), data.get("price"), quantity)
    if not item_id:
        return await message.answer("❌ Не удалось создать объявление. Проверь данные и повтори.")
    await state.clear()
    await message.answer(f"✅ Объявление создано! ID: <code>{item_id}</code>.", parse_mode="HTML")


@router.message(Command("myitems"))
async def cmd_myitems(message: Message):
    if not message.from_user or not check_approved(message.from_user.id):
        return await message.answer("❌ Сначала пройди регистрацию: /start")
    own = _user_listings(message.from_user.id)
    if not own:
        return await message.answer("У тебя пока нет объявлений на рынке.")
    lines = [f"• <b>{html.escape(str(item.get('item_name', 'Товар')))}</b> — {int(item.get('price', 0)):,} монет; осталось {int(item.get('packs_left', 0))} шт. · ID <code>{iid}</code>" for iid, item in own]
    await message.answer("📦 <b>Твои объявления</b>\n\n" + "\n".join(lines), parse_mode="HTML")


@router.message(Command("charhistory"))
async def cmd_charhistory(message: Message, command: CommandObject):
    if not message.from_user:
        return
    target = message.from_user.id
    if command.args:
        if not is_admin(message.from_user.id):
            return await message.answer("❌ Смотреть историю другого игрока может только администрация.")
        resolved = resolve_user_id(command.args.strip())
        if resolved is None:
            return await message.answer("❌ Игрок не найден.")
        target = int(resolved)
    history = get_character_history(target)
    if not history:
        return await message.answer("📭 История персонажа ещё не заполнена.")
    text = str(history.get("text", "Нет истории"))[:3500]
    title = f"📜 <b>История персонажа {target}</b>"
    photo = history.get("photo")
    if photo:
        await message.answer_photo(photo, caption=title, parse_mode="HTML")
        await message.answer(html.escape(text), parse_mode="HTML")
    else:
        await message.answer(title + "\n\n" + html.escape(text), parse_mode="HTML")


@router.message(Command("setcharhistory"))
async def cmd_setcharhistory(message: Message, command: CommandObject, state: FSMContext):
    if not message.from_user:
        return
    target = message.from_user.id
    if command.args:
        if not is_admin(message.from_user.id):
            return await message.answer("❌ Изменять историю другого игрока может только администрация.")
        resolved = resolve_user_id(command.args.strip())
        if resolved is None:
            return await message.answer("❌ Игрок не найден.")
        target = int(resolved)
    await state.clear()
    await state.update_data(character_history_target=target)
    await state.set_state(CharacterHistoryForm.waiting_text)
    await message.answer("✍️ Отправь текст истории персонажа (до 3500 символов). /cancel — отмена.")


@router.message(CharacterHistoryForm.waiting_text, F.text, ~F.text.startswith("/"))
async def set_character_history_text(message: Message, state: FSMContext):
    text_value = (message.text or "").strip()
    if not text_value or len(text_value) > 3500:
        return await message.answer("История должна содержать от 1 до 3500 символов.")
    await state.update_data(character_history_text=text_value)
    await state.set_state(CharacterHistoryForm.waiting_photo)
    await message.answer("Теперь отправь фото персонажа или напиши /skip, чтобы сохранить без фото.")


@router.message(CharacterHistoryForm.waiting_photo, F.photo | (F.text == "/skip") | ~F.text.startswith("/"))
async def set_character_history_photo(message: Message, state: FSMContext):
    data = await state.get_data()
    photo_id = None
    if message.photo:
        photo_id = message.photo[-1].file_id
    elif (message.text or "").strip().lower() != "/skip":
        return await message.answer("Отправь фотографию или напиши /skip.")
    target = data.get("character_history_target")
    text_value = data.get("character_history_text")
    if not target or not text_value:
        await state.clear()
        return await message.answer("❌ Данные истории потерялись. Начни заново: /setcharhistory")
    set_character_history(target, text_value, photo_id)
    await state.clear()
    await message.answer(f"✅ История персонажа <code>{target}</code> сохранена.", parse_mode="HTML")


@router.message(Command("history"))
async def cmd_history(message: Message, command: CommandObject):
    if not message.from_user:
        return
    target = message.from_user.id
    if command.args:
        if not is_admin(message.from_user.id):
            return await message.answer("❌ Историю другого игрока может смотреть только администрация.")
        resolved = resolve_user_id(command.args.strip())
        if resolved is None:
            return await message.answer("❌ Игрок не найден.")
        target = int(resolved)
    records = search_player_history(target, limit=30)
    if not records:
        return await message.answer("📭 История действий пуста.")
    lines = []
    for record in records[-20:]:
        stamp = str(record.get("timestamp", ""))
        actor = html.escape(str(record.get("actor_name", "Неизвестно")))
        action = html.escape(str(record.get("action", "")))
        lines.append(f"• <code>{html.escape(stamp)}</code> — {actor}: {action}")
    await message.answer(f"📜 <b>История действий игрока {target}</b>\n\n" + "\n".join(lines), parse_mode="HTML")


@router.message(Command("vipgrant"))
async def cmd_vipgrant(message: Message, command: CommandObject):
    if not message.from_user or message.from_user.id != CREATOR_ID:
        return await message.answer("❌ Подтверждать Kaspi-платежи может только создатель.")
    parts = (command.args or "").split(maxsplit=2)
    if len(parts) != 3:
        return await message.answer("Использование: <code>/vipgrant ID сумма_KZT номер_чека</code>\nМинимум 1000 KZT. Номер чека должен быть уникальным.", parse_mode="HTML")
    target = resolve_user_id(parts[0])
    try:
        amount = int(parts[1])
    except ValueError:
        amount = 0
    receipt_id = parts[2].strip()
    if target is None or amount < 1000 or not receipt_id or len(receipt_id) > 120:
        return await message.answer("❌ Проверь ID, сумму (от 1000 KZT) и номер чека.")
    if is_vip(int(target)):
        return await message.answer("У этого игрока уже активен VIP. Повторную выдачу не выполняю.")
    processed = load_processed_payments()
    processed.setdefault("stars", [])
    processed.setdefault("kaspi", [])
    if receipt_id in processed["kaspi"]:
        return await message.answer("❌ Этот номер чека уже был использован.")
    try:
        record_payment(int(target), amount, "KZT", "kaspi_manual", receipt_id)
        if not grant_vip_if_eligible(int(target), amount, "KZT", "kaspi_manual", receipt_id):
            raise RuntimeError("Сумма не соответствует порогу VIP")
        processed["kaspi"].append(receipt_id)
        processed["kaspi"] = processed["kaspi"][-5000:]
        save_processed_payments(processed)
    except Exception:
        logging.exception("Ошибка ручного подтверждения Kaspi-платежа")
        return await message.answer("❌ Не удалось сохранить подтверждение. Проверь payments_history.json и vip_members.json.")
    log_action(message.from_user.id, message.from_user.full_name,
               f"Подтвердил Kaspi VIP для {target}; сумма {amount}; чек {receipt_id}", "admin")
    try:
        await message.bot.send_message(int(target), "🎉 Kaspi-платёж подтверждён! VIP-статус SHUTKA SMP активирован. Проверить: /vip")
    except Exception:
        logging.info("Не удалось отправить уведомление о VIP пользователю %s", target)
    await message.answer(f"✅ Kaspi-платёж подтверждён. VIP выдан пользователю <code>{target}</code>.", parse_mode="HTML")


@router.message(Command("vip"))
async def cmd_vip(message: Message):
    if not message.from_user:
        return
    if is_vip(message.from_user.id):
        info = _load_json_dict(VIP_DB_PATH).get("users", {}).get(str(message.from_user.id), {})
        await message.answer(
            f"💎 <b>VIP активен</b>\nИсточник: {html.escape(str(info.get('source', 'не указан')))}\n"
            f"Дата выдачи: {datetime.datetime.fromtimestamp(int(info.get('granted_at', 0))).strftime('%d.%m.%Y %H:%M')}",
            parse_mode="HTML",
        )
    else:
        await message.answer("У тебя пока нет VIP-статуса. Подробности поддержки: /donate")


@router.message(Command("support"))
async def cmd_support(message: Message, state: FSMContext):
    if not message.from_user:
        return
    await state.clear()
    await state.update_data(support_kind="support")
    await state.set_state(SupportForm.waiting_question)
    await message.answer("Напиши обращение следующим сообщением. /cancel — отмена.")


@router.message(Command("helpban"))
async def cmd_helpban(message: Message, command: CommandObject, state: FSMContext):
    if not message.from_user:
        return
    if command.args and command.args.strip():
        await _send_support_request(message, command.args.strip(), "appeal")
        return
    await state.clear()
    await state.update_data(support_kind="appeal")
    await state.set_state(SupportForm.waiting_question)
    await message.answer("Напиши текст обращения по блокировке следующим сообщением. /cancel — отмена.")


async def _send_support_request(message: Message, body: str, kind: str):
    user = message.from_user
    if not user:
        return
    if not body or len(body) > 3500:
        return await message.answer("Текст должен содержать от 1 до 3500 символов.")
    label = "Обжалование наказания" if kind == "appeal" else "Обращение в поддержку"
    username = f"@{user.username}" if user.username else "не указан"
    payload = (f"📨 <b>{label}</b>\n\n"
               f"От: {html.escape(user.full_name)} ({html.escape(username)})\n"
               f"ID: <code>{user.id}</code>\n\n{html.escape(body)}")
    try:
        await message.bot.send_message(ADMIN_GROUP_ID, payload, parse_mode="HTML")
    except Exception:
        logging.exception("Не удалось отправить обращение в ADMIN_GROUP_ID")
        return await message.answer("❌ Не удалось доставить обращение администрации. Попробуй позже.")
    await message.answer("✅ Обращение отправлено администрации.")


@router.message(SupportForm.waiting_question, F.text, ~F.text.startswith("/"))
async def process_support_question(message: Message, state: FSMContext):
    data = await state.get_data()
    kind = data.get("support_kind", "support")
    body = (message.text or "").strip()
    await state.clear()
    await _send_support_request(message, body, kind)


# -------------------- АДМИН-МОДЕРАЦИЯ --------------------
def _parse_duration_token(value: str):
    match = re.fullmatch(r"(\d+)([mhdw])", (value or "").strip().lower())
    if not match:
        return None
    amount = int(match.group(1))
    unit = match.group(2)
    if amount <= 0:
        return None
    multiplier = {"m": 60, "h": 3600, "d": 86400, "w": 604800}[unit]
    seconds = amount * multiplier
    return seconds if seconds <= 366 * 86400 else None


def _moderation_target(message: Message, args: str = ""):
    if message.reply_to_message and message.reply_to_message.from_user:
        user = message.reply_to_message.from_user
        return int(user.id), user.full_name
    parts = (args or "").split()
    if not parts:
        return None, None
    raw = parts[0]
    resolved = resolve_user_id(raw)
    if resolved is None:
        return None, None
    return int(resolved), raw


def _is_protected(actor_id: int, target_id: int) -> bool:
    if int(target_id) == int(CREATOR_ID):
        return True
    return is_admin(int(target_id)) and int(actor_id) != int(CREATOR_ID)


async def _require_admin(message: Message):
    if not message.from_user or not is_admin(message.from_user.id):
        await message.answer("❌ Команда доступна только администрации.")
        return False
    return True


def _log_moderation(message: Message, target_id: int, target_name: str, action: str):
    actor = message.from_user
    actor_name = actor.full_name if actor else "unknown"
    log_action(actor.id if actor else 0, actor_name, action, "moderation")
    log_player_action(actor.id if actor else 0, actor_name, action,
                      target_id=target_id, target_name=target_name, category="moderation")


@router.message(Command("mute"))
async def cmd_mute(message: Message, command: CommandObject):
    if not await _require_admin(message):
        return
    args = (command.args or "").strip()
    target_id, target_name = _moderation_target(message, args)
    if target_id is None:
        return await message.answer("Использование: ответь на сообщение игрока и напиши /mute 30m причина\nИли: /mute ID 30m причина")
    if _is_protected(message.from_user.id, target_id):
        return await message.answer("❌ Нельзя замутить создателя или администратора.")
    parts = args.split()
    if message.reply_to_message:
        parsed = _parse_duration_token(parts[0]) if parts else None
        looks_like_duration = bool(parts and re.match(r"^\d", parts[0]))
        if looks_like_duration and parsed is None:
            return await message.answer("❌ Неверное время. Примеры: 10m, 2h, 3d, 1w.")
        duration = parsed or 600
        reason = " ".join(parts[1:]) if parsed else args
    else:
        tail = parts[1:]
        parsed = _parse_duration_token(tail[0]) if tail else None
        looks_like_duration = bool(tail and re.match(r"^\d", tail[0]))
        if looks_like_duration and parsed is None:
            return await message.answer("❌ Неверное время. Примеры: 10m, 2h, 3d, 1w.")
        duration = parsed or 600
        reason = " ".join(tail[1:]) if parsed else " ".join(tail)
    try:
        await message.bot.restrict_chat_member(
            chat_id=GENERAL_CHAT_ID, user_id=target_id,
            permissions=ChatPermissions(can_send_messages=False),
            until_date=int(time.time()) + duration
        )
    except Exception as exc:
        logging.exception("Не удалось применить Telegram-мут")
        return await message.answer(f"❌ Telegram не применил мут. Проверь, что бот — администратор группы и имеет право ограничивать участников.\n{str(exc)[:300]}")
    try:
        if not moderation.set_mute(target_id, duration):
            raise RuntimeError("set_mute вернул False")
    except Exception:
        logging.exception("Мут применён в Telegram, но не сохранён в локальной истории")
        return await message.answer("⚠️ Telegram применил мут, но локальная запись не сохранилась. Проверь mutes.json и права на папку проекта.")
    reason = reason or "не указана"
    _log_moderation(message, target_id, target_name, f"Мут на {duration} сек.; причина: {reason}")
    await message.answer(f"🔇 Игрок <code>{target_id}</code> получил мут на {duration // 60 if duration < 3600 else duration // 3600} {'мин.' if duration < 3600 else 'ч.'}.\nПричина: {html.escape(reason)}", parse_mode="HTML")


@router.message(Command("unmute"))
async def cmd_unmute(message: Message, command: CommandObject):
    if not await _require_admin(message):
        return
    target_id, target_name = _moderation_target(message, command.args or "")
    if target_id is None:
        return await message.answer("Использование: ответ на сообщение или /unmute ID/@ник")
    try:
        await message.bot.restrict_chat_member(
            chat_id=GENERAL_CHAT_ID, user_id=target_id,
            permissions=ChatPermissions(can_send_messages=True)
        )
    except Exception as exc:
        logging.exception("Не удалось снять Telegram-мут")
        return await message.answer(f"❌ Не удалось снять мут в Telegram. Проверь права бота.\n{str(exc)[:300]}")
    try:
        moderation.remove_mute(target_id)
    except Exception:
        logging.exception("Мут снят в Telegram, но локальная запись не обновлена")
        return await message.answer("⚠️ Мут снят в Telegram, но локальная запись не обновилась. Проверь mutes.json.")
    _log_moderation(message, target_id, target_name, "Снял мут")
    await message.answer(f"🔊 Мут с игрока <code>{target_id}</code> снят.", parse_mode="HTML")


@router.message(Command("ban"))
async def cmd_ban(message: Message, command: CommandObject):
    if not await _require_admin(message):
        return
    args = (command.args or "").strip()
    target_id, target_name = _moderation_target(message, args)
    if target_id is None:
        return await message.answer("Использование: ответь на сообщение и напиши /ban причина\nИли: /ban ID [время] причина. Время: 30m, 2h, 7d. Без времени — навсегда.")
    if _is_protected(message.from_user.id, target_id):
        return await message.answer("❌ Нельзя забанить создателя или администратора.")
    parts = args.split()
    if message.reply_to_message:
        token = parts[0] if parts else None
        parsed_duration = _parse_duration_token(token) if token else None
        if token and re.match(r"^\d", token) and parsed_duration is None:
            return await message.answer("❌ Неверное время. Примеры: 30m, 2h, 7d. Для бессрочного бана укажи только причину.")
        duration = parsed_duration or 0
        reason = " ".join(parts[1:]) if parsed_duration else (args or "не указана")
    else:
        tail = parts[1:]
        token = tail[0] if tail else None
        parsed_duration = _parse_duration_token(token) if token else None
        if token and re.match(r"^\d", token) and parsed_duration is None:
            return await message.answer("❌ Неверное время. Примеры: 30m, 2h, 7d. Для бессрочного бана не указывай время.")
        duration = parsed_duration or 0
        reason = " ".join(tail[1:]) if parsed_duration else (" ".join(tail) or "не указана")
    try:
        until_date = int(time.time()) + duration if duration else None
        await message.bot.ban_chat_member(chat_id=GENERAL_CHAT_ID, user_id=target_id, until_date=until_date)
    except Exception as exc:
        logging.exception("Не удалось применить Telegram-бан")
        return await message.answer(f"❌ Telegram не применил бан. Проверь, что бот — администратор группы и имеет право блокировать участников.\n{str(exc)[:300]}")
    try:
        if not moderation.add_ban(target_id, reason, message.from_user.full_name, duration, "telegram"):
            raise RuntimeError("add_ban вернул False")
    except Exception:
        logging.exception("Бан применён в Telegram, но не сохранён в локальной истории")
        return await message.answer("⚠️ Telegram применил бан, но локальная история не сохранилась. Проверь bans.json.")
    _log_moderation(message, target_id, target_name, f"Бан; срок: {duration or 'навсегда'}; причина: {reason}")
    await message.answer(f"⛔ Игрок <code>{target_id}</code> заблокирован в Telegram-группе.\nСрок: {'навсегда' if not duration else str(duration) + ' сек.'}\nПричина: {html.escape(reason)}", parse_mode="HTML")


@router.message(Command("unban"))
async def cmd_unban(message: Message, command: CommandObject):
    if not await _require_admin(message):
        return
    target_id, target_name = _moderation_target(message, command.args or "")
    if target_id is None:
        return await message.answer("Использование: /unban ID или /unban @ник")
    try:
        await message.bot.unban_chat_member(chat_id=GENERAL_CHAT_ID, user_id=target_id, only_if_banned=True)
    except Exception as exc:
        logging.exception("Не удалось снять Telegram-бан")
        return await message.answer(f"❌ Не удалось снять бан в Telegram.\n{str(exc)[:300]}")
    try:
        moderation.remove_ban(target_id)
    except Exception:
        logging.exception("Бан снят в Telegram, но локальная история не обновлена")
        return await message.answer("⚠️ Бан снят в Telegram, но локальная история не обновилась. Проверь bans.json.")
    _log_moderation(message, target_id, target_name, "Снял бан")
    await message.answer(f"✅ Бан с игрока <code>{target_id}</code> снят.", parse_mode="HTML")


@router.message(Command("warn"))
async def cmd_warn(message: Message, command: CommandObject):
    if not await _require_admin(message):
        return
    args = (command.args or "").strip()
    target_id, target_name = _moderation_target(message, args)
    if target_id is None:
        return await message.answer("Использование: ответь на сообщение игрока и напиши /warn причина\nИли: /warn ID/@ник причина")
    if _is_protected(message.from_user.id, target_id):
        return await message.answer("❌ Нельзя выдать предупреждение создателю или администратору.")
    reason = args if message.reply_to_message else " ".join(args.split()[1:])
    count = moderation.add_warn(target_id, reason or "не указана", message.from_user.full_name)
    _log_moderation(message, target_id, target_name, f"Предупреждение №{count}; причина: {reason or 'не указана'}")
    await message.answer(f"⚠️ Игрок <code>{target_id}</code> получил предупреждение №{count}.\nПричина: {html.escape(reason or 'не указана')}", parse_mode="HTML")


@router.message(Command("warnhistory"))
async def cmd_warnhistory(message: Message, command: CommandObject):
    if not await _require_admin(message):
        return
    target_id, _ = _moderation_target(message, command.args or "")
    if target_id is None:
        return await message.answer("Использование: /warnhistory ID/@ник (или ответом на сообщение)")
    history = moderation.get_warn_history(target_id)
    if not history:
        return await message.answer("📭 История предупреждений пуста.")
    lines = []
    for item in history[-15:]:
        try:
            date = datetime.datetime.fromtimestamp(int(item.get("date", 0))).strftime("%d.%m.%Y %H:%M")
        except (TypeError, ValueError, OSError):
            date = "дата неизвестна"
        lines.append(
            f"• {date} — №{item.get('number', '?')}; причина: "
            f"{html.escape(str(item.get('reason', 'не указана')))}; "
            f"админ: {html.escape(str(item.get('admin', '?')))}"
        )
    await message.answer("⚠️ <b>История предупреждений</b>\n\n" + "\n".join(lines), parse_mode="HTML")


@router.message(Command("clearwarns"))
async def cmd_clearwarns(message: Message, command: CommandObject):
    if not await _require_admin(message):
        return
    target_id, _ = _moderation_target(message, command.args or "")
    if target_id is None:
        return await message.answer("Использование: /clearwarns ID/@ник (или ответом на сообщение)")
    if not moderation.clear_warns(target_id):
        return await message.answer("У игрока нет предупреждений для сброса.")
    log_action(message.from_user.id, message.from_user.full_name, f"Сбросил предупреждения игроку {target_id}", "moderation")
    await message.answer(f"✅ Счётчик предупреждений игрока <code>{target_id}</code> сброшен. История сохранена.", parse_mode="HTML")


@router.message(Command("banhistory"))
async def cmd_banhistory(message: Message, command: CommandObject):
    if not await _require_admin(message):
        return
    target_id, _ = _moderation_target(message, command.args or "")
    if target_id is None:
        return await message.answer("Использование: /banhistory ID/@ник (или ответом на сообщение)")
    history = moderation.get_ban_history(target_id)
    if not history:
        return await message.answer("📭 История банов пуста.")
    lines = []
    for item in history[-15:]:
        if not isinstance(item, dict):
            continue
        date = datetime.datetime.fromtimestamp(int(item.get("date", 0))).strftime("%d.%m.%Y %H:%M")
        state = "активен" if item.get("active") else "завершён"
        duration = int(item.get("duration", 0) or 0)
        lines.append(f"• {date} — {state}; срок: {'навсегда' if duration == 0 else str(duration) + ' сек.'}; причина: {item.get('reason', 'не указана')}; админ: {item.get('admin', '?')}")
    await message.answer("📋 История банов игрока " + str(target_id) + ":\n\n" + "\n".join(lines))


def get_admin_panel_keyboard():
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="💰 Выдать монеты", callback_data="admin_panel:money"),
            InlineKeyboardButton(text="🏷 Выдать звание", callback_data="admin_panel:role"),
        ],
        [
            InlineKeyboardButton(text="👥 Администраторы", callback_data="admin_panel:admins"),
            InlineKeyboardButton(text="📋 Команды", callback_data="show_adminhelp"),
        ],
        [InlineKeyboardButton(text="✖ Закрыть", callback_data="admin_panel:close")],
    ])


async def show_admin_panel(message: Message):
    await message.answer(
        "🛡 <b>ПАНЕЛЬ АДМИНИСТРАТОРА</b>\n\nВыбери действие:",
        reply_markup=get_admin_panel_keyboard(),
        parse_mode="HTML",
    )


@router.message(Command("admin"))
async def cmd_admin_login(message: Message, command: CommandObject):
    if not message.from_user:
        return
    if is_admin(message.from_user.id):
        return await show_admin_panel(message)
    if message.chat.type != "private":
        try:
            await message.delete()
        except Exception:
            logging.warning("Не удалось удалить сообщение с потенциальным паролем админки")
        return await message.answer("🔒 Вход в админ-панель доступен только в личных сообщениях с ботом. Отправь /admin пароль в ЛС.")
    supplied = (command.args or "").strip()
    if not supplied:
        return await message.answer("🔐 Для входа введи: /admin пароль\nПосле входа права сохранятся в admins.json.")
    try:
        await message.delete()
    except Exception:
        pass
    now = time.time()
    attempts, locked_until = ADMIN_LOGIN_ATTEMPTS.get(message.from_user.id, (0, 0.0))
    if now < locked_until:
        remaining = int(locked_until - now)
        return await message.answer(f"⏳ Слишком много попыток. Попробуй через {remaining // 60 + 1} мин.")
    if not ADMIN_PASSWORD or not hmac.compare_digest(supplied, str(ADMIN_PASSWORD)):
        attempts += 1
        if attempts >= ADMIN_LOGIN_MAX_ATTEMPTS:
            ADMIN_LOGIN_ATTEMPTS[message.from_user.id] = (0, now + ADMIN_LOGIN_LOCK_SECONDS)
            return await message.answer("🔒 Слишком много неверных попыток. Вход временно заблокирован на 15 минут.")
        ADMIN_LOGIN_ATTEMPTS[message.from_user.id] = (attempts, 0.0)
        return await message.answer(f"❌ Неверный пароль. Осталось попыток: {ADMIN_LOGIN_MAX_ATTEMPTS - attempts}.")
    ADMIN_LOGIN_ATTEMPTS.pop(message.from_user.id, None)
    try:
        add_admin_db(message.from_user.id)
        if str(message.from_user.id) not in {str(x) for x in load_admins()}:
            raise RuntimeError("ID администратора не найден в admins.json после сохранения")
        admins.add(str(message.from_user.id))
    except Exception:
        logging.exception("Не удалось сохранить администратора")
        return await message.answer("❌ Не удалось сохранить права администратора. Проверь доступ к admins.json.")
    log_action(message.from_user.id, message.from_user.full_name,
               "Получил права администратора через пароль", "admin")
    await message.answer("✅ <b>Права администратора выданы и сохранены.</b>\nТеперь они сохранятся после перезапуска бота.", parse_mode="HTML")
    await show_admin_panel(message)


@router.callback_query(F.data == "admin_panel:money")
async def cb_admin_panel_money(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        return await callback.answer("Нет доступа", show_alert=True)
    await state.clear()
    await state.set_state(AdminGiveMoney.waiting_data)
    await callback.message.answer("💰 Отправь данные одной строкой:\n<code>ID или @ник СУММА причина</code>\nПример: <code>123456789 5000 компенсация</code>", parse_mode="HTML")
    await callback.answer()


@router.message(StateFilter(AdminGiveMoney.waiting_data), F.text, ~F.text.startswith("/"))
async def process_admin_give_money(message: Message, state: FSMContext):
    if not message.from_user or not is_admin(message.from_user.id):
        await state.clear()
        return await message.answer("❌ Нет доступа.")
    parts = (message.text or "").strip().split(maxsplit=2)
    if len(parts) < 2:
        return await message.answer("❌ Формат: <code>ID/@ник сумма причина</code>", parse_mode="HTML")
    target = resolve_user_id(parts[0])
    try:
        amount = int(parts[1])
    except ValueError:
        amount = 0
    if target is None or amount <= 0:
        return await message.answer("❌ Не удалось определить игрока или сумма некорректна. Попробуй ещё раз.")
    reason = parts[2] if len(parts) > 2 else "Выдача администрацией"
    new_balance = add_money(int(target), amount, reason)
    if new_balance is False:
        return await message.answer("❌ Не удалось начислить монеты.")
    log_action(message.from_user.id, message.from_user.full_name,
               f"Выдал {amount} монет игроку {target}; причина: {reason}", "admin")
    log_player_action(message.from_user.id, message.from_user.full_name,
                      f"Начислено {amount} монет; причина: {reason}",
                      target_id=int(target), category="admin")
    await state.clear()
    await message.answer(f"✅ Игроку <code>{target}</code> начислено <b>{amount}</b> монет.\nНовый баланс: <b>{new_balance}</b>.", parse_mode="HTML")


@router.callback_query(F.data == "admin_panel:role")
async def cb_admin_panel_role(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        return await callback.answer("Нет доступа", show_alert=True)
    await state.clear()
    await state.set_state(AdminSetRole.waiting_target)
    await callback.message.answer("🏷 Отправь ID или @username игрока, которому нужно выдать звание.")
    await callback.answer()


@router.message(StateFilter(AdminSetRole.waiting_target), F.text, ~F.text.startswith("/"))
async def process_admin_role_target(message: Message, state: FSMContext):
    if not message.from_user or not is_admin(message.from_user.id):
        await state.clear()
        return await message.answer("❌ Нет доступа.")
    target = resolve_user_id((message.text or "").strip())
    if target is None:
        return await message.answer("❌ Игрок не найден. Отправь Telegram ID или известный боту @username.")
    await state.update_data(admin_role_target=str(target))
    await state.set_state(AdminSetRole.waiting_choice)
    rows = []
    for i in range(0, len(ALL_ROLES), 2):
        row = [InlineKeyboardButton(text=ALL_ROLES[j], callback_data=f"admin_role_pick:{j}") for j in range(i, min(i + 2, len(ALL_ROLES)))]
        rows.append(row)
    await message.answer("Выбери звание. Это игровое звание и само по себе не выдаёт права администратора:", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@router.callback_query(F.data.startswith("admin_role_pick:"))
async def cb_admin_role_pick(callback: CallbackQuery, state: FSMContext):
    if not is_admin(callback.from_user.id):
        return await callback.answer("Нет доступа", show_alert=True)
    if await state.get_state() != AdminSetRole.waiting_choice.state:
        return await callback.answer("Сессия выбора истекла. Открой /admin заново.", show_alert=True)
    try:
        index = int(callback.data.split(":", 1)[1])
        role = ALL_ROLES[index]
    except (ValueError, IndexError):
        return await callback.answer("Некорректное звание", show_alert=True)
    data = await state.get_data()
    target = data.get("admin_role_target")
    if not target:
        await state.clear()
        return await callback.answer("Игрок не выбран", show_alert=True)
    set_role(int(target), role)
    log_action(callback.from_user.id, callback.from_user.full_name,
               f"Выдал звание {role} игроку {target}", "admin")
    log_player_action(callback.from_user.id, callback.from_user.full_name,
                      f"Получено звание: {role}", target_id=int(target), category="admin")
    await state.clear()
    await callback.message.answer(f"✅ Игроку <code>{target}</code> выдано звание {html.escape(role)}.", parse_mode="HTML")
    await callback.answer("Звание выдано")


@router.callback_query(F.data == "admin_panel:admins")
async def cb_admin_panel_admins(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return await callback.answer("Нет доступа", show_alert=True)
    current = sorted({str(x) for x in load_admins()} | {str(CREATOR_ID)})
    await callback.message.answer("👥 <b>Администраторы:</b>\n" + "\n".join(f"• <code>{html.escape(x)}</code>" for x in current), parse_mode="HTML")
    await callback.answer()


@router.callback_query(F.data == "admin_panel:close")
async def cb_admin_panel_close(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return await callback.answer("Нет доступа", show_alert=True)
    await callback.message.edit_reply_markup(reply_markup=None)
    await callback.answer("Панель закрыта")


@router.message(Command("admins"))
async def cmd_admins(message: Message):
    if not await _require_admin(message):
        return
    current = sorted({str(x) for x in load_admins()} | {str(CREATOR_ID)})
    await message.answer("👥 Администраторы:\n" + "\n".join(f"• <code>{x}</code>" for x in current), parse_mode="HTML")


@router.message(Command("addadmin"))
async def cmd_addadmin(message: Message, command: CommandObject):
    if not message.from_user or message.from_user.id != CREATOR_ID:
        return await message.answer("❌ Добавлять администраторов может только создатель.")
    raw = (command.args or "").strip()
    target = resolve_user_id(raw)
    if target is None:
        return await message.answer("Использование: /addadmin ID или /addadmin @ник (ник должен быть известен боту)")
    add_admin_db(int(target))
    admins.add(str(target))
    log_action(message.from_user.id, message.from_user.full_name, f"Добавил администратора {target}", "admin")
    await message.answer(f"✅ Пользователь <code>{target}</code> добавлен в администраторы.", parse_mode="HTML")


@router.message(Command("deladmin"))
async def cmd_deladmin(message: Message, command: CommandObject):
    if not message.from_user or message.from_user.id != CREATOR_ID:
        return await message.answer("❌ Удалять администраторов может только создатель.")
    raw = (command.args or "").strip()
    target = resolve_user_id(raw)
    if target is None:
        return await message.answer("Использование: /deladmin ID или /deladmin @ник")
    if int(target) == CREATOR_ID:
        return await message.answer("❌ Нельзя удалить создателя.")
    remove_admin_db(int(target))
    admins.discard(str(target))
    log_action(message.from_user.id, message.from_user.full_name, f"Удалил администратора {target}", "admin")
    await message.answer(f"✅ Пользователь <code>{target}</code> удалён из администраторов.", parse_mode="HTML")


@router.message(Command("delrole"))
async def cmd_delrole(message: Message, command: CommandObject):
    if not await _require_admin(message):
        return
    target_id, target_name = _moderation_target(message, command.args or "")
    if target_id is None:
        return await message.answer("Использование: ответь на сообщение или /delrole ID/@ник")
    if not del_role(target_id):
        return await message.answer("У игрока уже звание новичка либо его профиль не найден.")
    log_action(message.from_user.id, message.from_user.full_name,
               f"Снял звание игроку {target_id}", "admin")
    log_player_action(message.from_user.id, message.from_user.full_name,
                      "Снял звание", target_id=target_id,
                      target_name=target_name, category="admin")
    await message.answer(f"✅ Звание игрока <code>{target_id}</code> сброшено до 🥉 Новичок.", parse_mode="HTML")


@router.message(Command("logs"))
async def cmd_logs(message: Message, command: CommandObject):
    if not message.from_user or message.from_user.id != CREATOR_ID:
        return await message.answer("❌ Команда доступна только создателю.")
    parts = (command.args or "").split()
    log_type = parts[0] if parts else "admin"
    try:
        limit = max(1, min(int(parts[1]), 100)) if len(parts) > 1 else 30
    except ValueError:
        return await message.answer("Количество должно быть числом. Пример: /logs moderation 30")
    content = get_logs(log_type, limit)
    escaped = html.escape(content)
    while len(escaped) > 3500 and content:
        content = content[len(content) // 10 + 1:]
        escaped = html.escape(content)
    await message.answer(f"<b>Логи: {html.escape(log_type)}</b>\n<pre>{escaped}</pre>", parse_mode="HTML")


@router.message(Command("adminhelp"))
async def cmd_adminhelp(message: Message):
    if not is_admin(message.from_user.id):
        return await message.answer("❌ У тебя нет доступа. Введи /admin пароль.")
    await message.answer(get_adminhelp_text(message.from_user.id), parse_mode="Markdown")


@router.message(Command("rules"))
@router.message(Command("rule"))
async def cmd_rules(message: Message):
    text = (
        "📜 **ПРАВИЛА СЕРВЕРА SHUTKA SMP** 📜\n\n"
        "🚫 **ЧТО СТРОГО ЗАПРЕЩЕНО (Бан):**\n"
        "• Читы, X-Ray, полеты, автокликеры, ESP.\n"
        "• Скины, дающие невидимость (скрывающие хитбокс).\n"
        "• Дюп предметов, багоюз сервера или бота.\n"
        "• Соучастие с читером.\n"
        "• Продажа игровых ценностей за реальные деньги.\n"
        "• Реклама сторонних проектов/серверов.\n\n"
        "⚠️ **НАКАЗУЕМЫЕ НАРУШЕНИЯ (Мут/Варн/Бан):**\n"
        "• Спам, флуд, засорение чата.\n"
        "• Нацизм, расизм, доксинг.\n"
        "• Скам (обман) при торговле. (1 раз - бан 1 день, 2 раз - неделя, 3 раз - навсегда).\n"
        "• Кемпинг спавна и целенаправленный таргет (преследование 24/7).\n\n"
        "✅ **ЧТО РАЗРЕШЕНО:**\n"
        "• Воровство, гриферство, рейды на базы.\n"
        "• Убийства (PvP), если это не таргет.\n"
        "• Легкий трэштолк (без перехода на личности).\n"
        "• Создание бизнесов и торговля.\n\n"
        "🛡 **АДМИНИСТРАЦИЯ:**\n"
        "• Если наказание несправедливо, пиши `/helpban`.\n"
        "• Админы не участвуют в игровых конфликтах."
    )
    await message.answer(text, parse_mode="Markdown")


@router.chat_join_request()
async def process_join_request(request: ChatJoinRequest):
    status = get_reg_status(request.from_user.id)
    try:
        if status == "approved":
            await request.bot.approve_chat_join_request(chat_id=request.chat.id, user_id=request.from_user.id)
            inviter_id = get_and_clear_invited_by(request.from_user.id)
            if inviter_id:
                features.add_invite_progress(inviter_id)
                try:
                    await request.bot.send_message(inviter_id, "🎉 Ваш приглашенный друг вступил в чат! +1 приглашение.")
                except Exception:
                    pass
        else:
            if status in ("rejected", "new"):
                await request.bot.decline_chat_join_request(chat_id=request.chat.id, user_id=request.from_user.id)
    except Exception as e:
        print(f"Ошибка при обработке заявки: {e}")


REG_QUESTIONS = [
    "Как тебя зовут?",
    "Твой ник в Minecraft?",
    "Сколько тебе лет?",
    "Из какой ты страны/города?",
    "Как давно играешь в Minecraft?",
    "Есть ли опыт игры на SMP?",
    "Сколько часов в день планируешь играть?",
    "Есть ли микрофон?",
    "Согласен с правилами? (Гриф можно, таргет/спавн-килл нельзя)",
    "Почему хочешь играть у нас?",
]
REG_STATES = [RegForm.q1, RegForm.q2, RegForm.q3, RegForm.q4, RegForm.q5,
              RegForm.q6, RegForm.q7, RegForm.q8, RegForm.q9, RegForm.q10]
REG_ANSWER_MAX = 200


@router.message(StateFilter(*REG_STATES), F.text, ~F.text.startswith("/"))
async def reg_answer(message: Message, state: FSMContext):
    current = await state.get_state()
    index = next((i for i, st in enumerate(REG_STATES) if st.state == current), None)
    if index is None:
        return
    answer = (message.text or "").strip()
    if not answer:
        return await message.answer("❌ Ответ не может быть пустым.")
    if len(answer) > REG_ANSWER_MAX:
        return await message.answer(f"❌ Слишком длинный ответ. Максимум {REG_ANSWER_MAX} символов — сократи, пожалуйста.")
    await state.update_data(**{f"q{index + 1}": answer})
    if index + 1 < len(REG_STATES):
        await state.set_state(REG_STATES[index + 1])
        return await message.answer(
            f"Вопрос {index + 2} из 11:\n{REG_QUESTIONS[index + 1]} (/cancel для отмены)",
            parse_mode="Markdown")
    await state.set_state(RegForm.q11)
    await message.answer(
        "Вопрос 11 из 11 — история персонажа:\n"
        "Расскажи предысторию своего персонажа: кто он, откуда пришёл, "
        "что с ним произошло и какие у него цели.\n\n"
        "Напиши `Нет истории`, если пока не придумал.\n"
        "Для отмены анкеты напиши /cancel.",
        parse_mode="Markdown")


@router.message(RegForm.q11, F.text, ~F.text.startswith("/"))
async def reg_q11(message: Message, state: FSMContext):
    character_story = (message.text or "").strip()
    if not character_story:
        return await message.answer("❌ Напиши историю персонажа или ответь: Нет истории.")
    if len(character_story) > 3500:
        return await message.answer("❌ История слишком длинная. Максимум 3500 символов.")
    await state.update_data(q11=character_story)
    data = await state.get_data()
    user = message.from_user
    esc = lambda value: html.escape(str(value if value is not None else "—"))
    story_preview = character_story if len(character_story) <= 1500 else character_story[:1500] + "… (полностью: /charhistory " + str(user.id) + ")"
    username = f"@{user.username}" if user.username else "без username"
    text = (
        f"📝 <b>НОВАЯ АНКЕТА</b>\n\n👤 От: {esc(user.full_name)} ({esc(username)})\n🆔 ID: <code>{user.id}</code>\n\n"
        f"1. Имя: {esc(data.get('q1'))}\n2. Ник в Minecraft: {esc(data.get('q2'))}\n3. Возраст: {esc(data.get('q3'))}\n"
        f"4. Город: {esc(data.get('q4'))}\n5. Опыт: {esc(data.get('q5'))}\n6. Опыт SMP: {esc(data.get('q6'))}\n"
        f"7. Часов: {esc(data.get('q7'))}\n8. Микрофон: {esc(data.get('q8'))}\n9. Правила: {esc(data.get('q9'))}\n"
        f"10. Причина: {esc(data.get('q10'))}\n11. История персонажа: {esc(story_preview)}"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Одобрить", callback_data=f"appr_reg_{user.id}"),
        InlineKeyboardButton(text="❌ Отклонить", callback_data=f"rej_reg_{user.id}")
    ]])
    sent_msg = None
    for chat_id in (CREATOR_ID, ADMIN_GROUP_ID):
        try:
            sent_msg = await message.bot.send_message(chat_id, text, reply_markup=kb, parse_mode="HTML")
            break
        except Exception:
            logging.exception("Не удалось отправить анкету в чат %s", chat_id)
    if sent_msg is None:
        await state.clear()
        return await message.answer(
            "❌ Не удалось доставить анкету администрации. Попробуй отправить её заново чуть позже: /start")
    set_character_history(user.id, character_story)
    await state.clear()
    set_reg_status(user.id, "pending")
    try:
        await message.bot.pin_chat_message(chat_id=sent_msg.chat.id, message_id=sent_msg.message_id)
    except Exception:
        pass
    await message.answer("✅ Анкета отправлена администрации! Жди решения.")


async def _mark_application_message(callback: CallbackQuery, suffix: str):
    message = callback.message
    if message is None:
        return
    try:
        await message.edit_text(((message.text or "") + suffix)[:4096], reply_markup=None)
    except Exception:
        try:
            await message.edit_reply_markup(reply_markup=None)
        except Exception:
            logging.warning("Не удалось обновить сообщение с анкетой")


@router.callback_query(F.data.startswith("appr_reg_"))
async def approve_reg(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return await callback.answer("Нет доступа", show_alert=True)
    try:
        await callback.bot.unpin_chat_message(chat_id=callback.message.chat.id, message_id=callback.message.message_id)
    except Exception:
        pass
    user_id = int(callback.data.split("_")[2])
    if get_reg_status(user_id) != "pending":
        return await callback.answer("Эта заявка уже обработана.", show_alert=True)
    set_reg_status(user_id, "approved")
    rejections = load_rejections()
    rejections.pop(str(user_id), None)
    save_rejections(rejections)
    await _mark_application_message(callback, "\n\n✅ ОДОБРЕНО")
    inviter_id = get_and_clear_invited_by(user_id)
    if inviter_id:
        features.add_invite_progress(inviter_id)
        try:
            await callback.bot.send_message(inviter_id, "🎉 Ваш приглашенный друг был одобрен! +1 приглашение.")
        except Exception:
            pass
    try:
        await callback.bot.send_message(user_id, f"🎉 Заявка одобрена!\nСсылка: {SERVER_LINK}")
    except Exception:
        pass
    try:
        await callback.bot.approve_chat_join_request(chat_id=GENERAL_CHAT_ID, user_id=user_id)
    except Exception:
        pass
    await callback.answer("Одобрено!")


@router.callback_query(F.data.startswith("rej_reg_"))
async def reject_reg(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return await callback.answer("Нет доступа", show_alert=True)
    try:
        await callback.bot.unpin_chat_message(chat_id=callback.message.chat.id, message_id=callback.message.message_id)
    except Exception:
        pass
    user_id = int(callback.data.split("_")[2])
    if get_reg_status(user_id) != "pending":
        return await callback.answer("Эта заявка уже обработана.", show_alert=True)
    set_reg_status(user_id, "rejected")
    rejections = load_rejections()
    rejections[str(user_id)] = time.time()
    save_rejections(rejections)
    await _mark_application_message(callback, "\n\n❌ ОТКЛОНЕНО")
    try:
        await callback.bot.send_message(user_id, "❌ Заявка отклонена. Через 24 часа можно подать заново.")
    except Exception:
        pass
    await callback.answer("Отклонено")


@router.message(Command("ip"))
async def cmd_ip(message: Message):
    if not check_approved(message.from_user.id):
        return await message.answer("❌ Сначала пройди регистрацию (/start) и дождись одобрения админов!")
    text = (
        "🎮 **ДАННЫЕ ДЛЯ ПОДКЛЮЧЕНИЯ**\n\n"
        "📱 **Для Bedrock (Телефон/Консоль):**\n"
        f"▪️ Адрес: `{SERVER_IP}`\n"
        f"▪️ Порт: `{SERVER_PORT}`\n\n"
        "💻 **Для Java (ПК):**\n"
        f"▪️ IP: `{SERVER_IP}:{SERVER_PORTPC}`"
    )
    await message.answer(text, parse_mode="Markdown")


@router.message(Command("100"))
@router.message(Command("goal"))
async def cmd_goal(message: Message):
    if not check_approved(message.from_user.id):
        return await message.answer("❌ Сначала пройди регистрацию (/start) и дождись одобрения!")
    data = load_data()
    approved_count = sum(1 for p in data.values() if isinstance(p, dict) and p.get("reg_status") == "approved")
    text = (
        f"🚀 **ГЛОБАЛЬНАЯ ЦЕЛЬ СЕРВЕРА: {approved_count} / 100 ИГРОКОВ!** 🚀\n\n"
        f"Мы активно развиваемся и готовим для вас кое-что грандиозное!\n"
        f"Как только мы наберем **100 одобренных игроков**, наступит эпоха перемен:\n\n"
        f"1️⃣ **Смена хостинга на лучший из лучших:** Забудьте о лагах и вылетах. Сервер станет максимально стабильным и быстрым!\n"
        f"2️⃣ **Огромная раздача подарочков:** Мы устроим глобальный ивент, где каждый получит ценные ресурсы, монеты и уникальные статусы!\n\n"
        f"🔥 *Зови друзей, подавай заявки и играй с нами! Чем ближе мы к сотне, тем круче будет награда.*"
    )
    await message.answer(text, parse_mode="Markdown")


@router.message(Command("forbes"))
async def cmd_forbes(message: Message):
    if not check_approved(message.from_user.id):
        return await message.answer("❌ Сначала /start")
    players = get_forbes_players()
    text = "📖 КНИГА ФОРБС\n\n"
    if not players:
        text += "Пока что список пуст. Стань первым!\n"
    else:
        for i, uid in enumerate(players, 1):
            try:
                uid_int = int(uid)
            except (ValueError, TypeError):
                continue
            bal = get_balance(uid_int)
            role = get_role(uid_int)
            text += f"{i}. [{role}] `{uid}` — {bal} монет\n"
    kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="💵 Вступить (50,000 монет)", callback_data="join_forbes")]])
    await message.answer(text, reply_markup=kb, parse_mode="Markdown")


@router.callback_query(F.data == "join_forbes")
async def process_join_forbes(callback: CallbackQuery):
    if not check_approved(callback.from_user.id):
        return await callback.answer("❌ Сначала /start", show_alert=True)
    players = get_forbes_players()
    if str(callback.from_user.id) in players:
        return await callback.answer("❌ У вас уже есть активная подписка в Форбс!", show_alert=True)
    if join_forbes(callback.from_user.id, 50000):
        await callback.message.answer("🎉 Ты добавлен в Книгу Форбс на 30 дней!")
    else:
        await callback.message.answer("❌ Недостаточно монет (нужно 50,000).")
    await callback.answer()


@router.message(Command("biz"))
async def cmd_biz(message: Message):
    if not check_approved(message.from_user.id):
        return await message.answer("❌ Сначала /start")
    biz = business.get_user_biz(message.from_user.id)
    if not biz:
        await message.answer("🏢 У вас нет бизнеса. Открыть можно за 20,000 монет.",
                             reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                                 [InlineKeyboardButton(text="🏗 Открыть бизнес (20k)", callback_data="biz_create")]]))
        return
    text = (
        f"🏢 Ваш бизнес: {escape_markdown(biz['type'])}\n"
        f"⭐ Уровень: {biz['level']} / 5\n"
        f"💰 В кассе: {biz['cash']} монет\n"
        f"📉 Долг по налогам: {biz['debt']} монет\n\n"
        f"(Прибыль раз в 24 часа, налог 10%)"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="💵 Собрать прибыль", callback_data="biz_collect")],
        [InlineKeyboardButton(text="📈 Прокачать", callback_data="biz_upgrade")],
        [InlineKeyboardButton(text="⚔️ Ограбить конкурента", callback_data="biz_raid_start")],
        [InlineKeyboardButton(text="💳 Оплатить налог", callback_data="biz_paytax")]
    ])
    await message.answer(text, reply_markup=kb, parse_mode="Markdown")


@router.callback_query(F.data == "biz_create")
async def biz_create(callback: CallbackQuery, state: FSMContext):
    if not check_approved(callback.from_user.id):
        return await callback.answer("❌ Сначала пройдите регистрацию.", show_alert=True)
    if business.get_user_biz(callback.from_user.id):
        return await callback.answer("У вас уже есть бизнес.", show_alert=True)
    if await state.get_state() == BizForm.waiting_type.state:
        return await callback.answer("Ты уже вводишь название бизнеса — отправь его или /cancel.", show_alert=True)
    if get_balance(callback.from_user.id) < 20000:
        return await callback.answer("❌ Недостаточно монет (нужно 20k)!", show_alert=True)
    await state.set_state(BizForm.waiting_type)
    await callback.message.answer("Напиши, какой у тебя бизнес (например: Ферма, Шахта). /cancel — отмена:")
    await callback.answer()


@router.message(BizForm.waiting_type, F.text, ~F.text.startswith("/"))
async def biz_create_process(message: Message, state: FSMContext):
    if not check_approved(message.from_user.id):
        await state.clear()
        return await message.answer("❌ Сначала пройдите регистрацию.")
    biz_name = message.text.strip()
    if not biz_name or len(biz_name) > 50:
        return await message.answer("Название бизнеса должно быть от 1 до 50 символов.")
    if business.get_user_biz(message.from_user.id):
        await state.clear()
        return await message.answer("❌ У тебя уже есть бизнес.")
    if not remove_money(message.from_user.id, 20000, "Открытие бизнеса"):
        await state.clear()
        return await message.answer("❌ Недостаточно монет (нужно 20 000). Монеты не списаны.")
    try:
        created = business.create_biz(message.from_user.id, biz_name)
    except Exception:
        logging.exception("Ошибка создания бизнеса")
        created = False
    await state.clear()
    if not created or not business.get_user_biz(message.from_user.id):
        add_money(message.from_user.id, 20000, "Возврат: бизнес не создан")
        return await message.answer("❌ Не удалось создать бизнес. 20 000 монет возвращены.")
    log_player_action(message.from_user.id, message.from_user.full_name,
                      f"Открыл бизнес: {biz_name}", target_name=biz_name, category="business")
    await message.answer("✅ Бизнес успешно открыт! Жди 24 часа для первой прибыли.")


@router.callback_query(F.data == "biz_collect")
async def biz_collect(callback: CallbackQuery):
    if not check_approved(callback.from_user.id):
        return await callback.answer("❌ Сначала пройдите регистрацию.", show_alert=True)
    res = business.collect_biz(callback.from_user.id)
    if "error" in res:
        return await callback.answer(res["error"], show_alert=True)
    if "theft" in res:
        await callback.message.answer(
            f"🚨 Случайный сотрудник украл всю кассу!\nПотеряно: {res['lost_cash']} монет.",
            parse_mode="Markdown")
    else:
        add_money(callback.from_user.id, res["income"], "Прибыль с бизнеса")
        features.add_quest_progress(callback.from_user.id, "businessman", res["income"])
        log_player_action(callback.from_user.id, callback.from_user.full_name,
                          f"Собрал прибыль бизнеса: {res['income']} монет; налог {res['tax']}",
                          category="business")
        await callback.message.answer(f"💵 Собрано: {res['income']} монет.\nУплачен налог: {res['tax']} монет.")
    await callback.answer()


@router.callback_query(F.data == "biz_upgrade")
async def biz_upgrade(callback: CallbackQuery):
    if not check_approved(callback.from_user.id):
        return await callback.answer("❌ Сначала пройдите регистрацию.", show_alert=True)
    res = business.upgrade_biz_atomic(callback.from_user.id)
    if "error" in res:
        return await callback.answer(res["error"], show_alert=True)
    log_player_action(callback.from_user.id, callback.from_user.full_name,
                      f"Улучшил бизнес до уровня {res['next_level']}; потрачено {res['cost']}",
                      category="business")
    await callback.message.answer(f"📈 Бизнес улучшен до {res['next_level']} уровня!\nСписано: {res['cost']} монет.", parse_mode="Markdown")
    await callback.answer()


@router.callback_query(F.data == "biz_paytax")
async def biz_paytax(callback: CallbackQuery):
    if not check_approved(callback.from_user.id):
        return await callback.answer("❌ Сначала пройдите регистрацию.", show_alert=True)
    res = business.pay_tax_atomic(callback.from_user.id)
    if res == "no_debt":
        return await callback.answer("У вас нет долгов!", show_alert=True)
    if isinstance(res, dict) and "error" in res:
        return await callback.answer(res["error"], show_alert=True)
    log_player_action(callback.from_user.id, callback.from_user.full_name,
                      f"Погасил налоговый долг: {res['debt']} монет", category="business")
    await callback.message.answer("✅ Долг по налогам погашен. Бизнес снова работает!")
    await callback.answer()


@router.callback_query(F.data == "biz_raid_start")
async def biz_raid_start(callback: CallbackQuery, state: FSMContext):
    if not check_approved(callback.from_user.id):
        return await callback.answer("❌ Сначала пройдите регистрацию.", show_alert=True)
    cd = business.get_raid_cooldown(callback.from_user.id)
    if cd > 0:
        hours = cd // 3600
        mins = (cd % 3600) // 60
        return await callback.answer(f"❌ Вы недавно грабили. Ждите {hours} ч. {mins} мин.", show_alert=True)
    await state.set_state(BizForm.waiting_raid_id)
    await callback.message.answer("Введи ID, @ник или ник владельца бизнеса, которого хочешь ограбить (/cancel — отмена):", parse_mode="Markdown")
    await callback.answer()


@router.message(BizForm.waiting_raid_id, F.text, ~F.text.startswith("/"))
async def biz_raid_process(message: Message, state: FSMContext):
    if not check_approved(message.from_user.id):
        await state.clear()
        return await message.answer("❌ Сначала пройдите регистрацию.")
    await state.clear()
    target_id = resolve_user_id(message.text)
    if not target_id:
        return await message.answer("❌ Игрок не найден. Убедись, что он писал боту.")
    if target_id == message.from_user.id:
        return await message.answer("❌ Вы не можете ограбить свой собственный бизнес!")
    res = business.raid_biz(message.from_user.id, target_id)
    if "error" in res:
        return await message.answer(res["error"])
    if res["success"]:
        add_money(message.from_user.id, res["stolen"], "Ограбление бизнеса")
        target_data = get_player(target_id)
        target_name = target_data.get("username") or str(target_id)
        log_player_action(message.from_user.id, message.from_user.full_name,
                          f"Ограбил бизнес игрока {target_name}; украдено {res['stolen']} монет",
                          target_id=target_id, target_name=target_name, category="business")
        await message.answer(f"⚔️ **Ограбление успешно!**\nВы украли {res['stolen']} монет из кассы.", parse_mode="Markdown")
    else:
        penalty = res["penalty"]
        target_data = get_player(target_id)
        target_name = target_data.get("username") or str(target_id)
        log_player_action(message.from_user.id, message.from_user.full_name,
                          f"Неудачная попытка ограбления бизнеса игрока {target_name}",
                          target_id=target_id, target_name=target_name, category="business")
        removed = remove_money(message.from_user.id, penalty, "Штраф за провал ограбления")
        if not removed:
            balances = load_balances()
            current_bal = balances.get(str(message.from_user.id), 0)
            if current_bal > 0:
                remove_money(message.from_user.id, current_bal, "Штраф за провал (обнуление)")
                penalty = current_bal
        await message.answer(
            f"🛡 **Охрана отбила атаку!**\nВы ушли ни с чем, а также заплатили штраф **{penalty}** монет (7% от попытки кражи).",
            parse_mode="Markdown")


@router.message(Command("clan"))
async def cmd_clan(message: Message, command: CommandObject):
    if not check_approved(message.from_user.id):
        return
    clan = features.get_clan(message.from_user.id)
    if not command.args:
        if clan:
            members = ", ".join([f"`{m}`" for m in clan["members"]])
            await message.answer(
                f"🛡 **Клан:** {escape_markdown(clan['name'])}\n"
                f"👑 Лидер: `{clan['leader']}`\n"
                f"👥 Участники: {members}",
                parse_mode="Markdown")
        else:
            await message.answer(
                "Нет клана.\n"
                "`/clan create <имя>` — создать (50к)\n"
                "`/clan join <имя>` — вступить",
                parse_mode="Markdown")
        return
    args = command.args.split(maxsplit=1)
    sub = args[0].lower()
    if sub == "create" and len(args) > 1:
        success, msg = features.create_clan(message.from_user.id, args[1])
        if success:
            features.add_quest_progress(message.from_user.id, "clansman", 1)
            log_player_action(message.from_user.id, message.from_user.full_name,
                              f"Создал клан: {args[1]}", target_name=args[1], category="clans")
        await message.answer(f"{'✅' if success else '❌'} {msg}")
        return
    if sub == "join" and len(args) > 1:
        if features.get_clan(message.from_user.id):
            return await message.answer("❌ Ты уже состоишь в клане.")
        clan_name = args[1]
        try:
            res = features.join_clan(message.from_user.id, clan_name)
            if isinstance(res, tuple):
                success, msg = res
            else:
                success, msg = bool(res), ("Ты вступил в клан!" if res else "Не удалось вступить.")
            await message.answer(f"{'✅' if success else '❌'} {msg}")
            if success:
                features.add_quest_progress(message.from_user.id, "clansman", 1)
                log_player_action(message.from_user.id, message.from_user.full_name,
                                  f"Вступил в клан: {clan_name}", target_name=clan_name, category="clans")
        except Exception as e:
            await message.answer(f"❌ Ошибка вступления: {e}")
        return
    await message.answer("❌ Неизвестная подкоманда. Используй `create` или `join`.", parse_mode="Markdown")


@router.message(Command("duel"))
async def cmd_duel(message: Message, command: CommandObject):
    if not check_approved(message.from_user.id):
        return
    if not message.reply_to_message:
        return await message.answer("❌ Ответьте на игрока.")
    if not command.args:
        return await message.answer("❌ `/duel <сумма>`", parse_mode="Markdown")
    target = message.reply_to_message.from_user
    if target.id == message.from_user.id:
        return
    try:
        amount = int(command.args)
    except ValueError:
        return await message.answer("❌ Укажите целое число.")
    if amount <= 0:
        return await message.answer("❌ Сумма должна быть больше нуля.")
    if get_balance(message.from_user.id) < amount:
        return await message.answer("❌ Нет денег.")
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⚔️ Принять",
                              callback_data=f"duel_accept_{message.from_user.id}_{target.id}_{amount}")],
        [InlineKeyboardButton(text="❌ Отклонить", callback_data=f"duel_decline_{target.id}")]
    ])
    log_player_action(message.from_user.id, message.from_user.full_name,
                      f"Вызвал игрока {target.full_name} на дуэль со ставкой {amount}",
                      target_id=target.id, target_name=target.full_name, category="economy")
    await message.reply(f"⚔️ Вызов на {amount}!", reply_markup=kb, parse_mode="Markdown")


@router.callback_query(F.data.startswith("duel_accept_") | F.data.startswith("duel_decline_"))
async def process_duel(callback: CallbackQuery):
    if not check_approved(callback.from_user.id):
        return await callback.answer("❌ Сначала /start", show_alert=True)
    duel_key = (callback.message.chat.id, callback.message.message_id)
    if _is_processed(processed_duels, duel_key):
        return await callback.answer("Эта дуэль уже обработана.", show_alert=True)
    parts = callback.data.split("_")
    if parts[1] == "decline":
        if callback.from_user.id != int(parts[2]):
            return await callback.answer("Не вам!", show_alert=True)
        _mark_processed(processed_duels, duel_key)
        await callback.message.edit_text("❌ Отклонено.")
        return await callback.answer()
    attacker, target, amt = int(parts[2]), int(parts[3]), int(parts[4])
    if callback.from_user.id != target:
        return await callback.answer("Не ваш вызов!", show_alert=True)
    if amt <= 0:
        return await callback.answer("Некорректная сумма!", show_alert=True)
    if get_balance(attacker) < amt:
        return await callback.answer("У вызывающего игрока уже недостаточно денег!", show_alert=True)
    if get_balance(target) < amt:
        return await callback.answer("Нет денег!", show_alert=True)
    if not remove_money(attacker, amt, "Дуэль"):
        return await callback.answer("Не удалось списать ставку вызывающего.", show_alert=True)
    if not remove_money(target, amt, "Дуэль"):
        add_money(attacker, amt, "Возврат ставки: дуэль не состоялась")
        return await callback.answer("Не удалось списать вашу ставку. Деньги возвращены.", show_alert=True)
    _mark_processed(processed_duels, duel_key)
    winner = random.choice([attacker, target])
    add_money(winner, amt * 2, "Победа")
    features.add_quest_progress(winner, "duelist", 1)
    loser = target if winner == attacker else attacker
    winner_data = get_player(winner)
    loser_data = get_player(loser)
    winner_name = winner_data.get("username") or str(winner)
    loser_name = loser_data.get("username") or str(loser)
    log_player_action(winner, winner_name,
                      f"Победил в дуэли против {loser_name}; выигрыш {amt * 2}",
                      target_id=loser, target_name=loser_name, category="economy")
    await callback.message.edit_text(f"⚔️ Победитель: `{winner}`! Забирает **{amt * 2}**!", parse_mode="Markdown")
    await callback.answer("Дуэль проведена!")


MARKET_PAGE_SIZE = 10

def _market_active_items():
    try:
        items = market.get_all_items()
    except Exception:
        logging.exception("Не удалось прочитать рынок")
        return None
    return {iid: d for iid, d in items.items()
            if isinstance(d, dict) and d.get("item_name")
            and int(d.get("packs_left", 0) or 0) > 0}

def _market_seller_name(seller_id) -> str:
    try:
        p = get_player(int(seller_id)) or {}
    except Exception:
        p = {}
    return str(p.get("username") or f"ID {seller_id}").lstrip("@")

def _mk_parse(data: str):
    parts = data.split("_")
    qty = int(parts[-1])
    iid = "_".join(parts[2:-1])
    return iid, qty

def _render_market_list(items: dict, page: int):
    ids = list(items.keys())
    total_pages = max(1, (len(ids) + MARKET_PAGE_SIZE - 1) // MARKET_PAGE_SIZE)
    page = max(0, min(page, total_pages - 1))
    chunk = ids[page * MARKET_PAGE_SIZE:(page + 1) * MARKET_PAGE_SIZE]
    text = f"🛒 **РЫНОК ИГРОКОВ** · стр. {page + 1}/{total_pages}\n\n"
    rows = []
    for i, iid in enumerate(chunk, start=page * MARKET_PAGE_SIZE + 1):
        d = items[iid]
        name = escape_markdown(str(d["item_name"]))[:26]
        text += f"{i}. {name} — {int(d['price'])} монет (ост. {int(d.get('packs_left', 0))})\n"
        rows.append([InlineKeyboardButton(
            text=f"🛒 {name} · {int(d['price'])}м",
            callback_data=f"mk_open_{iid}")])
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(text="◀", callback_data=f"mk_page_{page - 1}"))
    if page < total_pages - 1:
        nav.append(InlineKeyboardButton(text="Вперёд ▶", callback_data=f"mk_page_{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([InlineKeyboardButton(text="➕ Выставить свой товар", callback_data="mk_sell_hint")])
    return text, InlineKeyboardMarkup(inline_keyboard=rows)

def _render_market_item(iid, qty):
    items = _market_active_items()
    d = items.get(iid) if items else None
    if not d:
        return None, None
    stock = int(d.get("packs_left", 0))
    qty = max(1, min(qty, stock))
    total = int(d["price"]) * qty
    text = (
        f"📦 **{escape_markdown(str(d['item_name']))}**\n\n"
        f"💵 Цена: {int(d['price'])} монет за пачку\n"
        f"📊 В наличии: {stock} пачек\n"
        f"👤 Продавец: @{escape_markdown(_market_seller_name(d['seller_id']))}\n\n"
        f"🔢 Количество: **{qty}**\n"
        f"💰 Итого: **{total}** монет"
    )
    rows = [[
        InlineKeyboardButton(text="➖", callback_data=f"mk_dec_{iid}_{qty}"),
        InlineKeyboardButton(text=f"🛒 Купить {qty}", callback_data=f"mk_buy_{iid}_{qty}"),
        InlineKeyboardButton(text="➕", callback_data=f"mk_inc_{iid}_{qty}"),
    ], [
        InlineKeyboardButton(text="⬅ Назад к рынку", callback_data="mk_page_0"),
    ]]
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


@router.message(Command("market"))
async def cmd_market(message: Message, command: CommandObject):
    if not message.from_user or not check_approved(message.from_user.id):
        return
    items = _market_active_items()
    if items is None:
        return await message.reply("❌ Рынок временно недоступен. Сообщи администрации.")
    if not items:
        return await message.reply("🛒 Рынок пуст.\nВыстави первый лот: /sell")
    page = int(command.args) if (command.args and command.args.isdigit()) else 0
    text, kb = _render_market_list(items, page)
    await message.reply(text, reply_markup=kb, parse_mode="Markdown")

@router.callback_query(F.data.startswith("mk_page_"))
async def cb_market_page(callback: CallbackQuery):
    items = _market_active_items()
    if not items:
        return await callback.answer("Рынок пуст.", show_alert=True)
    text, kb = _render_market_list(items, int(callback.data.split("_")[2]))
    try:
        await callback.message.edit_text(text, reply_markup=kb, parse_mode="Markdown")
    except TelegramBadRequest:
        pass
    await callback.answer()

@router.callback_query(F.data.startswith("mk_open_"))
async def cb_market_open(callback: CallbackQuery):
    iid = callback.data.split("_", 1)[1]
    text, kb = _render_market_item(iid, 1)
    if text is None:
        return await callback.answer("Товар уже купили или сняли с рынка.", show_alert=True)
    try:
        await callback.message.edit_text(text, reply_markup=kb, parse_mode="Markdown")
    except TelegramBadRequest:
        pass
    await callback.answer()

@router.callback_query(F.data.startswith("mk_inc_"))
async def cb_market_inc(callback: CallbackQuery):
    iid, qty = _mk_parse(callback.data)
    text, kb = _render_market_item(iid, qty + 1)
    if text is None:
        return await callback.answer("Товар недоступен.", show_alert=True)
    try:
        await callback.message.edit_text(text, reply_markup=kb, parse_mode="Markdown")
    except TelegramBadRequest:
        pass
    await callback.answer()

@router.callback_query(F.data.startswith("mk_dec_"))
async def cb_market_dec(callback: CallbackQuery):
    iid, qty = _mk_parse(callback.data)
    text, kb = _render_market_item(iid, qty - 1)
    if text is None:
        return await callback.answer("Товар недоступен.", show_alert=True)
    try:
        await callback.message.edit_text(text, reply_markup=kb, parse_mode="Markdown")
    except TelegramBadRequest:
        pass
    await callback.answer()

@router.callback_query(F.data.startswith("mk_buy_"))
async def cb_market_buy(callback: CallbackQuery):
    if not check_approved(callback.from_user.id):
        return await callback.answer("❌ Сначала /start", show_alert=True)
    iid, qty = _mk_parse(callback.data)
    items = _market_active_items()
    d = items.get(iid) if items else None
    if not d:
        return await callback.answer("Товар недоступен.", show_alert=True)
    if qty > int(d.get("packs_left", 0)):
        return await callback.answer("Столько уже нет в наличии.", show_alert=True)
    await conf_buy(callback.from_user, iid, qty, callback.message)
    await callback.answer()

@router.callback_query(F.data == "mk_sell_hint")
async def cb_market_sell_hint(callback: CallbackQuery):
    await callback.answer("Напиши /sell в чате — проведу тебя через оформление.", show_alert=True)

@router.callback_query(F.data.startswith("c_buy_no_"))
async def c_buy_no(callback: CallbackQuery):
    buyer_id = int(callback.data.split("_")[3])
    if callback.from_user.id != buyer_id:
        return await callback.answer("Это не ваша покупка!", show_alert=True)
    await callback.message.edit_text("Отменено.")
    await callback.answer()


@router.callback_query(F.data.startswith("c_buy_"))
async def exec_buy(callback: CallbackQuery):
    if not check_approved(callback.from_user.id):
        return await callback.answer("❌ Сначала /start", show_alert=True)
    parts = callback.data.split("_")
    buyer_id, iid, count = int(parts[2]), parts[3], int(parts[4])
    confirmation_key = (callback.message.chat.id, callback.message.message_id)
    if _is_processed(processed_market_confirmations, confirmation_key):
        return await callback.answer("Эта покупка уже обработана.", show_alert=True)
    if callback.from_user.id != buyer_id:
        return await callback.answer("Это не ваша покупка!", show_alert=True)
    if count < 1 or count > 20:
        return await callback.answer("Некорректное количество!", show_alert=True)
    items = market.get_all_items()
    item = items.get(iid) if isinstance(items, dict) else None
    if not isinstance(item, dict):
        return await callback.answer("Товар больше не существует.", show_alert=True)
    try:
        seller_id = int(item["seller_id"])
        price = int(item["price"])
        packs_left = int(item["packs_left"])
    except (KeyError, TypeError, ValueError):
        return await callback.answer("Ошибка данных товара.", show_alert=True)
    if seller_id == callback.from_user.id:
        return await callback.answer("Нельзя покупать собственный товар.", show_alert=True)
    if count < 1 or count > 20 or packs_left < count or price <= 0:
        return await callback.answer("Нет товара или неверная цена.", show_alert=True)
    total = price * count
    if not remove_money(callback.from_user.id, total, "Покупка на рынке"):
        return await callback.answer("Недостаточно денег.", show_alert=True)
    _mark_processed(processed_market_confirmations, confirmation_key)
    removed = market.remove_packs(iid, count)
    if not removed:
        add_money(callback.from_user.id, total, "Возврат: товар недоступен")
        processed_market_confirmations.pop(confirmation_key, None)
        return await callback.answer("Не удалось завершить покупку: остаток уже изменился. Деньги возвращены.", show_alert=True)
    seller_paid = add_money(seller_id, total, "Продажа")
    if seller_paid is False:
        market.restore_packs(iid, removed, count)
        add_money(callback.from_user.id, total, "Возврат: ошибка выплаты продавцу")
        processed_market_confirmations.pop(confirmation_key, None)
        return await callback.answer("Не удалось выплатить продавцу. Товар и деньги возвращены.", show_alert=True)
    try:
        market.record_sale(iid, count, item.get("item_name"))
    except Exception:
        logging.exception("Не удалось записать статистику продажи рынка")
        remove_money(seller_id, total, "Откат неудачной покупки")
        market.restore_packs(iid, removed, count)
        add_money(callback.from_user.id, total, "Возврат: ошибка учёта продажи")
        processed_market_confirmations.pop(confirmation_key, None)
        return await callback.answer("Ошибка учёта продажи. Покупка отменена, деньги возвращены.", show_alert=True)
    log_player_action(callback.from_user.id, callback.from_user.full_name,
                      f"Купил {count} шт. {item.get('item_name')} за {total}",
                      target_id=seller_id, category="market")
    features.add_quest_progress(seller_id, "trader", total)
    await callback.message.edit_text("✅ Куплено!")
    await callback.answer()


@router.message(Command("deposit"))
async def cmd_deposit(message: Message, command: CommandObject):
    if not check_approved(message.from_user.id):
        return
    uid = message.from_user.id
    credit = features.get_user_credit(uid, message.from_user.username or message.from_user.full_name)
    if credit:
        if credit.get("defaulted"):
            return await message.answer("❌ Вам отказано в депозите. У вас испорченная кредитная история.")
        return await message.answer(
            "❌ Вы не можете пополнять депозит, пока у вас есть активный кредит. Сначала погасите его!")
    rate, is_bonus = features.get_current_interest_rate()
    rate_percent = int(rate * 100)
    if not command.args:
        dep = features.get_deposit(uid)
        text = f"🏦 **Ваш депозит:** `{dep}` монет.\n📈 **Текущая ставка:** {rate_percent}% в неделю.\n"
        if is_bonus:
            text += "🔥 *Бонус +5% активен!*\n"
        text += "\nПоложить: `/deposit <сумма>`\nСнять: `/withdraw`"
        return await message.answer(text, parse_mode="Markdown")
    try:
        amount = int(command.args)
    except ValueError:
        return await message.answer("❌ Введи число.")
    if amount <= 0:
        return await message.answer("❌ Сумма должна быть больше нуля.")
    if features.deposit_money(uid, amount):
        log_player_action(uid, message.from_user.full_name,
                          f"Положил на депозит {amount} монет", category="economy")
        await message.answer(f"✅ Вы положили {amount} монет.")
    else:
        await message.answer("❌ Недостаточно монет.")


@router.message(Command("withdraw"))
async def cmd_withdraw(message: Message):
    if not check_approved(message.from_user.id):
        return
    amount = features.withdraw_deposit(message.from_user.id)
    if amount > 0:
        log_player_action(message.from_user.id, message.from_user.full_name,
                          f"Снял с депозита {amount} монет", category="economy")
        await message.answer(f"✅ Вы сняли {amount} монет!")
    else:
        await message.answer("❌ Пустой депозит.")


@router.message(Command("credit"))
async def cmd_credit(message: Message, command: CommandObject):
    if not check_approved(message.from_user.id):
        return
    uid = message.from_user.id
    uname = message.from_user.username or message.from_user.full_name
    credit = features.get_user_credit(uid, uname)
    if credit:
        if credit.get("defaulted"):
            return await message.answer(f"❌ Вам отказано в кредите.\n\n{credit['bad_history']}")
        return await message.answer(
            f"💳 У вас есть активный кредит.\nОстаток долга: {credit['remaining_debt']} монет.\nОплатить: `/paycredit <сумма>`",
            parse_mode="Markdown")
    if not command.args:
        rules = (
            "💳 **ПРАВИЛА КРЕДИТОВАНИЯ**\n\n"
            "1. Вы берете кредит под 10%.\n"
            "2. Вы обязуетесь вернуть **половину** долга в течение **30 дней**.\n"
            "3. Если вы не вернете половину вовремя, ваш бизнес будет изъят, а кредитная история испорчена!\n"
            "4. Пока кредит не погашен, вы НЕ МОЖЕТЕ делать депозиты.\n\n"
            "Чтобы взять кредит, напишите: `/credit <сумма>`"
        )
        return await message.answer(rules, parse_mode="Markdown")
    try:
        amount = int(command.args)
    except ValueError:
        return await message.answer("❌ Введи число.")
    if amount <= 0:
        return await message.answer("❌ Сумма кредита должна быть больше нуля.")
    success, msg = features.take_credit(uid, amount)
    if success:
        log_player_action(uid, message.from_user.full_name,
                          f"Взял кредит {amount} монет", category="economy")
    await message.answer(f"{'✅' if success else '❌'} {msg}")


@router.message(Command("paycredit"))
async def cmd_paycredit(message: Message, command: CommandObject):
    if not check_approved(message.from_user.id):
        return
    if not command.args:
        return await message.answer("💳 Формат: `/paycredit <сумма>`", parse_mode="Markdown")
    try:
        amount = int(command.args)
    except ValueError:
        return await message.answer("❌ Введи число.")
    if amount <= 0:
        return await message.answer("❌ Сумма должна быть больше 0.")
    uid = message.from_user.id
    credit = features.get_user_credit(uid)
    if not credit:
        return await message.answer("❌ У вас нет активного кредита.")
    if credit.get("defaulted"):
        return await message.answer("❌ Кредит уже испорчен — оплата невозможна.")
    remaining = credit.get("remaining_debt", credit.get("debt", 0))
    if amount > remaining:
        return await message.answer(f"❌ Сумма больше остатка долга ({remaining} монет).")
    if get_balance(uid) < amount:
        return await message.answer(f"❌ Недостаточно монет. Баланс: {get_balance(uid)}.")
    success, msg = features.pay_credit(uid, amount)
    if success:
        log_player_action(uid, message.from_user.full_name,
                          f"Погасил кредит на {amount} монет", category="economy")
    await message.answer(f"{'✅' if success else '❌'} {msg}")


@router.message(Command("mycredit"))
async def cmd_mycredit(message: Message):
    if not check_approved(message.from_user.id):
        return
    credit = features.get_user_credit(message.from_user.id,
                                      message.from_user.username or message.from_user.full_name)
    if not credit:
        return await message.answer("✅ У вас нет активных кредитов и проблем с банком.")
    if credit.get("defaulted"):
        return await message.answer(f"🚫 **ВАША КРЕДИТНАЯ ИСТОРИЯ:**\n\n{credit['bad_history']}")
    days_passed = int((time.time() - credit["time"]) / 86400.0)
    days_left = max(0, 30 - days_passed)
    need_total = (int(credit["initial_amount"]) + 1) // 2
    text = (
        f"💳 **ВАШ КРЕДИТ**\n\n"
        f"Взято: {credit['initial_amount']} монет\n"
        f"Остаток долга: {credit['remaining_debt']} монет\n"
        f"Уже выплачено: {credit['paid_so_far']} монет\n\n"
        f"⏳ До дефолта осталось: {days_left} дней.\n"
        f"⚠️ Вам нужно выплатить минимум {need_total} монет за этот месяц, иначе бизнес заберут!"
    )
    await message.answer(text, parse_mode="Markdown")


@router.message(Command("daily"))
async def cmd_daily(message: Message):
    if not check_approved(message.from_user.id):
        return
    success, reward, time_left = features.claim_daily(message.from_user.id)
    if success:
        log_player_action(message.from_user.id, message.from_user.full_name,
                          f"Получил ежедневную награду {reward}", category="economy")
        await message.answer(f"🎁 Бонус: {reward}!", parse_mode="Markdown")
    else:
        hours, mins = time_left // 3600, (time_left % 3600) // 60
        await message.answer(f"⏳ Ждите: {hours} ч. {mins} мин.")


@router.message(Command("casino"))
async def cmd_casino(message: Message, command: CommandObject):
    if not check_approved(message.from_user.id):
        return
    if not command.args:
        return await message.answer("Ставка: `/casino <сумма>`", parse_mode="Markdown")
    try:
        amount = int(command.args)
    except ValueError:
        return await message.answer("❌ Введи число.")
    uid = message.from_user.id
    now = time.time()
    last = casino_cooldown.get(uid, 0)
    remaining = CASINO_COOLDOWN - (now - last)
    if remaining > 0:
        return await message.answer(f"⏳ Подожди {int(remaining) + 1} сек. перед следующей ставкой.")
    if amount < 100:
        return await message.answer("❌ Мин. ставка — 100 монет.")
    if get_balance(uid) < amount:
        return await message.answer("❌ Нет денег.")
    if not remove_money(uid, amount, "Ставка в казино"):
        return await message.answer("❌ Не удалось списать ставку.")
    _mark_processed(casino_cooldown, uid)
    try:
        features.add_quest_progress(uid, "gambler", amount)
    except Exception:
        logging.exception("Не удалось засчитать квест gambler")
    value = random.choices([1, 2, 3, 4, 5, 6], weights=[18, 18, 18, 18, 4, 4], k=1)[0]
    if value in (5, 6):
        win_amount = amount * 2
        add_money(uid, win_amount, "Выигрыш в казино")
        log_player_action(uid, message.from_user.full_name,
                          f"Выиграл в казино: ставка {amount}, выпало {value}, выигрыш {win_amount}",
                          category="economy")
        await message.answer(f"🎲 Выпало **{value}**!\n🎉 Выигрыш: **{win_amount}** монет!", parse_mode="Markdown")
    else:
        log_player_action(uid, message.from_user.full_name,
                          f"Проиграл в казино: ставка {amount}, выпало {value}",
                          category="economy")
        await message.answer(f"🎲 Выпало **{value}**.\n💸 Проигрыш: {amount}.", parse_mode="Markdown")


@router.message(Command("callall"))
async def cmd_callall(message: Message, command: CommandObject):
    if not is_admin(message.from_user.id):
        return await message.answer("❌ Нет прав.")
    if not command.args:
        return await message.answer("❌ `/callall <текст>`", parse_mode="Markdown")
    safe_text = escape_markdown(command.args)
    data = load_data()
    status_msg = await message.answer(f"⏳ Рассылка для {len(data)}...")
    success, failed = 0, 0
    for uid_str in data.keys():
        try:
            await message.bot.send_message(chat_id=int(uid_str), text=safe_text, parse_mode="Markdown")
            success += 1
        except Exception:
            failed += 1
        await asyncio.sleep(0.1)
    await status_msg.edit_text(
        f"✅ Завершено!\nУспешно: `{success}`\nНе доставлено: `{failed}`",
        parse_mode="Markdown")


async def _send_event_private_messages(private_messages, chat_id):
    failed = []
    for item in private_messages or []:
        try:
            await message.bot.send_message(int(item["user_id"]), item["text"])
        except Exception:
            logging.exception("Не удалось отправить личную карточку события user_id=%s", item.get("user_id"))
            failed.append(str(item.get("user_id")))
    if failed:
        await message.bot.send_message(
            chat_id,
            "⚠️ Не удалось отправить личные карточки игрокам: " + ", ".join(failed) +
            ". Им нужно открыть личный чат с ботом и нажать /start."
        )


@router.message(Command("event"))
async def cmd_event(message: Message, command: CommandObject):
    if not message.from_user or not check_approved(message.from_user.id):
        return await message.answer("❌ Сначала пройди регистрацию и дождись одобрения.")
    if message.chat.type not in ("group", "supergroup"):
        return await message.answer("🎮 События запускаются в общем чате SHUTKA SMP.")
    args = (command.args or "").strip()
    if not args:
        result = events.join_event(message.chat.id, message.from_user.id, message.from_user.full_name)
        status = result.get("status")
        if status == "cooldown":
            days = max(1, int(result.get("remaining", 0)) // 86400)
            return await message.answer(f"⏳ Новое событие можно начать через {days} дн.")
        if status == "other_chat":
            return await message.answer("Сейчас уже идёт событие в другом чате.")
        if status == "already":
            return await message.answer(f"Ты уже зарегистрирован. Участников: {result.get('count', 0)}/{events.MIN_PLAYERS}.")
        if status == "joined":
            return await message.answer(f"✅ Ты записан на событие! Участников: {result.get('count', 0)}/{events.MIN_PLAYERS}. Нужно ещё {events.MIN_PLAYERS - result.get('count', 0)}.")
        if status == "started":
            return await message.answer("🎮 Событие уже началось. Используй /event status.")
        if status == "started_now":
            await message.answer(
                f"🎮 <b>СОБЫТИЕ НАЧАЛОСЬ: {html.escape(result.get('title', 'Игра'))}</b>\n\n"
                f"{html.escape(result.get('instructions', ''))}\n\n"
                "Команды: /event status, /event players, /event next, /event vote НОМЕР, /event action НОМЕР.",
                parse_mode="HTML",
            )
            await _send_event_private_messages(result.get("private_messages"), message.chat.id)
            return
        return await message.answer("Не удалось зарегистрироваться на событие.")
    if args.lower() == "cancel":
        result = events.cancel_event(message.chat.id, message.from_user.id, force=is_admin(message.from_user.id))
        status = result.get("status")
        if status == "cancelled":
            return await message.answer("🛑 Событие отменено.")
        if status == "denied":
            return await message.answer("❌ После начала игры отменить её может только ведущий.")
        return await message.answer("Сейчас нет активного события.")
    result = events.handle_command(message.chat.id, message.from_user.id, "/event " + args)
    if not result:
        return await message.answer("Не удалось выполнить команду события.")
    if result.get("text"):
        await message.answer(html.escape(str(result["text"])), parse_mode="HTML")
    if result.get("private_messages"):
        await _send_event_private_messages(result["private_messages"], message.chat.id)


@router.message(Command("champions"))
async def cmd_champions(message: Message, command: CommandObject):
    if not check_approved(message.from_user.id):
        return await message.answer("❌ Сначала /start")
    if not command.args:
        champs = features.get_champions(message.from_user.id)
        if not champs:
            return await message.answer("У вас пока нет титулов Чемпиона.")
        return await message.answer("🏆 Ваши титулы:\n\n" + "\n".join(champs), parse_mode="Markdown")
    target = command.args.strip()
    tid = resolve_user_id(target)
    if not tid:
        return await message.answer("❌ Игрок не найден.")
    champs = features.get_champions(tid)
    if not champs:
        return await message.answer("У этого игрока пока нет титулов Чемпиона.")
    await message.answer(f"🏆 Титулы игрока `{tid}`:\n\n" + "\n".join(champs), parse_mode="Markdown")


# ==================== ДОСКА ОБЪЯВЛЕНИЙ ====================
BOARD_ANNOUNCE_TO_GENERAL = True
BOARD_PAGE_SIZE = 6


def _board_date(timestamp) -> str:
    try:
        return datetime.datetime.fromtimestamp(int(timestamp)).strftime("%d.%m.%Y %H:%M")
    except (TypeError, ValueError, OSError, OverflowError):
        return "—"


def _board_short(text: str, limit: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _render_board_list(filter_key: str = "o", page: int = 0):
    status = board.STATUS_OPEN if filter_key == "o" else "resolved"
    posts = board.list_posts(status=status)
    total_pages = max(1, (len(posts) + BOARD_PAGE_SIZE - 1) // BOARD_PAGE_SIZE)
    page = max(0, min(page, total_pages - 1))
    chunk = posts[page * BOARD_PAGE_SIZE:(page + 1) * BOARD_PAGE_SIZE]
    stats = board.counts()
    title = "🟢 открытые записи" if filter_key == "o" else "📁 закрытые записи"
    text = (
        "📋 <b>ДОСКА ОБЪЯВЛЕНИЙ</b>\n"
        f"🟢 Открытых: {stats['open']} · 📁 Завершённых: {stats['resolved']}\n\n"
        "Здесь можно вынести тему на обсуждение или предложить что-то удалить. "
        "Сначала запись видят все, игроки голосуют и пишут комментарии, затем решает администрация.\n\n"
        f"Сейчас показаны: {title}" + (f" (стр. {page + 1}/{total_pages})" if total_pages > 1 else "")
    )
    if not chunk:
        text += "\n\n<i>Пока здесь пусто.</i>"
    rows = []
    for post in chunk:
        up, down = board.vote_summary(post)
        icon = "🗑" if post.get("kind") == board.KIND_REMOVAL else "💬"
        label = f"{icon} #{post['id']} {_board_short(post.get('title'), 28)} · 👍{up} 👎{down} 💬{len(post.get('comments', []))}"
        if filter_key != "o":
            label = f"{board.STATUSES.get(post.get('status'), '')[:1]} " + label
        rows.append([InlineKeyboardButton(text=label, callback_data=f"bd:v:{post['id']}")])
    if total_pages > 1:
        nav = []
        if page > 0:
            nav.append(InlineKeyboardButton(text="◀", callback_data=f"bd:l:{filter_key}:{page - 1}"))
        if page < total_pages - 1:
            nav.append(InlineKeyboardButton(text="▶", callback_data=f"bd:l:{filter_key}:{page + 1}"))
        rows.append(nav)
    rows.append([
        InlineKeyboardButton(text="➕ Обсуждение", callback_data="bd:new:d"),
        InlineKeyboardButton(text="🗑 Предложить удалить", callback_data="bd:new:r"),
    ])
    rows.append([
        InlineKeyboardButton(text="📁 Завершённые" if filter_key == "o" else "🟢 Открытые",
                             callback_data="bd:l:r:0" if filter_key == "o" else "bd:l:o:0"),
        InlineKeyboardButton(text="🔄 Обновить", callback_data=f"bd:l:{filter_key}:{page}"),
    ])
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


def _render_board_post(post: dict, viewer_id: int):
    up, down = board.vote_summary(post)
    is_open = post.get("status") == board.STATUS_OPEN
    is_author = str(post.get("author_id")) == str(viewer_id)
    viewer_is_admin = is_admin(viewer_id)
    kind_label = board.KINDS.get(post.get("kind"), "Запись")
    text = (
        f"{kind_label} <b>#{post['id']}</b> · {board.STATUSES.get(post.get('status'), '')}\n"
        f"<b>{html.escape(str(post.get('title', '')))}</b>\n\n"
        f"{html.escape(str(post.get('text', '')))}\n\n"
        f"👤 {html.escape(str(post.get('author_name', '?')))} · {_board_date(post.get('created_at'))}\n"
        f"👍 За: <b>{up}</b> · 👎 Против: <b>{down}</b>"
    )
    if post.get("status") != board.STATUS_OPEN and post.get("resolved_at"):
        text += f"\n🏁 Решение: {_board_date(post.get('resolved_at'))}"
    comments = post.get("comments") or []
    if comments:
        text += f"\n\n💬 <b>Комментарии ({len(comments)}):</b>"
        for item in comments[-5:]:
            text += f"\n• <b>{html.escape(str(item.get('name', '?')))}</b>: {html.escape(_board_short(item.get('text'), 200))}"
        if len(comments) > 5:
            text += f"\n<i>…показаны последние 5 из {len(comments)}</i>"
    rows = []
    if is_open:
        if not is_author:
            rows.append([
                InlineKeyboardButton(text=f"👍 За ({up})", callback_data=f"bd:up:{post['id']}"),
                InlineKeyboardButton(text=f"👎 Против ({down})", callback_data=f"bd:dn:{post['id']}"),
            ])
        rows.append([InlineKeyboardButton(text="💬 Комментировать", callback_data=f"bd:cm:{post['id']}")])
    if viewer_is_admin:
        accept_label = "✅ Принять (удалить)" if post.get("kind") == board.KIND_REMOVAL else "✅ Принять"
        rows.append([
            InlineKeyboardButton(text=accept_label, callback_data=f"bd:ok:{post['id']}"),
            InlineKeyboardButton(text="❌ Отклонить", callback_data=f"bd:no:{post['id']}"),
        ])
    if viewer_is_admin or is_author:
        rows.append([InlineKeyboardButton(text="🔒 Закрыть запись", callback_data=f"bd:cl:{post['id']}")])
    if viewer_is_admin:
        rows.append([InlineKeyboardButton(text="🗑 Удалить запись с доски", callback_data=f"bd:del:{post['id']}")])
    back = "bd:l:o:0" if is_open else "bd:l:r:0"
    rows.append([
        InlineKeyboardButton(text="🔄 Обновить", callback_data=f"bd:v:{post['id']}"),
        InlineKeyboardButton(text="⬅ К доске", callback_data=back),
    ])
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


async def _board_edit(message: Message, text: str, kb: InlineKeyboardMarkup):
    try:
        await message.edit_text(text, reply_markup=kb, parse_mode="HTML")
    except TelegramBadRequest as exc:
        if "not modified" not in str(exc).lower():
            raise


async def _board_announce(post_id: int, post: dict):
    try:
        me = await message.bot.me()
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="📋 Открыть доску", url=f"https://t.me/{me.username}?start=board")
        ]])
    except Exception:
        kb = None
    kind_label = board.KINDS.get(post.get("kind"), "Запись")
    text = (
        f"📋 <b>Новая запись на доске #{post_id}</b>\n{kind_label}\n"
        f"<b>{html.escape(str(post.get('title', '')))}</b>\n"
        f"👤 {html.escape(str(post.get('author_name', '?')))}\n\n"
        "Голосуйте и пишете комментарии на доске — потом решение примет администрация."
    )
    targets = [ADMIN_GROUP_ID]
    if BOARD_ANNOUNCE_TO_GENERAL and GENERAL_CHAT_ID != ADMIN_GROUP_ID:
        targets.append(GENERAL_CHAT_ID)
    for chat_id in targets:
        try:
            await message.bot.send_message(chat_id, text, reply_markup=kb, parse_mode="HTML")
        except Exception:
            logging.warning("Не удалось объявить запись доски #%s в чате %s", post_id, chat_id)


async def _send_board_list(message: Message):
    text, kb = _render_board_list("o", 0)
    await message.answer(text, reply_markup=kb, parse_mode="HTML")


@router.message(Command("board"))
async def cmd_board(message: Message):
    if not message.from_user or not check_approved(message.from_user.id):
        return await message.answer("❌ Сначала пройди регистрацию: /start")
    if message.chat.type != "private":
        try:
            me = await message.bot.me()
            kb = InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="📋 Открыть доску в ЛС", url=f"https://t.me/{me.username}?start=board")
            ]])
        except Exception:
            kb = None
        return await message.answer("📋 Доска объявлений открывается в личных сообщениях с ботом.", reply_markup=kb)
    await _send_board_list(message)


@router.callback_query(F.data.startswith("bd:"))
async def cb_board(callback: CallbackQuery, state: FSMContext):
    user = callback.from_user
    if not check_approved(user.id):
        return await callback.answer("Сначала пройди регистрацию: /start", show_alert=True)
    if callback.message is None:
        return await callback.answer("Сообщение недоступно.", show_alert=True)
    parts = callback.data.split(":")
    action = parts[1] if len(parts) > 1 else ""
    private = callback.message.chat.type == "private"
    if action == "l":
        try:
            filter_key = parts[2] if parts[2] in ("o", "r") else "o"
            page = int(parts[3])
        except (IndexError, ValueError):
            filter_key, page = "o", 0
        text, kb = _render_board_list(filter_key, page)
        await _board_edit(callback.message, text, kb)
        return await callback.answer()
    if action == "new":
        if not private:
            return await callback.answer("Создавать записи можно в личных сообщениях с ботом.", show_alert=True)
        kind = board.KIND_REMOVAL if (len(parts) > 2 and parts[2] == "r") else board.KIND_DISCUSS
        problem = board.check_can_create(user.id)
        if problem:
            return await callback.answer(problem, show_alert=True)
        await state.clear()
        await state.update_data(board_kind=kind)
        await state.set_state(BoardForm.waiting_title)
        if kind == board.KIND_REMOVAL:
            prompt = ("🗑 <b>Предложение об удалении</b>\n\nЧто именно ты предлагаешь удалить? "
                      f"(до {board.MAX_TITLE} символов)\n/cancel — отмена.")
        else:
            prompt = ("💬 <b>Новое обсуждение</b>\n\nНапиши короткий заголовок темы "
                      f"(до {board.MAX_TITLE} символов).\n/cancel — отмена.")
        await callback.message.answer(prompt, parse_mode="HTML")
        return await callback.answer()
    try:
        post_id = int(parts[2])
    except (IndexError, ValueError):
        return await callback.answer("Некорректная запись.", show_alert=True)
    post = board.get_post(post_id)
    if post is None:
        return await callback.answer("Запись не найдена (возможно, её удалили).", show_alert=True)
    if action == "v":
        text, kb = _render_board_post(post, user.id)
        await _board_edit(callback.message, text, kb)
        return await callback.answer()
    if action in ("up", "dn"):
        ok, info = board.vote(post_id, user.id, 1 if action == "up" else -1)
        if not ok:
            return await callback.answer(info, show_alert=True)
        text, kb = _render_board_post(board.get_post(post_id), user.id)
        await _board_edit(callback.message, text, kb)
        return await callback.answer(info)
    if action == "cm":
        if not private:
            return await callback.answer("Комментировать можно в личных сообщениях с ботом.", show_alert=True)
        if post.get("status") != board.STATUS_OPEN:
            return await callback.answer("Запись закрыта — комментарии недоступны.", show_alert=True)
        await state.clear()
        await state.update_data(board_post_id=post_id)
        await state.set_state(BoardForm.waiting_comment)
        await callback.message.answer(
            f"💬 Напиши комментарий к записи #{post_id} (до {board.MAX_COMMENT} символов). /cancel — отмена.")
        return await callback.answer()
    if action in ("ok", "no", "cl", "del"):
        is_author = str(post.get("author_id")) == str(user.id)
        if action == "cl":
            if not (is_admin(user.id) or is_author):
                return await callback.answer("Закрыть запись может автор или администратор.", show_alert=True)
        elif not is_admin(user.id):
            return await callback.answer("❌ Только для администрации.", show_alert=True)
        if action == "del":
            if not board.delete_post(post_id):
                return await callback.answer("Запись уже удалена.", show_alert=True)
            log_action(user.id, user.full_name, f"Удалил запись доски #{post_id}: {post.get('title')}", "admin")
            text, kb = _render_board_list("o", 0)
            await _board_edit(callback.message, text, kb)
            return await callback.answer("Запись удалена.")
        new_status = {"ok": board.STATUS_ACCEPTED, "no": board.STATUS_REJECTED, "cl": board.STATUS_CLOSED}[action]
        updated = board.set_status(post_id, new_status, user.id)
        if updated is None:
            return await callback.answer("Запись уже закрыта.", show_alert=True)
        log_action(user.id, user.full_name,
                   f"Запись доски #{post_id} ({post.get('title')}): {board.STATUSES[new_status]}", "admin")
        text, kb = _render_board_post(updated, user.id)
        await _board_edit(callback.message, text, kb)
        if not is_author:
            try:
                await callback.bot.send_message(
                    int(post["author_id"]),
                    f"📋 По твоей записи #{post_id} «{html.escape(str(post.get('title', '')))}» принято решение: "
                    f"{board.STATUSES[new_status]}",
                    parse_mode="HTML")
            except Exception:
                logging.info("Не удалось уведомить автора записи доски #%s", post_id)
        return await callback.answer(board.STATUSES[new_status])
    await callback.answer("Неизвестное действие.", show_alert=True)


@router.message(BoardForm.waiting_title, F.text, ~F.text.startswith("/"))
async def board_title(message: Message, state: FSMContext):
    title = " ".join((message.text or "").split())
    if not title:
        return await message.answer("Заголовок не может быть пустым.")
    if len(title) > board.MAX_TITLE:
        return await message.answer(f"Слишком длинно ({len(title)}). Максимум {board.MAX_TITLE} символов.")
    data = await state.get_data()
    await state.update_data(board_title=title)
    await state.set_state(BoardForm.waiting_text)
    if data.get("board_kind") == board.KIND_REMOVAL:
        await message.answer(f"Теперь объясни, почему это стоит удалить (до {board.MAX_TEXT} символов). /cancel — отмена.")
    else:
        await message.answer(f"Теперь опиши тему подробнее (до {board.MAX_TEXT} символов). /cancel — отмена.")


@router.message(BoardForm.waiting_text, F.text, ~F.text.startswith("/"))
async def board_text(message: Message, state: FSMContext):
    body = (message.text or "").strip()
    if not body:
        return await message.answer("Описание не может быть пустым.")
    if len(body) > board.MAX_TEXT:
        return await message.answer(f"Слишком длинно ({len(body)}). Максимум {board.MAX_TEXT} символов.")
    data = await state.get_data()
    user = message.from_user
    author_name = f"@{user.username}" if user.username else user.full_name
    post_id, error = board.create_post(data.get("board_kind"), user.id, author_name, data.get("board_title"), body)
    if error:
        await state.clear()
        return await message.answer(f"❌ {error}")
    await state.clear()
    log_player_action(user.id, user.full_name, f"Создал запись доски #{post_id}: {data.get('board_title')}",
                      category="board")
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="📄 Открыть запись", callback_data=f"bd:v:{post_id}"),
        InlineKeyboardButton(text="📋 К доске", callback_data="bd:l:o:0"),
    ]])
    await message.answer(f"✅ Запись #{post_id} опубликована на доске. Игроки смогут голосовать и комментировать.",
                         reply_markup=kb)
    post = board.get_post(post_id)
    if post:
        await _board_announce(post_id, post)


@router.message(BoardForm.waiting_comment, F.text, ~F.text.startswith("/"))
async def board_comment(message: Message, state: FSMContext):
    data = await state.get_data()
    post_id = data.get("board_post_id")
    text_value = (message.text or "").strip()
    if len(text_value) > board.MAX_COMMENT:
        return await message.answer(f"Слишком длинно ({len(text_value)}). Максимум {board.MAX_COMMENT} символов.")
    user = message.from_user
    name = f"@{user.username}" if user.username else user.full_name
    ok, info = board.add_comment(post_id, user.id, name, text_value)
    await state.clear()
    if not ok:
        return await message.answer(f"❌ {info}")
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="📄 Открыть запись", callback_data=f"bd:v:{post_id}")
    ]])
    await message.answer("✅ Комментарий добавлен.", reply_markup=kb)
    post = board.get_post(post_id)
    if post and str(post.get("author_id")) != str(user.id):
        try:
            await message.bot.send_message(
                int(post["author_id"]),
                f"💬 Новый комментарий к твоей записи #{post_id} «{html.escape(str(post.get('title', '')))}» "
                f"от {html.escape(name)}.",
                parse_mode="HTML")
        except Exception:
            logging.info("Не удалось уведомить автора записи доски #%s", post_id)


# ==================== ГЛОБАЛЬНЫЙ ОБРАБОТЧИК ОШИБОК ====================
@router.errors()
async def global_error_handler(event):
    logging.error("Необработанная ошибка при обработке обновления", exc_info=event.exception)
    update = event.update
    try:
        if update.callback_query:
            await update.callback_query.answer("⚠️ Что-то пошло не так. Попробуй ещё раз позже.", show_alert=True)
        elif update.message:
            await update.message.answer("⚠️ Что-то пошло не так. Попробуй ещё раз позже.")
    except Exception:
        pass
    return True


@router.message(StateFilter(None), F.text)
async def capture_event_discussion(message: Message):
    if not message.from_user or not message.text or message.text.startswith("/"):
        return
    try:
        if events.is_participant(message.chat.id, message.from_user.id):
            events.check_answer(message.chat.id, message.from_user.id, message.text)
    except Exception:
        logging.exception("Не удалось сохранить сообщение обсуждения события")