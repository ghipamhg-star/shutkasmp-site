"""Социальные события SHUTKA SMP: 40 режимов, роли, раунды и голосования."""
import json
import os
import random
import threading
import time
import re

STATE_FILE = "events_state.json"
MIN_PLAYERS = 10
COOLDOWN_SECONDS = 7 * 24 * 60 * 60
MAX_DISCUSSION_ENTRIES = 500
_LOCK = threading.RLock()

GAMES = [
    ("Мафия", "mafia", "Найди мафию. Мирные побеждают, когда вычислят всех мафиози; мафия — когда сравняется числом с мирными."),
    ("Бункер", "bunker", "После катастрофы мест в убежище меньше, чем людей. Раскрывайте характеристики и голосуйте, кто не попадёт внутрь."),
    ("Крокодил", "charades", "Игрок получает слово в ЛС и объясняет его без однокоренных слов. Остальные угадывают; затем голосуют за лучшего объясняющего."),
    ("Шпион", "spy", "Все получают одну локацию, кроме шпиона. Задавайте вопросы и вычислите того, кто не знает место."),
    ("Among Us", "traitor", "Экипаж ищет саботажников. Обсуждайте события и исключайте подозреваемого голосованием."),
    ("Город засыпает", "mafia", "Ночью тайные роли действуют, днём город обсуждает и голосует. Мирные должны вычислить угрозу."),
    ("Убежище", "bunker", "Раскрывайте профессию, здоровье, навыки и багаж по одному. Докажите, что именно вы полезны убежищу."),
    ("Последний герой", "survival", "Каждый раунд приносит испытание и риск. Обсуждайте стратегию и голосуйте, кто покидает остров."),
    ("Судный день", "court", "Ведущий объявляет происшествие. Игроки дают алиби, задают вопросы и голосуют за виновного."),
    ("Кто убийца?", "detective", "Детектив получает дело, убийца знает свою роль. Собирайте версии и выдвигайте обвинение."),
    ("Две правды и одна ложь", "bluff", "Каждый публикует три утверждения. Остальные обсуждают и голосуют, какое утверждение — ложь."),
    ("Контакт", "word", "Ведущий загадывает слово и сообщает первую букву. Игроки дают определения, пытаясь синхронно назвать одно слово."),
    ("Алиби", "court", "Подозреваемые получают разные детали тайной истории. Сверяйте показания и ищите противоречия."),
    ("Оборотни", "mafia", "Оборотни выбирают цель ночью, жители обсуждают следы днём. Победа зависит от устранения другой стороны."),
    ("Сопротивление", "resistance", "Команда сопротивления выполняет миссии, шпионы пытаются сорвать их. Тайно выбирайте участников миссии."),
    ("Тайный Гитлер", "secret_team", "Либералы ищут фашистов и тайного лидера. Голосуйте за правительство и следите за решениями."),
    ("Диксит", "creative", "Один игрок даёт образную подсказку к своей карточке. Остальные предлагают ассоциации, затем голосуют за разгадку."),
    ("Экивоки", "charades", "Объясняйте слова разными способами: описанием, жестами текстом, рисунком-эмодзи или синонимами."),
    ("Имаджинариум", "creative", "Придумайте ассоциацию к секретной теме и выберите наиболее подходящее объяснение."),
    ("Манчкин", "survival", "Собирайте силу, заключайте союзы и выбирайте, кого ослабить. Побеждает последний герой по итогам раундов."),
    ("Саботёр", "traitor", "Золотодобытчики ищут путь к цели, саботёры мешают. Вычислите вредителя среди команды."),
    ("Цитадели", "roles", "Каждый раунд тайно выбирайте персонажа с особой способностью. Предугадывайте выборы соперников."),
    ("Заговор", "secret_team", "Две тайные фракции борются за влияние. Обсуждайте решения и голосуйте за подозреваемых."),
    ("Переворот", "roles", "У каждого есть влияние и скрытые персонажи. Блефуйте, оспаривайте заявления и выбивайте соперников."),
    ("Тайный агент", "spy", "Один агент не знает секретную тему. Задавайте аккуратные вопросы и вычислите чужака."),
    ("Детектив", "detective", "Получайте улики по раундам, сопоставляйте версии и коллективно выбирайте подозреваемого."),
    ("Убийца в темноте", "mafia", "В темноте убийца выбирает жертву. Остальные ищут мотив и голосуют после обсуждения."),
    ("Психушка", "hidden_info", "У каждого секретное правило поведения. Наблюдайте за ответами и угадайте скрытые правила игроков."),
    ("Робинзон", "survival", "Распределяйте ограниченные ресурсы, выбирайте лидера экспедиции и решайте, кого спасать."),
    ("Экспедиция", "survival", "Команда исследует опасную территорию. Выбирайте маршрут и жертвуйте ресурсами ради общей цели."),
    ("Постапокалипсис", "bunker", "После конца света решите, кто достоин места в последнем поселении. Карточки раскрываются постепенно."),
    ("Колония", "bunker", "Колония должна пережить кризис. У каждого особая профессия и секрет; распределяйте роли и ресурсы."),
    ("Выживание на острове", "survival", "После кораблекрушения распределяйте припасы и выбирайте, кто отправится на опасное задание."),
    ("Космическая станция", "traitor", "На станции скрывается саботажник. Экипаж обсуждает поломки и голосует за изгнание."),
    ("Последний бункер", "bunker", "Последние места в бункере разыгрываются через раскрытие характеристик, споры и голосование."),
    ("Кораблекрушение", "survival", "На спасательной шлюпке мало мест. Обсуждайте навыки, распределяйте припасы и выбирайте исключённых."),
    ("Испытание", "challenge", "Каждый раунд участники получают испытание на смекалку и командную работу. Команда решает, кого номинировать."),
    ("Королевская битва", "survival", "Зона сужается после каждого раунда. Выбирайте союзников и голосуйте, кто выбывает."),
    ("Поймай предателя", "traitor", "У предателя тайная цель. Остальные собирают улики, обсуждают и проводят голосование."),
    ("Социальный эксперимент", "hidden_info", "Игроки получают разные тайные условия. Принимайте коллективные решения и ищите тех, кто действует иначе."),
]

ROLES = {
    "mafia": [("Мафия", "Ты мафия. Ночью выбери цель командой /event action НОМЕР. Не раскрывай роль."), ("Комиссар", "Ты комиссар. Ночью проверь игрока командой /event action НОМЕР."), ("Доктор", "Ты доктор. Ночью защити игрока командой /event action НОМЕР."), ("Мирный", "Ты мирный житель. Днём обсуждай и голосуй командой /event vote НОМЕР.")],
    "traitor": [("Предатель", "Ты предатель. Скрывайся, сбивай экипаж с толку и участвуй в голосовании."), ("Экипаж", "Ты член экипажа. Ищи несостыковки, обсуждай и голосуй.")],
    "spy": [("Шпион", "Ты шпион. Ты НЕ знаешь секретную локацию/тему. Выясни её, не выдав себя."), ("Агент", "Ты агент. Секретная локация/тема указана ниже. Вычисли шпиона.")],
    "bunker": [("Кандидат", "Ты претендуешь на место в убежище. Твоя карточка характеристик указана ниже. Убеждай остальных оставить тебя.")],
    "court": [("Следователь", "Ты следователь. Задавай вопросы и ищи противоречия."), ("Подозреваемый", "Ты подозреваемый. Получи алиби и убедительно отвечай."), ("Свидетель", "Ты свидетель. У тебя есть часть информации о деле.")],
    "detective": [("Детектив", "Ты детектив. Собирай версии и найди убийцу."), ("Убийца", "Ты убийца. Не выдай себя и избегай обвинения."), ("Очевидец", "Ты очевидец. У тебя есть секретная улика.")],
    "resistance": [("Шпион", "Ты шпион. Срывай миссии тайно."), ("Сопротивление", "Ты участник сопротивления. Вычисляй шпионов.")],
    "secret_team": [("Тайная фракция", "Ты в тайной фракции. Координируйся с союзниками приватно."), ("Нейтрал", "Ты нейтрал. Выясни фракции и влияй на решения.")],
    "charades": [("Объясняющий", "Тебе дано секретное слово. Объясни его в чате, не называя и не используя однокоренные слова."), ("Угадывающий", "Угадай слово объясняющего. Напиши свою версию в чат.")],
    "creative": [("Автор", "Придумай необычную ассоциацию к теме и отправь её в чат."), ("Игрок", "Предложи ассоциацию и голосуй за самую точную/интересную.")],
    "bluff": [("Игрок", "Придумай три утверждения о себе/теме: два правдивых и одно ложное. Остальные будут угадывать.")],
    "word": [("Игрок", "Участвуй в словесной цепочке. Дай подсказку, не называя загаданное слово.")],
    "roles": [("Персонаж", "У тебя есть тайная способность. Используй её стратегически и не раскрывай без необходимости.")],
    "survival": [("Выживший", "У тебя есть скрытый ресурс и особенность. Обсуждай план и голосуй за решения.")],
    "hidden_info": [("Участник", "Тебе выдано секретное правило поведения. Следуй ему, не раскрывая напрямую.")],
    "challenge": [("Испытуемый", "Участвуй в испытании и обсуждай командную стратегию.")],
}

LOCATIONS = ["Заброшенная станция", "Подводная лаборатория", "Горный отель", "Космопорт", "Школьная столовая", "Полярная база", "Пиратский корабль", "Секретный бункер", "Парк аттракционов", "Старый театр"]
PROFESSIONS = ["врач", "инженер", "фермер", "повар", "механик", "учёный", "строитель", "пилот", "психолог", "спасатель"]
HEALTH = ["идеальное", "астма", "сломана рука", "аллергия на пыль", "хроническая усталость", "полностью здоров"]
SKILLS = ["умеет чинить генераторы", "знает медицину", "умеет выращивать еду", "владеет оружием", "знает 4 языка", "умеет ориентироваться без карты"]
BAGGAGE = ["аптечка", "семена", "набор инструментов", "радиостанция", "фильтр для воды", "карта местности", "пустой рюкзак"]
WORDS = ["комета", "аквариум", "вертолёт", "пингвин", "микроскоп", "водопад", "черепаха", "телескоп", "карамель", "подземелье"]


def _empty_state():
    return {"used_games": [], "cooldown_until": 0, "active": None, "last_completed": None}


def _load():
    if not os.path.exists(STATE_FILE):
        return _empty_state()
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("Неверный формат состояния событий")
        base = _empty_state()
        base.update(data)
        return base
    except (json.JSONDecodeError, OSError, ValueError):
        try:
            os.replace(STATE_FILE, STATE_FILE + ".corrupt")
        except OSError:
            pass
        return _empty_state()


def _save(data):
    temp = STATE_FILE + ".tmp"
    with open(temp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(temp, STATE_FILE)


def _norm(s):
    return re.sub(r"[^\w]+", "", str(s or "").casefold().replace("ё", "е"), flags=re.UNICODE)


def _game(active):
    return GAMES[int(active["game_index"])]


def _player_list(active):
    return list(active.get("participants", {}).items())


def _finish(data, reason, winner=None):
    active = data.get("active")
    if not active:
        return None
    now = time.time()
    title = _game(active)[0]
    data["used_games"] = list(set(data.get("used_games", []) + [active["game_index"]]))
    if len(data["used_games"]) >= len(GAMES):
        data["used_games"] = []
    data["cooldown_until"] = now + COOLDOWN_SECONDS
    data["last_completed"] = {"finished_at": now, "game_index": active["game_index"], "game_title": title, "reason": reason, "winner": winner}
    data["active"] = None
    return {"status": "finished", "game": title, "reason": reason, "winner": winner}


def _assign_roles(active, kind):
    ids = list(active["participants"])
    random.shuffle(ids)
    role_defs = ROLES.get(kind, ROLES["survival"])

    if kind == "mafia":
        roles = [("Мафия", role_defs[0][1])] * 2 + [("Комиссар", role_defs[1][1]), ("Доктор", role_defs[2][1])] + [("Мирный", role_defs[3][1])] * (len(ids) - 4)
    elif kind == "traitor":
        roles = [("Предатель", role_defs[0][1])] * 2 + [("Экипаж", role_defs[1][1])] * (len(ids) - 2)
    elif kind == "spy":
        roles = [("Шпион", role_defs[0][1])] + [("Агент", role_defs[1][1])] * (len(ids) - 1)
    elif kind == "resistance":
        roles = [("Шпион", role_defs[0][1])] * 3 + [("Сопротивление", role_defs[1][1])] * (len(ids) - 3)
    elif kind == "secret_team":
        roles = [("Тайная фракция", role_defs[0][1])] * 3 + [("Нейтрал", role_defs[1][1])] * (len(ids) - 3)
    elif kind == "court":
        roles = [("Следователь", role_defs[0][1]), ("Подозреваемый", role_defs[1][1])] + [("Свидетель", role_defs[2][1])] * (len(ids) - 2)
    elif kind == "detective":
        roles = [("Детектив", role_defs[0][1]), ("Убийца", role_defs[1][1])] + [("Очевидец", role_defs[2][1])] * (len(ids) - 2)
    elif kind == "charades":
        roles = [("Объясняющий", role_defs[0][1])] + [("Угадывающий", role_defs[1][1])] * (len(ids) - 1)
    elif kind == "creative":
        roles = [("Автор", role_defs[0][1])] + [("Игрок", role_defs[1][1])] * (len(ids) - 1)
    elif kind == "bluff":
        roles = [("Игрок", role_defs[0][1])] * len(ids)
    elif kind == "word":
        roles = [("Игрок", role_defs[0][1])] * len(ids)
    elif kind == "roles":
        roles = [("Персонаж", role_defs[0][1])] * len(ids)
    elif kind == "survival":
        roles = [("Выживший", role_defs[0][1])] * len(ids)
    elif kind == "hidden_info":
        roles = [("Участник", role_defs[0][1])] * len(ids)
    elif kind == "challenge":
        roles = [("Испытуемый", role_defs[0][1])] * len(ids)
    else:
        roles = [(role_defs[0][0], role_defs[0][1])] * len(ids)

    random.shuffle(roles)
    secret = random.choice(LOCATIONS) if kind == "spy" else None
    for uid, (role, desc) in zip(ids, roles):
        card = desc
        if kind == "spy":
            card += "\nСекретная локация: " + ("ТЫ ШПИОН — локация неизвестна." if role == "Шпион" else secret)
        if kind == "bunker":
            card += f"\nПрофессия: {random.choice(PROFESSIONS)}\nЗдоровье: {random.choice(HEALTH)}\nНавык: {random.choice(SKILLS)}\nБагаж: {random.choice(BAGGAGE)}"
        if kind in ("survival", "hidden_info"):
            card += "\nТвоя особенность: " + random.choice(SKILLS + BAGGAGE)
        active.setdefault("roles", {})[uid] = role
        active.setdefault("private_cards", {})[uid] = f"🎭 Твоя роль: {role}\n\n{card}"


def _start_game(data, now):
    active = data["active"]
    used = set(data.get("used_games", []))
    available = [i for i in range(len(GAMES)) if i not in used]
    if not available:
        data["used_games"] = []
        available = list(range(len(GAMES)))
    index = random.choice(available)
    active.update({"started": True, "game_index": index, "started_at": now, "phase": ("night" if GAMES[index][1] == "mafia" else "discussion"), "round": 1,
                   "votes": {}, "actions": {}, "eliminated": [], "host_id": next(iter(active["participants"]))})
    title, kind, rules = GAMES[index]
    _assign_roles(active, kind)
    active["rules"] = rules
    return {"status": "started_now", "count": len(active["participants"]), "title": title,
            "question": rules, "instructions": rules, "game_index": index,
            "private_messages": [{"user_id": int(uid), "text": card} for uid, card in active["private_cards"].items()]}


def join_event(chat_id, user_id, full_name):
    with _LOCK:
        data = _load()
        now = time.time()
        until = float(data.get("cooldown_until", 0) or 0)
        if now < until:
            return {"status": "cooldown", "remaining": int(until - now)}
        active = data.get("active")
        if active is None:
            active = {"chat_id": int(chat_id), "participants": {}, "started": False, "created_at": now}
            data["active"] = active
        if int(active.get("chat_id", 0)) != int(chat_id):
            return {"status": "other_chat"}
        if active.get("started"):
            return {"status": "started"}
        uid = str(user_id)
        if uid in active["participants"]:
            return {"status": "already", "count": len(active["participants"])}
        active["participants"][uid] = str(full_name or user_id)[:100]
        if len(active["participants"]) < MIN_PLAYERS:
            _save(data)
            return {"status": "joined", "count": len(active["participants"])}
        result = _start_game(data, now)
        _save(data)
        return result


def _vote(active, voter, target):
    participants = active["participants"]
    if active.get("phase") != "voting":
        return {"status": "wrong_phase"}
    if voter not in participants or target not in participants or target in active.get("eliminated", []):
        return {"status": "invalid_target"}
    if voter in active.get("eliminated", []):
        return {"status": "eliminated"}
    active.setdefault("votes", {})[voter] = target
    return {"status": "voted", "count": len(active["votes"]), "needed": len(participants) - len(active.get("eliminated", []))}


def handle_command(chat_id, user_id, text):
    parts = str(text or "").strip().split()
    if len(parts) < 2:
        return None
    command = parts[1].lower()
    with _LOCK:
        data = _load()
        active = data.get("active")
        if not active or int(active.get("chat_id", 0)) != int(chat_id):
            return {"text": "Сейчас нет активной игры."}
        uid = str(user_id)
        if uid not in active.get("participants", {}):
            return {"text": "Ты не участвуешь в этой игре."}
        if command == "status":
            alive = [n for i, n in active["participants"].items() if i not in active.get("eliminated", [])]
            return {"text": f"🎮 {_game(active)[0]}\nРаунд: {active['round']}\nФаза: {active['phase']}\nВ игре: {len(alive)}\nГолосов: {len(active.get('votes', {}))}"}
        if command == "vote":
            if len(parts) < 3 or not parts[2].isdigit():
                return {"text": "Формат: /event vote НОМЕР. Номера игроков смотри через /event players."}
            players = list(active["participants"].items())
            n = int(parts[2])
            if not 1 <= n <= len(players):
                return {"text": "Нет игрока с таким номером."}
            target = players[n - 1][0]
            result = _vote(active, uid, target)
            if result["status"] == "wrong_phase":
                return {"text": "Сейчас не фаза голосования. Дождись команды ведущего /event next."}
            if result["status"] != "voted":
                return {"text": "Нельзя проголосовать за этого игрока."}
            _save(data)
            return {"text": f"🗳 Голос принят. {result['count']}/{result['needed']} голосов."}
        if command == "action":
            if len(parts) < 3 or not parts[2].isdigit():
                return {"text": "Формат: /event action НОМЕР."}
            players = list(active["participants"].items())
            n = int(parts[2])
            if not 1 <= n <= len(players):
                return {"text": "Нет игрока с таким номером."}
            role = active.get("roles", {}).get(uid, "")
            if active.get("phase") != "night":
                return {"text": "Сейчас не ночная фаза. Ночные действия недоступны."}
            if role not in ("Мафия", "Комиссар", "Доктор"):
                return {"text": "У твоей роли нет ночного действия."}
            target = players[n - 1][0]
            if target == uid or target in active.get("eliminated", []):
                return {"text": "Нельзя выбрать эту цель."}
            active.setdefault("actions", {})[uid] = target
            _save(data)
            return {"text": "🌙 Действие принято. Оно останется тайным до перехода фазы."}
        if command == "players":
            rows = [f"{i+1}. {name}" + (" ❌" if uid2 in active.get("eliminated", []) else "") for i, (uid2, name) in enumerate(active["participants"].items())]
            return {"text": "👥 Игроки:\n" + "\n".join(rows)}
        if command == "next":
            if uid != str(active.get("host_id")):
                return {"text": "Следующую фазу может начать ведущий — первый зарегистрировавшийся игрок."}
            if active["phase"] == "discussion":
                active["phase"] = "voting"
                active["votes"] = {}
                _save(data)
                return {"text": "🗳 Началось голосование! Напишите /event vote НОМЕР. Список: /event players."}
            if active["phase"] == "night":
                actions = active.get("actions", {})
                roles = active.get("roles", {})
                alive = [i for i in active["participants"] if i not in active.get("eliminated", [])]
                mafia_targets = [target for actor, target in actions.items() if roles.get(actor) == "Мафия" and actor in alive]
                protected = {target for actor, target in actions.items() if roles.get(actor) == "Доктор" and actor in alive}
                killed = None
                if mafia_targets:
                    counts = {target: mafia_targets.count(target) for target in set(mafia_targets)}
                    highest = max(counts.values())
                    choices = [target for target, count in counts.items() if count == highest]
                    chosen = choices[0] if len(choices) == 1 else None
                    if chosen and chosen not in protected:
                        killed = chosen
                        active.setdefault("eliminated", []).append(chosen)
                checks = []
                for actor, target in actions.items():
                    if roles.get(actor) == "Комиссар" and actor in alive:
                        checks.append({"user_id": int(actor), "text":
                                       f"🕵️ Проверка завершена: {active['participants'].get(target, 'игрок')} — "
                                       f"{'мафия' if roles.get(target) == 'Мафия' else 'не мафия'}."})
                active["actions"] = {}
                active["phase"] = "discussion"
                active["round"] += 1
                _save(data)
                if killed:
                    name = active["participants"].get(killed, "Игрок")
                    role = roles.get(killed, "неизвестно")
                    text_out = f"🌅 Город просыпается. Ночью выбыл {name}. Его роль: {role}."
                elif mafia_targets:
                    text_out = "🌅 Город просыпается. Ночью никто не выбыл: цель была защищена доктором или произошла ничья."
                else:
                    text_out = "🌅 Город просыпается. Ночью никто не выбыл."
                alive = [i for i in active["participants"] if i not in active["eliminated"]]
                mafia_alive = sum(roles.get(i) == "Мафия" for i in alive)
                if mafia_alive == 0 or mafia_alive >= len(alive) - mafia_alive:
                    winner = "Мафия" if mafia_alive else "Мирные жители"
                    result = _finish(data, "Условие победы фракции", winner=winner)
                    _save(data)
                    return {"text": text_out + f"\n🏆 Победили: {winner}! Событие завершено, кулдаун — 7 дней.", "private_messages": checks}
                _save(data)
                return {"text": text_out + "\n💬 Началось обсуждение. Ведущий: /event next.", "private_messages": checks}
            if active["phase"] == "voting":
                alive = [i for i in active["participants"] if i not in active.get("eliminated", [])]
                votes = active.get("votes", {})
                if len(votes) < len(alive):
                    return {"text": f"Пока не все проголосовали: {len(votes)}/{len(alive)}. Ведущий может завершить голосование повторно."}
                counts = {}
                for target in votes.values():
                    counts[target] = counts.get(target, 0) + 1
                if counts:
                    top = max(counts.values())
                    winners = [i for i, c in counts.items() if c == top]
                    if len(winners) == 1:
                        out = winners[0]
                        active.setdefault("eliminated", []).append(out)
                        name = active["participants"][out]
                        active["votes"] = {}
                        active["actions"] = {}
                        active["round"] += 1
                        active["phase"] = "discussion"
                        title, kind, _ = _game(active)
                        role = active.get("roles", {}).get(out, "неизвестно")
                        if kind in ("mafia", "traitor", "detective"):
                            text_out = f"⚖️ Большинством голосов исключён {name}. Его роль: {role}."
                        else:
                            text_out = f"⚖️ Из игры выбыл {name}."
                        alive = [i for i in active["participants"] if i not in active["eliminated"]]
                        if len(alive) <= 2:
                            result = _finish(data, "Остались последние участники", winner=active["participants"][alive[0]] if alive else None)
                            _save(data)
                            return {"text": text_out + "\n🏁 Игра завершена. " + str(result.get("winner") or "") + " победил! Кулдаун — 7 дней."}
                        if kind == "mafia":
                            mafia_alive = sum(active["roles"].get(i) == "Мафия" for i in alive)
                            non_mafia = len(alive) - mafia_alive
                            if mafia_alive == 0 or mafia_alive >= non_mafia:
                                winner = "Мафия" if mafia_alive else "Мирные жители"
                                result = _finish(data, "Условие победы фракции", winner=winner)
                                _save(data)
                                return {"text": text_out + f"\n🏆 Победили: {winner}! Кулдаун — 7 дней."}
                        _save(data)
                        return {"text": text_out + "\n💬 Начался следующий раунд обсуждения. Ведущий: /event next."}
                active["votes"] = {}
                active["phase"] = "discussion"
                _save(data)
                return {"text": "Ничья! Началось повторное обсуждение. Ведущий может начать новое голосование: /event next."}
            _save(data)
            return {"text": "Сейчас нельзя переключить фазу."}
        return {"text": "Команды: /event status, /event players, /event next, /event vote НОМЕР, /event action НОМЕР."}


def check_answer(chat_id, user_id, answer):
    with _LOCK:
        data = _load()
        active = data.get("active")
        if not active or not active.get("started") or int(active.get("chat_id", 0)) != int(chat_id):
            return None
        uid = str(user_id)
        if uid not in active.get("participants", {}):
            return None
        if uid in active.get("eliminated", []):
            return {"status": "handled", "text": "Ты уже выбыл из этой игры."}
        message = str(answer or "").strip()
        if not message:
            return {"status": "handled"}
        discussion = active.setdefault("discussion", [])
        discussion.append({"user_id": uid, "text": message[:500], "at": time.time()})
        if len(discussion) > MAX_DISCUSSION_ENTRIES:
            del discussion[:len(discussion) - MAX_DISCUSSION_ENTRIES]
        _save(data)
        return {"status": "handled", "game": _game(active)[0]}


def is_participant(chat_id, user_id):
    with _LOCK:
        active = _load().get("active")
        return bool(active and int(active.get("chat_id", 0)) == int(chat_id) and str(user_id) in active.get("participants", {}))


def get_status():
    with _LOCK:
        data = _load()
        active = data.get("active")
        if active:
            return {"active": True, "count": len(active.get("participants", {})), "started": bool(active.get("started")),
                    "cooldown_until": data.get("cooldown_until", 0), "game_title": _game(active)[0] if active.get("started") else None,
                    "phase": active.get("phase"), "round": active.get("round", 0)}
        return {"active": False, "cooldown_until": data.get("cooldown_until", 0), "used_games": len(data.get("used_games", []))}


def cancel_event(chat_id, user_id):
    """Аварийная отмена без кулдауна. До старта — любой участник, после старта — только ведущий."""
    with _LOCK:
        data = _load()
        active = data.get("active")
        if not active or int(active.get("chat_id", 0)) != int(chat_id):
            return {"status": "none"}
        uid = str(user_id)
        is_participant = uid in active.get("participants", {})
        is_host = uid == str(active.get("host_id"))
        if active.get("started"):
            if not is_host:
                return {"status": "denied"}
        else:
            if not (is_participant or is_host):
                return {"status": "denied"}
        data["active"] = None
        _save(data)
        return {"status": "cancelled"}