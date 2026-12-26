import asyncio
import json
import logging
import os
import uuid
import uvicorn
from datetime import datetime
from fastapi import FastAPI, Request, Form, HTTPException, UploadFile, File
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from jinja2 import Environment, FileSystemLoader, select_autoescape
from aiogram import Bot, Dispatcher
from config import BOT_TOKEN, API_PORT, KASPI_CARD, KASPI_NAME, CREATOR_ID
from economy import load_data, get_balance, get_role, remove_money, add_money
from logger import log_player_action
import html
logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
logger = logging.getLogger("ShutkaSMP")

import main as bot_main
from economy import load_data, get_balance, get_role
from market import get_all_items
from business import get_user_biz

app = FastAPI(title="ShutkaSMP Web & Bot")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=True,
                   allow_methods=["*"], allow_headers=["*"])

if os.path.isdir("static"):
    app.mount("/static", StaticFiles(directory="static"), name="static")

NEWS_IMAGES_DIR = "static/news_images"
os.makedirs(NEWS_IMAGES_DIR, exist_ok=True)

jinja_env = Environment(loader=FileSystemLoader("templates"),
                        autoescape=select_autoescape(["html"]))

def render_page(name: str, **context) -> HTMLResponse:
    return HTMLResponse(jinja_env.get_template(name).render(**context))

sessions = {}

# ===== АДМИНЫ =====
ADMINS_PATH = "admins.json"

def load_admin_ids():
    try:
        with open(ADMINS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
            admins = set(str(x) for x in data.get("admins", []))
    except Exception:
        admins = set()
    admins.add(str(CREATOR_ID))
    return admins

def is_admin_on_site(user_id) -> bool:
    return str(user_id) in load_admin_ids()

def get_current_user(request: Request):
    sid = request.cookies.get("session_id")
    if not sid:
        return None
    user = sessions.get(sid)
    if not user:
        return None
    user["is_admin"] = is_admin_on_site(user["id"])
    return user

# ===== КАТЕГОРИИ НОВОСТЕЙ =====
NEWS_CATEGORIES = {
    "updates": {"name": "Обновления", "color": "#c86bfa", "icon": "🔄"},
    "events": {"name": "Ивенты", "color": "#e0447c", "icon": "🎉"},
    "rules": {"name": "Правила", "color": "#5e2b9e", "icon": "📜"},
    "announcements": {"name": "Объявления", "color": "#f2a9d0", "icon": "📢"},
    "players": {"name": "От игроков", "color": "#8a3fd1", "icon": "👥"}
}

# ===== НОВОСТИ =====
NEWS_PATH = "news.json"
NEWS_SETTINGS_PATH = "news_settings.json"

def load_news_settings():
    try:
        with open(NEWS_SETTINGS_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {
            "allow_player_news": True,
            "moderate_player_news": True,
            "max_player_news_per_day": 3
        }

def save_news_settings(settings):
    temp = NEWS_SETTINGS_PATH + ".tmp"
    try:
        with open(temp, "w", encoding="utf-8") as f:
            json.dump(settings, f, ensure_ascii=False, indent=2)
        os.replace(temp, NEWS_SETTINGS_PATH)
    except Exception:
        if os.path.exists(temp):
            os.remove(temp)

def load_news():
    try:
        with open(NEWS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, list) else []
    except Exception:
        return []

def save_news(news_list):
    temp = NEWS_PATH + ".tmp"
    try:
        with open(temp, "w", encoding="utf-8") as f:
            json.dump(news_list, f, ensure_ascii=False, indent=2)
        os.replace(temp, NEWS_PATH)
    except Exception:
        if os.path.exists(temp):
            os.remove(temp)

def add_news(title, text, author, category="updates", image=None,
             tags=None, custom_css="", source="admin", approved=True, author_id=None):
    news = load_news()
    item = {
        "id": str(uuid.uuid4())[:8],
        "title": title,
        "text": text,
        "author": author,
        "author_id": author_id,
        "created_at": datetime.now().strftime("%d.%m.%Y %H:%M"),
        "pinned": False,
        "category": category,
        "image": image,
        "tags": tags or [],
        "custom_css": custom_css,
        "source": source,
        "approved": approved,
        "views": 0
    }
    news.insert(0, item)
    save_news(news)
    return item

def delete_news(news_id):
    news = load_news()
    for n in news:
        if n["id"] == news_id and n.get("image"):
            img_path = os.path.join(NEWS_IMAGES_DIR, n["image"])
            if os.path.exists(img_path):
                try:
                    os.remove(img_path)
                except Exception:
                    pass
    save_news([n for n in news if n["id"] != news_id])

def toggle_pin(news_id):
    news = load_news()
    for n in news:
        if n["id"] == news_id:
            n["pinned"] = not n.get("pinned", False)
    save_news(news)

def approve_news(news_id):
    news = load_news()
    for n in news:
        if n["id"] == news_id:
            n["approved"] = True
    save_news(news)

# ===== МАРШРУТЫ =====

@app.get("/", response_class=HTMLResponse)
async def home(request: Request):
    data = load_data()
    approved = sum(1 for p in data.values()
                   if isinstance(p, dict) and str(p.get("reg_status", "")).strip() == "approved")
    items = get_all_items()
    packs = sum(int(i.get("packs_left", 0)) for i in items.values())
    news = [n for n in load_news() if n.get("approved", True)][:6]
    return render_page("index.html", user=get_current_user(request),
                       players=approved, goal=100, lots=len(items), packs=packs,
                       latest_news=news, categories=NEWS_CATEGORIES)

@app.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    return render_page("login.html", error=None)

@app.post("/login")
async def login_process(request: Request, tg_id: str = Form(...)):
    tg_id = tg_id.strip()
    if not tg_id.isdigit():
        return render_page("login.html", error="Telegram ID — это число. Напиши /id боту @shutka_smp_robot")
    player = load_data().get(tg_id)
    if not isinstance(player, dict):
        return render_page("login.html", error="Игрок не найден. Сначала пройди регистрацию в боте @shutka_smp_robot")
    if str(player.get("reg_status", "")).strip() != "approved":
        return render_page("login.html", error="Заявка ещё не одобрена админами. Подожди.")
    sid = os.urandom(16).hex()
    sessions[sid] = {
        "id": int(tg_id),
        "username": player.get("username") or f"User_{tg_id}",
    }
    response = RedirectResponse("/dashboard", status_code=303)
    response.set_cookie("session_id", sid, httponly=True, samesite="lax")
    return response

@app.get("/dashboard", response_class=HTMLResponse)
async def dashboard(request: Request):
    user = get_current_user(request)
    if not user:
        return RedirectResponse("/login")
    user["balance"] = get_balance(user["id"])
    user["role"] = get_role(user["id"])
    items = get_all_items()
    my_count = sum(1 for i in items.values() if str(i.get("seller_id")) == str(user["id"]))
    return render_page("dashboard.html", user=user,
                       market_items=list(items.values())[:10],
                       my_items_count=my_count, business=get_user_biz(user["id"]))

@app.get("/market", response_class=HTMLResponse)
async def market_page(request: Request):
    return render_page("market.html", user=get_current_user(request), items=get_all_items())

@app.get("/rules", response_class=HTMLResponse)
async def rules_page(request: Request):
    return render_page("rules.html", user=get_current_user(request))

@app.get("/donate", response_class=HTMLResponse)
async def donate_page(request: Request):
    return render_page("donate.html", user=get_current_user(request),
                       kaspi_card=KASPI_CARD, kaspi_name=KASPI_NAME)

@app.get("/news", response_class=HTMLResponse)
async def news_page(request: Request, category: str = None):
    all_news = load_news()
    approved_news = [n for n in all_news if n.get("approved", True)]
    if category:
        approved_news = [n for n in approved_news if n.get("category") == category]
    return render_page("news.html", user=get_current_user(request),
                       news=approved_news, categories=NEWS_CATEGORIES,
                       current_category=category)

@app.get("/news/submit", response_class=HTMLResponse)
async def news_submit_page(request: Request):
    user = get_current_user(request)
    if not user:
        return RedirectResponse("/login")
    settings = load_news_settings()
    if not settings.get("allow_player_news"):
        return render_page("news_submit.html", user=user,
                           error="Публикация новостей игроками временно отключена",
                           categories=NEWS_CATEGORIES, settings=settings)
    return render_page("news_submit.html", user=user,
                       categories=NEWS_CATEGORIES, settings=settings, error=None)

@app.get("/admin", response_class=HTMLResponse)
async def admin_page(request: Request):
    user = get_current_user(request)
    if not user or not user.get("is_admin"):
        return RedirectResponse("/login")
    data = load_data()
    pending = {uid: p for uid, p in data.items()
               if isinstance(p, dict) and str(p.get("reg_status", "")).strip() == "pending"}
    approved = {uid: p for uid, p in data.items()
                if isinstance(p, dict) and str(p.get("reg_status", "")).strip() == "approved"}
    all_news = load_news()
    pending_news = [n for n in all_news if not n.get("approved", True)]
    return render_page("admin.html", user=user,
                       pending=pending, approved=approved,
                       news=all_news, pending_news=pending_news,
                       categories=NEWS_CATEGORIES, settings=load_news_settings())

# ===== ЗАГРУЗКА ФОТО =====
@app.post("/api/upload/image")
async def upload_image(request: Request, file: UploadFile = File(...)):
    user = get_current_user(request)
    if not user:
        raise HTTPException(403, "Нужно войти")
    if not file.content_type or not file.content_type.startswith("image/"):
        raise HTTPException(400, "Только изображения")
    ext = file.filename.split(".")[-1].lower() if file.filename and "." in file.filename else "jpg"
    if ext not in ("jpg", "jpeg", "png", "gif", "webp"):
        raise HTTPException(400, "Неподдерживаемый формат")
    filename = f"news_{uuid.uuid4().hex[:8]}.{ext}"
    filepath = os.path.join(NEWS_IMAGES_DIR, filename)
    content = await file.read()
    if len(content) > 5 * 1024 * 1024:
        raise HTTPException(400, "Файл больше 5 МБ")
    with open(filepath, "wb") as f:
        f.write(content)
    return JSONResponse({"ok": True, "filename": filename,
                         "url": f"/static/news_images/{filename}"})

# ===== API АДМИНКИ =====

@app.post("/api/admin/approve")
async def api_approve(request: Request, user_id: str = Form(...)):
    user = get_current_user(request)
    if not user or not user.get("is_admin"):
        raise HTTPException(403, "Нет доступа")
    if hasattr(bot_main, "set_reg_status"):
        bot_main.set_reg_status(int(user_id), "approved")
    return JSONResponse({"ok": True})

@app.post("/api/admin/reject")
async def api_reject(request: Request, user_id: str = Form(...), reason: str = Form("")):
    user = get_current_user(request)
    if not user or not user.get("is_admin"):
        raise HTTPException(403, "Нет доступа")
    if hasattr(bot_main, "set_reg_status"):
        bot_main.set_reg_status(int(user_id), "rejected")
    return JSONResponse({"ok": True})

@app.post("/api/admin/give_money")
async def api_give_money(request: Request, user_id: str = Form(...),
                         amount: str = Form(...), reason: str = Form("")):
    user = get_current_user(request)
    if not user or not user.get("is_admin"):
        raise HTTPException(403, "Нет доступа")
    try:
        amount_int = int(amount)
    except ValueError:
        return JSONResponse({"ok": False, "error": "Неверная сумма"})
    if hasattr(bot_main, "add_money"):
        new_bal = bot_main.add_money(int(user_id), amount_int, reason or "Выдача админом")
        return JSONResponse({"ok": True, "new_balance": new_bal})
    return JSONResponse({"ok": False, "error": "Функция недоступна"})

@app.post("/api/admin/news/add")
async def api_news_add(request: Request, title: str = Form(...), text: str = Form(...),
                       category: str = Form("updates"), image: str = Form(None),
                       tags: str = Form(""), custom_css: str = Form("")):
    user = get_current_user(request)
    if not user or not user.get("is_admin"):
        raise HTTPException(403, "Нет доступа")
    tags_list = [t.strip() for t in tags.split(",") if t.strip()] if tags else []
    item = add_news(title, text, user.get("username", "Админ"), category,
                    image, tags_list, custom_css, "admin", True, user["id"])
    return JSONResponse({"ok": True, "id": item["id"]})

@app.post("/api/admin/news/delete")
async def api_news_delete(request: Request, news_id: str = Form(...)):
    user = get_current_user(request)
    if not user or not user.get("is_admin"):
        raise HTTPException(403, "Нет доступа")
    delete_news(news_id)
    return JSONResponse({"ok": True})

@app.post("/api/admin/news/pin")
async def api_news_pin(request: Request, news_id: str = Form(...)):
    user = get_current_user(request)
    if not user or not user.get("is_admin"):
        raise HTTPException(403, "Нет доступа")
    toggle_pin(news_id)
    return JSONResponse({"ok": True})

@app.post("/api/admin/news/approve")
async def api_news_approve(request: Request, news_id: str = Form(...)):
    user = get_current_user(request)
    if not user or not user.get("is_admin"):
        raise HTTPException(403, "Нет доступа")
    approve_news(news_id)
    return JSONResponse({"ok": True})

@app.post("/api/admin/settings")
async def api_settings(request: Request, allow_player: str = Form("false"),
                       moderate: str = Form("true"), max_per_day: str = Form("3")):
    user = get_current_user(request)
    if not user or not user.get("is_admin"):
        raise HTTPException(403, "Нет доступа")
    settings = load_news_settings()
    settings["allow_player_news"] = allow_player == "true"
    settings["moderate_player_news"] = moderate == "true"
    try:
        settings["max_player_news_per_day"] = max(1, min(int(max_per_day), 10))
    except ValueError:
        pass
    save_news_settings(settings)
    return JSONResponse({"ok": True})

# ===== API ИГРОКОВ =====
@app.post("/api/player/news/submit")
async def api_player_news(request: Request, title: str = Form(...), text: str = Form(...),
                          category: str = Form("players"), image: str = Form(None),
                          tags: str = Form("")):
    user = get_current_user(request)
    if not user:
        raise HTTPException(403, "Нужно войти")
    settings = load_news_settings()
    if not settings.get("allow_player_news"):
        return JSONResponse({"ok": False, "error": "Публикация отключена"})
    today = datetime.now().strftime("%d.%m.%Y")
    user_news_today = sum(1 for n in load_news()
                         if n.get("author_id") == user["id"] and n.get("created_at", "").startswith(today))
    if user_news_today >= settings.get("max_player_news_per_day", 3):
        return JSONResponse({"ok": False,
                             "error": f"Лимит: {settings['max_player_news_per_day']} новостей в день"})
    tags_list = [t.strip() for t in tags.split(",") if t.strip()] if tags else []
    approved = not settings.get("moderate_player_news", True)
    item = add_news(title, text, user.get("username", "Игрок"), category,
                    image, tags_list, "", "player", approved, user["id"])
    return JSONResponse({"ok": True, "id": item["id"], "needs_moderation": not approved})
# ===== ПОКУПКА НА САЙТЕ =====

@app.get("/api/market/items")
async def api_market_items(request: Request):
    user = get_current_user(request)
    if not user:
        raise HTTPException(403, "Нужно войти")
    try:
        items = market.get_all_items()
    except Exception:
        logging.exception("Не удалось прочитать рынок")
        return JSONResponse({"ok": False, "error": "Рынок недоступен"})
    result = []
    for iid, d in items.items():
        if not isinstance(d, dict):
            continue
        if not d.get("item_name"):
            continue
        stock = int(d.get("packs_left", 0) or 0)
        if stock <= 0:
            continue
        result.append({
            "id": iid,
            "name": str(d["item_name"]),
            "price": int(d["price"]),
            "stock": stock,
            "seller_id": str(d.get("seller_id", "")),
            "is_mine": str(d.get("seller_id")) == str(user["id"])
        })
    return JSONResponse({"ok": True, "items": result})

@app.post("/api/market/buy")
async def api_market_buy(request: Request, item_id: str = Form(...), count: str = Form("1")):
    user = get_current_user(request)
    if not user:
        raise HTTPException(403, "Нужно войти")
    try:
        count_int = int(count)
    except ValueError:
        return JSONResponse({"ok": False, "error": "Неверное количество"})
    if count_int < 1 or count_int > 20:
        return JSONResponse({"ok": False, "error": "Количество от 1 до 20"})

    # Получаем товар
    try:
        items = market.get_all_items()
    except Exception:
        return JSONResponse({"ok": False, "error": "Рынок недоступен"})
    item = items.get(item_id)
    if not isinstance(item, dict):
        return JSONResponse({"ok": False, "error": "Товар не найден"})
    if str(item.get("seller_id")) == str(user["id"]):
        return JSONResponse({"ok": False, "error": "Нельзя купить свой товар"})

    stock = int(item.get("packs_left", 0) or 0)
    if count_int > stock:
        return JSONResponse({"ok": False, "error": f"В наличии только {stock} шт."})

    price = int(item["price"])
    total = price * count_int
    seller_id = int(item["seller_id"])

    # Проверяем баланс
    balance = get_balance(user["id"])
    if balance < total:
        return JSONResponse({"ok": False, "error": f"Недостаточно монет. Нужно {total}, у тебя {balance}"})

    # Списываем у покупателя
    if not remove_money(user["id"], total, f"Покупка {item['item_name']} x{count_int} на сайте"):
        return JSONResponse({"ok": False, "error": "Не удалось списать монеты"})

    # Убираем со склада
    removed = market.remove_packs(item_id, count_int)
    if not removed:
        # Возврат
        add_money(user["id"], total, "Возврат: товар недоступен")
        return JSONResponse({"ok": False, "error": "Товар уже купили. Деньги возвращены"})

    # Выплачиваем продавцу
    seller_paid = add_money(seller_id, total, f"Продажа {item['item_name']} x{count_int} на сайте")
    if seller_paid is False:
        market.restore_packs(item_id, removed, count_int)
        add_money(user["id"], total, "Возврат: ошибка выплаты продавцу")
        return JSONResponse({"ok": False, "error": "Ошибка выплаты продавцу. Покупка отменена"})

    # Логи
    try:
        market.record_sale(item_id, count_int, item.get("item_name"))
    except Exception:
        logging.exception("Не удалось записать продажу")

    try:
        log_player_action(user["id"], user.get("username", ""),
                          f"Купил {count_int} шт. {item.get('item_name')} за {total} на сайте",
                          target_id=seller_id, category="market")
    except Exception:
        pass

    # Уведомление продавца через бота
    try:
        seller_data = load_data().get(str(seller_id), {})
        seller_name = seller_data.get("username", f"ID {seller_id}")
        if hasattr(bot_main, "bot") and bot_main.bot:
            await bot_main.bot.send_message(
                seller_id,
                f"💰 <b>Твой товар купили на сайте!</b>\n\n"
                f"📦 {html.escape(str(item.get('item_name', 'Товар')))} × {count_int}\n"
                f"💵 Сумма: <b>{total:,}</b> монет\n"
                f"👤 Покупатель: {html.escape(user.get('username', ''))}",
                parse_mode="HTML"
            )
    except Exception:
        logging.info("Не удалось уведомить продавца %s", seller_id)

    new_balance = get_balance(user["id"])
    return JSONResponse({
        "ok": True,
        "message": f"Куплено {count_int} шт. за {total:,} монет",
        "new_balance": new_balance
    })
@app.get("/logout")
async def logout(request: Request):
    sid = request.cookies.get("session_id")
    if sid:
        sessions.pop(sid, None)
    response = RedirectResponse("/")
    response.delete_cookie("session_id")
    return response

def build_bot():
    if hasattr(bot_main, "bot") and hasattr(bot_main, "dp"):
        logger.info("Использую bot и dp из main.py")
        return bot_main.bot, bot_main.dp
    bot = Bot(token=BOT_TOKEN)
    dp = Dispatcher()
    router = getattr(bot_main, "router", None)
    if router is not None:
        dp.include_router(router)
        logger.info("Подключил router из main.py")
    return bot, dp

async def run():
    port = int(os.getenv("PORT", API_PORT))
    bot, dp = build_bot()
    config = uvicorn.Config(app, host="0.0.0.0", port=port, log_level="info")
    server = uvicorn.Server(config)
    logger.info(f"🚀 Сайт: http://localhost:{port}")
    await asyncio.gather(server.serve(), dp.start_polling(bot))

try:
    asyncio.run(run())
except KeyboardInterrupt:
    logger.info("Остановлено")