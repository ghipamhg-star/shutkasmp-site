import asyncio
import logging
import os
import sys
from fastapi import FastAPI, Request, Form, Depends, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from fastapi.middleware.cors import CORSMiddleware
import uvicorn
from aiogram import Bot, Dispatcher, Router
from aiogram.filters import Command
from aiogram.types import Message
from config import BOT_TOKEN, CREATOR_ID, API_PORT
from economy import load_data, get_balance, get_role, get_reg_status, add_money, remove_money
from market import get_all_items
from business import get_user_biz

# Настройка логирования
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')
logger = logging.getLogger("ShutkaSMP_App")

# Инициализация FastAPI (Сайт)
app = FastAPI(title="ShutkaSMP Web & Bot")

# CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Подключение статики и шаблонов
app.mount("/static", StaticFiles(directory="static"), name="static")
templates = Jinja2Templates(directory="templates")

# Простая сессия (в продакшене лучше Redis)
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
    # Проверка наличия игрока в базе
    data = load_data()
    if str(tg_id) in data:
        player = data[str(tg_id)]
        if player.get("reg_status") == "approved":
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
            return templates.TemplateResponse("login.html", {"request": request, "error": "Заявка не одобрена или находится на рассмотрении."})
    else:
        return templates.TemplateResponse("login.html", {"request": request, "error": "Игрок не найден. Зарегистрируйтесь в боте @shutka_smp_robot"})

@app.get("/dashboard", response_class=HTMLResponse)
async def dashboard(request: Request):
    user = get_current_user(request)
    if not user:
        return RedirectResponse(url="/login")

    items = get_all_items()
    my_items = [i for i in items.values() if str(i.get('seller_id')) == str(user['id'])]
    biz = get_user_biz(user['id'])

    return templates.TemplateResponse("dashboard.html", {
        "request": request, 
        "user": user,
        "market_items": list(items.values())[:10],
        "my_items_count": len(my_items),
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

@app.get("/donate", response_class=HTMLResponse)
async def donate_page(request: Request):
    user = get_current_user(request)
    return templates.TemplateResponse("donate.html", {"request": request, "user": user})

@app.get("/rules", response_class=HTMLResponse)
async def rules_page(request: Request):
    user = get_current_user(request)
    return templates.TemplateResponse("rules.html", {"request": request, "user": user})

@app.get("/logout")
async def logout(request: Request):
    response = RedirectResponse(url="/")
    response.delete_cookie("session_id")
    return response

# --- ЗАПУСК БОТА ---
from main import router as main_router # Импорт роутеров из твоего main.py
# Важно: нужно импортировать все роутеры и добавить их в диспетчер

async def start_bot():
    bot = Bot(token=BOT_TOKEN)
    dp = Dispatcher()

    # Подключаем роутеры (здесь нужно подключить ВСЕ твои роутеры из main.py, events.py и т.д.)
    # Для примера подключаем только основной, тебе нужно добавить остальные
    dp.include_router(main_router) 

    logger.info("Бот запущен...")
    await dp.start_polling(bot)

async def main():
    # Запускаем сайт и бота параллельно
    config = uvicorn.Config(app, host="0.0.0.0", port=API_PORT, log_level="info")
    server = uvicorn.Server(config)

    # Создаем задачу для бота
    bot_task = asyncio.create_task(start_bot())

    # Запускаем сервер
    await server.serve()

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Приложение остановлено")
