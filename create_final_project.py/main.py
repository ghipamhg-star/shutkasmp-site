import asyncio
import logging
import os
from fastapi import FastAPI, Request, Form, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from fastapi.middleware.cors import CORSMiddleware
import uvicorn
from aiogram import Bot, Dispatcher
from config import BOT_TOKEN, CREATOR_ID, API_PORT

# --- НАСТРОЙКА ЛОГГЕРА ---
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger("ShutkaSMP_Unified")

# --- ИМПОРТ ТВОИХ МОДУЛЕЙ ---
try:
    from economy import load_data, get_balance, get_role, get_reg_status
    from market import get_all_items
    from business import get_user_biz
    # Импорт роутера из твоего main.py
    from main import router as main_router
except ImportError as e:
    logger.error(f"Ошибка импорта: {e}. Убедись, что файлы economy.py, market.py, business.py и main.py лежат рядом!")


    # Заглушки на случай ошибки
    def load_data():
        return {}


    def get_balance(uid):
        return 0


    def get_role(uid):
        return "Игрок"


    def get_reg_status(uid):
        return "new"


    def get_all_items():
        return {}


    def get_user_biz(uid):
        return None


    main_router = None

# --- ЗАПУСК САЙТА (FASTAPI) ---
app = FastAPI(title="ShutkaSMP Web & Bot")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.mount("/static", StaticFiles(directory="static"), name="static")
templates = Jinja2Templates(directory="templates")

sessions = {}


def get_current_user(request: Request):
    session_id = request.cookies.get("session_id")
    if session_id and session_id in sessions:
        return sessions[session_id]
    return None


@app.get("/", response_class=HTMLResponse)
async def home(request: Request):
    user = get_current_user(request)
    return templates.TemplateResponse("index.html", {"request": request, "user": user})


@app.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    return templates.TemplateResponse("login.html", {"request": request})


@app.post("/login")
async def login_process(request: Request, tg_id: str = Form(...)):
    data = load_data()
    if str(tg_id) in data:
        player = data[str(tg_id)]
        status = player.get("reg_status", "new")
        if status == "approved":
            session_id = os.urandom(16).hex()
            sessions[session_id] = {
                "id": int(tg_id),
                "username": player.get("username", f"User_{tg_id}"),
                "balance": get_balance(int(tg_id)),
                "role": get_role(int(tg_id))
            }
            response = RedirectResponse(url="/dashboard", status_code=303)
            response.set_cookie(key="session_id", value=session_id, httponly=True)
            return response
        else:
            return HTMLResponse(
                content=f"<h1>Ошибка</h1><p>Заявка не одобрена (статус: {status}). Зарегистрируйся в боте!</p><a href='/'>Назад</a>")
    else:
        return HTMLResponse(
            content="<h1>Ошибка</h1><p>Игрок не найден. Сначала пройди регистрацию в боте @shutka_smp_robot</p><a href='/'>Назад</a>")


@app.get("/dashboard", response_class=HTMLResponse)
async def dashboard(request: Request):
    user = get_current_user(request)
    if not user:
        return RedirectResponse(url="/login")

    items = get_all_items()
    my_items_count = len([i for i in items.values() if str(i.get('seller_id')) == str(user['id'])])
    biz = get_user_biz(user['id'])

    return templates.TemplateResponse("dashboard.html", {
        "request": request,
        "user": user,
        "market_items": list(items.values())[:10],
        "my_items_count": my_items_count,
        "business": biz
    })


@app.get("/market", response_class=HTMLResponse)
async def market_page(request: Request):
    user = get_current_user(request)
    items = get_all_items()
    return templates.TemplateResponse("market.html", {
        "request": request,
        "user": user,
        "items": items.values()
    })


@app.get("/logout")
async def logout(request: Request):
    response = RedirectResponse(url="/")
    response.delete_cookie("session_id")
    return response


# --- ЗАПУСК БОТА (AIROGRAM) ---
async def start_bot():
    if not main_router:
        logger.warning("Роутер бота не найден. Бот не запущен.")
        return

    bot = Bot(token=BOT_TOKEN)
    dp = Dispatcher()
    dp.include_router(main_router)

    logger.info("Бот запускается...")
    await dp.start_polling(bot)


# --- ГЛАВНЫЙ ЗАПУСК (САЙТ + БОТ) ---
async def main():
    port = int(os.getenv("PORT", API_PORT if 'API_PORT' in globals() else 8000))
    config = uvicorn.Config(app, host="0.0.0.0", port=port, log_level="info")
    server = uvicorn.Server(config)

    bot_task = asyncio.create_task(start_bot())

    logger.info(f"Запуск сервера на порту {port}...")
    await server.serve()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Приложение остановлено пользователем")