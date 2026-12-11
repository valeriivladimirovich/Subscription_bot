import os
import re
import json
import time
import hmac
import hashlib
import asyncio
import logging
import calendar
import urllib.parse
from datetime import date, datetime

from aiohttp import web
from telegram import (
    Update, InlineKeyboardButton, InlineKeyboardMarkup,
    WebAppInfo, MenuButtonWebApp,
)
from telegram.ext import (
    Application, CommandHandler, MessageHandler,
    CallbackQueryHandler, filters, ContextTypes,
)

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("bot")

TOKEN = re.sub(r"\s+", "", os.environ.get("BOT_TOKEN", ""))
BASE_URL = os.environ.get("RENDER_EXTERNAL_URL", "").strip().rstrip("/")
PORT = int(os.environ.get("PORT", 8080))
APP_VERSION = "4"

if not re.fullmatch(r"\d{8,12}:[A-Za-z0-9_-]{30,45}", TOKEN):
    log.error("BOT_TOKEN битый: длина=%s", len(TOKEN))
    raise SystemExit(1)
if not BASE_URL.startswith("https://"):
    log.error("RENDER_EXTERNAL_URL пустой: %r", BASE_URL)
    raise SystemExit(1)

log.info("TOKEN OK, length=%s", len(TOKEN))

STORE_PATH = "reminders.json"
store = {"users": {}}
store_lock = asyncio.Lock()

SERVICES = {
    # ---------- видео ----------
    "yandex": {"name": "Яндекс Плюс", "emoji": "🟡", "where": "сайт или приложение",
        "steps": ["Открой plus.yandex.ru и войди в аккаунт", "Раздел «Подписка» → «Отменить подписку»", "Подтверди отмену"],
        "note": "Доступ сохранится до конца оплаченного периода."},
    "kinopoisk": {"name": "Кинопоиск", "emoji": "🎬", "where": "сайт или приложение",
        "steps": ["Открой kinopoisk.ru → профиль", "Раздел «Подписки»", "Выбери подписку → «Отменить»"],
        "note": "Если подписка идёт через Яндекс Плюс — отменяется там же."},
    "ivi": {"name": "Иви", "emoji": "🎥", "where": "сайт или приложение",
        "steps": ["Открой ivi.ru → войди в аккаунт", "Профиль → «Мои подписки»", "«Отменить подписку» → подтверди"],
        "note": "Отмена действует до конца оплаченного периода."},
    "wink": {"name": "Wink", "emoji": "📺", "where": "сайт или приложение",
        "steps": ["Открой wink.ru → профиль", "Раздел «Подписка»", "«Отменить» → подтверди"],
        "note": "Если подписка через Ростелеком — отменяется в кабинете провайдера."},
    "okko": {"name": "Okko", "emoji": "🍿", "where": "сайт или приложение",
        "steps": ["Открой okko.tv → профиль", "Раздел «Подписки»", "«Отменить подписку» → подтверди"],
        "note": "Если подписка через СберПрайм — отменяй в СберБанк Онлайн."},
    "moretv": {"name": "More.tv", "emoji": "🎞️", "where": "сайт или приложение",
        "steps": ["Открой more.tv → профиль", "Раздел «Подписка»", "«Отменить подписку» → подтверди"],
        "note": "Проверь, не идёт ли оплата через сторонний сервис."},
    "start": {"name": "START", "emoji": "🎭", "where": "сайт или приложение",
        "steps": ["Открой start.ru → профиль", "«Моя подписка»", "«Отменить» → подтверди"],
        "note": "Отмена действует до конца оплаченного периода."},
    "premier": {"name": "PREMIER", "emoji": "🌟", "where": "сайт или приложение",
        "steps": ["Открой premier.one → профиль", "Раздел «Подписка»", "«Отменить» → подтверди"],
        "note": "Если оплата через Apple — отменяй в подписках Apple ID."},
    "kion": {"name": "Kion", "emoji": "🔵", "where": "сайт или приложение",
        "steps": ["Открой kion.ru → профиль", "Раздел «Подписка»", "«Отменить» → подтверди"],
        "note": "Если подписка через МТС — отменяется в приложении МТС."},
    "amediateka": {"name": "Амедиатека", "emoji": "🎪", "where": "сайт или приложение",
        "steps": ["Открой amediateka.ru → профиль", "Раздел «Подписка»", "«Отменить» → подтверди"],
        "note": "Может идти через Амедиа или партнёра — тогда отменяй там."},
    "viju": {"name": "Viju", "emoji": "👁️", "where": "сайт или приложение",
        "steps": ["Открой viju.ru → профиль", "Раздел «Подписка»", "«Отменить» → подтверди"],
        "note": "Отмена действует до конца оплаченного периода."},
    "megogo": {"name": "Megogo", "emoji": "🟣", "where": "сайт или приложение",
        "steps": ["Открой megogo.net → профиль", "Раздел «Подписка»", "«Отменить» → подтверди"],
        "note": "Проверь, что отключил именно подписку, а не пробный период."},
    "smotrim": {"name": "Смотрим", "emoji": "📡", "where": "сайт или приложение",
        "steps": ["Открой smotrim.ru → профиль", "Раздел «Подписка»", "«Отменить» → подтверди"],
        "note": "Доступ сохранится до конца оплаченного периода."},
    "tricolor": {"name": "Триколор Кино и ТВ", "emoji": "🛰️", "where": "сайт или приложение",
        "steps": ["Открой id.tricolor.tv → войди", "Раздел «Мои подписки»", "«Отключить» → подтверди"],
        "note": "Оборудование при этом остаётся у тебя, отключается только пакет."},
    "netflix": {"name": "Netflix", "emoji": "🍎", "where": "только сайт",
        "steps": ["Открой netflix.com/account", "Раздел «Membership»", "«Cancel Membership» → подтверди"],
        "note": "В РФ работает только с зарубежной картой или через посредника."},

    # ---------- музыка ----------
    "spotify": {"name": "Spotify", "emoji": "🎧", "where": "только сайт",
        "steps": ["Открой account.spotify.com в браузере", "Раздел «План» → «Изменить план»", "Прокрути вниз → «Отменить Premium»"],
        "note": "В приложении отменить нельзя, только через сайт."},
    "vk": {"name": "VK Музыка", "emoji": "🎵", "where": "сайт или приложение",
        "steps": ["Открой vk.com → «Сервисы» → VK Музыка", "Раздел «Подписка»", "«Отменить подписку» → подтверди"],
        "note": "Если оплата через VK Pay — отменяй в разделе платежей."},
    "zvuk": {"name": "Звук", "emoji": "🔊", "where": "сайт или приложение",
        "steps": ["Открой zvuk.com → профиль", "Раздел «Подписка»", "«Отменить» → подтверди"],
        "note": "Может идти через СберПрайм — тогда отменяй в СберБанк Онлайн."},
    "mtsmusic": {"name": "МТС Музыка", "emoji": "🎶", "where": "сайт или приложение",
        "steps": ["Открой music.mts.ru → профиль", "Раздел «Подписка»", "«Отключить» → подтверди"],
        "note": "Часто входит в тариф МТС — проверь, не отключится ли вместе с ним."},
    "ytpremium": {"name": "YouTube Premium", "emoji": "▶️", "where": "только сайт",
        "steps": ["Открой youtube.com/paid_memberships", "Найди свою подписку", "«Отменить» → подтверди"],
        "note": "Если оформлено через Apple — отменяй в подписках Apple ID."},

    # ---------- облака и диски ----------
    "yandex360": {"name": "Яндекс 360", "emoji": "☁️", "where": "сайт или приложение",
        "steps": ["Открой 360.yandex.ru → войди", "Раздел «Подписка»", "«Отменить» → подтверди"],
        "note": "После отмены лишние файлы станут доступны только для чтения."},
    "cloudmail": {"name": "Облако Mail.ru", "emoji": "📦", "where": "сайт или приложение",
        "steps": ["Открой cloud.mail.ru → профиль", "Раздел «Подписка»", "«Отключить» → подтверди"],
        "note": "Проверь, что тариф не входит в подписку Mail.ru Combo."},
    "icloud": {"name": "iCloud+", "emoji": "🍏", "where": "iPhone / iPad",
        "steps": ["Настройки → твоё имя (Apple ID)", "«Подписки» → iCloud+", "«Отменить подписку»"],
        "note": "При отмене место уменьшится до 5 ГБ, лишние фото перестанут синхронизироваться."},
    "googleone": {"name": "Google One", "emoji": "🔷", "where": "сайт или приложение",
        "steps": ["Открой one.google.com", "Раздел «Настройки»", "«Отменить подписку» → подтверди"],
        "note": "После отмены место уменьшится до 15 ГБ."},
    "dropbox": {"name": "Dropbox", "emoji": "🗂️", "where": "только сайт",
        "steps": ["Открой dropbox.com/account/plan", "Нажми «Cancel plan»", "Подтверди отмену"],
        "note": "Файлы сверх лимита останутся, но новые не загрузятся."},
    "onedrive": {"name": "OneDrive", "emoji": "🌐", "where": "только сайт",
        "steps": ["Открой account.microsoft.com/services", "Найди OneDrive", "«Отменить» → подтверди"],
        "note": "Может быть частью Microsoft 365 — проверь, что отменяешь именно нужное."},

    # ---------- ИИ и программы ----------
    "chatgpt": {"name": "ChatGPT Plus", "emoji": "🤖", "where": "только сайт",
        "steps": ["Открой chatgpt.com → Settings", "Раздел «Subscription»", "«Cancel plan» → подтверди"],
        "note": "Если оплата через Apple — отменяй в подписках Apple ID."},
    "midjourney": {"name": "Midjourney", "emoji": "🎨", "where": "только сайт",
        "steps": ["Открой midjourney.com/account", "Раздел «Manage Sub»", "«Cancel Plan» → подтверди"],
        "note": "Отмена действует до конца оплаченного месяца."},
    "notion": {"name": "Notion", "emoji": "📝", "where": "сайт или приложение",
        "steps": ["Открой notion.so → Settings", "Раздел «Plans»", "«Downgrade» → подтверди"],
        "note": "Данные останутся, часть блоков станет недоступна."},
    "canva": {"name": "Canva Pro", "emoji": "🖌️", "where": "сайт или приложение",
        "steps": ["Открой canva.com → профиль", "«Платежи и планы»", "«Отменить подписку» → подтверди"],
        "note": "Скачанные работы остаются у тебя."},
    "figma": {"name": "Figma", "emoji": "🧩", "where": "только сайт",
        "steps": ["Открой figma.com → Settings", "Раздел «Plans»", "«Downgrade» → подтверди"],
        "note": "Проекты останутся, но часть функций станет платной по лимитам."},
    "ms365": {"name": "Microsoft 365", "emoji": "🪟", "where": "только сайт",
        "steps": ["Открой account.microsoft.com/services", "Найди Microsoft 365", "«Отменить» → подтверди"],
        "note": "После отмены Word и Excel перейдут в режим чтения."},
    "adobe": {"name": "Adobe Creative Cloud", "emoji": "🅰️", "where": "только сайт",
        "steps": ["Открой account.adobe.com/plans", "Найди свой план", "«Cancel plan» → подтверди"],
        "note": "При отмене годового плана может быть штраф за досрочное расторжение."},
    "kaspersky": {"name": "Kaspersky", "emoji": "🛡️", "where": "сайт или приложение",
        "steps": ["Открой my.kaspersky.com", "Раздел «Подписки»", "«Отключить автопродление»"],
        "note": "Отключай именно автопродление, лицензия продолжит работать до конца срока."},
    "perplexity": {"name": "Perplexity Pro", "emoji": "🔎", "where": "только сайт",
        "steps": ["Открой perplexity.ai → Settings", "Раздел «Subscription»", "«Cancel» → подтверди"],
        "note": "Если оплата через Apple — отменяй в подписках Apple ID."},
    "zoom": {"name": "Zoom", "emoji": "📹", "where": "только сайт",
        "steps": ["Открой zoom.us → Profile", "Раздел «Billing»", "«Cancel Subscription» → подтверди"],
        "note": "Бесплатный тариф останется, но встречи ограничатся 40 минутами."},

    # ---------- маркетплейсы и доставка ----------
    "ozon": {"name": "Ozon Premium", "emoji": "🔵", "where": "сайт или приложение",
        "steps": ["Открой ozon.ru → профиль", "Раздел «Ozon Premium»", "«Отключить» → подтверди"],
        "note": "Проверь, не оплачен ли год вперёд — тогда деньги не вернут."},
    "wb": {"name": "WB Клуб", "emoji": "🟣", "where": "сайт или приложение",
        "steps": ["Открой wildberries.ru → профиль", "Раздел «WB Клуб»", "«Отменить подписку» → подтверди"],
        "note": "Скидки по клубу перестанут действовать сразу."},
    "yammarket": {"name": "Яндекс Маркет Плюс", "emoji": "🛒", "where": "сайт или приложение",
        "steps": ["Открой market.yandex.ru → профиль", "Раздел «Плюс»", "«Отменить» → подтверди"],
        "note": "Может быть частью общего Яндекс Плюса — тогда отменяется там."},
    "samokat": {"name": "Самокат Прайм", "emoji": "🛴", "where": "приложение",
        "steps": ["Открой приложение Самокат", "Профиль → «Прайм»", "«Отключить» → подтверди"],
        "note": "Бесплатная доставка перестанет действовать сразу."},
    "kuper": {"name": "Купер", "emoji": "🥕", "where": "приложение",
        "steps": ["Открой приложение Купер", "Профиль → «Подписка»", "«Отключить» → подтверди"],
        "note": "Проверь, что отключил подписку, а не только уведомления."},

    # ---------- банки и бонусы ----------
    "sber": {"name": "СберПрайм", "emoji": "🟢", "where": "СберБанк Онлайн",
        "steps": ["СберБанк Онлайн → «СберПрайм»", "Раздел «Подписка»", "«Отключить» → подтверди"],
        "note": "Проверь, что отключил подписку, а не только уведомления."},
    "tbank": {"name": "Т-Банк Pro", "emoji": "🟡", "where": "приложение банка",
        "steps": ["Открой приложение Т-Банка", "Профиль → «Pro»", "«Отключить» → подтверди"],
        "note": "Кэшбэк и проценты по счёту вернутся к базовым."},
    "alfa": {"name": "Альфа-Смарт", "emoji": "🔴", "where": "приложение банка",
        "steps": ["Открой Альфа-Мобайл", "Раздел «Альфа-Смарт»", "«Отключить» → подтверди"],
        "note": "Проверь, не привязана ли подписка к пакету услуг."},
    "vtb": {"name": "ВТБ Привилегия", "emoji": "🔵", "where": "приложение банка",
        "steps": ["Открой ВТБ Онлайн", "Раздел «Привилегия»", "«Отключить» → подтверди"],
        "note": "Условия пакета могут требовать минимальный остаток на счёте."},
    "gazprom": {"name": "Газпром Бонус", "emoji": "⛽", "where": "приложение",
        "steps": ["Открой приложение «Газпром Бонус»", "Профиль → «Подписка»", "«Отключить» → подтверди"],
        "note": "Проверь, не входит ли в зарплатный пакет."},
    "mtspremium": {"name": "МТС Premium", "emoji": "📱", "where": "сайт или приложение",
        "steps": ["Открой mts.ru → личный кабинет", "Раздел «Подписки»", "«Отключить» → подтверди"],
        "note": "Часто включён в тариф — уточни, что не отключишь связь."},
    "beeline": {"name": "Билайн Premium", "emoji": "🟡", "where": "приложение",
        "steps": ["Открой «Мой Билайн»", "Раздел «Подписки»", "«Отключить» → подтверди"],
        "note": "Проверь, что подписка не входит в тарифный план."},

    # ---------- книги ----------
    "litres": {"name": "Литрес", "emoji": "📚", "where": "сайт или приложение",
        "steps": ["Открой litres.ru → профиль", "Раздел «Подписка»", "«Отменить» → подтверди"],
        "note": "Купленные книги остаются у тебя навсегда."},
    "mybook": {"name": "MyBook", "emoji": "📖", "where": "сайт или приложение",
        "steps": ["Открой mybook.ru → профиль", "Раздел «Подписка»", "«Отменить» → подтверди"],
        "note": "Доступ закроется в конце оплаченного периода."},
    "bookmate": {"name": "Bookmate", "emoji": "📕", "where": "сайт или приложение",
        "steps": ["Открой bookmate.com → профиль", "Раздел «Подписка»", "«Отменить» → подтверди"],
        "note": "Если оплата через Apple — отменяй в подписках Apple ID."},
    "storytel": {"name": "Storytel", "emoji": "🎧", "where": "сайт или приложение",
        "steps": ["Открой storytel.com → профиль", "Раздел «Подписка»", "«Отменить» → подтверди"],
        "note": "Проверь, что отменил подписку, а не только продление пробного периода."},

    # ---------- игры ----------
    "psplus": {"name": "PlayStation Plus", "emoji": "🎮", "where": "на консоли",
        "steps": ["Настройки → «Управление учётной записью»", "«Подписки»", "«Отключить автоматическое продление»"],
        "note": "Отключай автопродление — иначе спишут за следующий период."},
    "gamepass": {"name": "Xbox Game Pass", "emoji": "🟩", "where": "только сайт",
        "steps": ["Открой account.microsoft.com/services", "Найди Game Pass", "«Отключить периодическое списание»"],
        "note": "Игры перестанут запускаться после окончания срока."},
    "vkplay": {"name": "VK Play", "emoji": "🕹️", "where": "сайт или приложение",
        "steps": ["Открой vkplay.ru → профиль", "Раздел «Подписка»", "«Отменить» → подтверди"],
        "note": "Купленные игры остаются, подписка — нет."},
    "geforce": {"name": "GeForce Now", "emoji": "🖥️", "where": "только сайт",
        "steps": ["Открой geforce.com/account", "Раздел «Membership»", "«Cancel» → подтверди"],
        "note": "Доступ закроется в конце оплаченного периода."},

    # ---------- знакомства и обучение ----------
    "tinder": {"name": "Tinder", "emoji": "🔥", "where": "приложение",
        "steps": ["Открой Tinder → профиль", "«Управление подпиской»", "«Отменить подписку» → подтверди"],
        "note": "Если оплата через Apple или Google — отменяй в подписках магазина."},
    "mamba": {"name": "Мамба", "emoji": "💬", "where": "сайт или приложение",
        "steps": ["Открой mamba.ru → профиль", "Раздел «Подписка»", "«Отменить» → подтверди"],
        "note": "Проверь, что отключил именно подписку, а не отдельную услугу."},
    "skyeng": {"name": "Skyeng", "emoji": "🗣️", "where": "сайт или приложение",
        "steps": ["Открой skyeng.ru → личный кабинет", "Раздел «Оплата»", "«Отменить занятия» → подтверди"],
        "note": "Если куплен пакет уроков — уточни условия возврата."},
    "skillbox": {"name": "Skillbox", "emoji": "🎓", "where": "сайт или приложение",
        "steps": ["Открой skillbox.ru → личный кабинет", "Раздел «Мои курсы»", "«Отменить подписку» → подтверди"],
        "note": "Доступ к курсу может остаться до конца оплаченного срока."},
    "puzzle": {"name": "Puzzle English", "emoji": "🧠", "where": "сайт или приложение",
        "steps": ["Открой puzzle-english.com → профиль", "Раздел «Подписка»", "«Отменить» → подтверди"],
        "note": "Проверь, что отключил автопродление, а не только уведомления."},

    # ---------- прочее ----------
    "telegram": {"name": "Telegram Premium", "emoji": "✈️", "where": "в Telegram",
        "steps": ["Настройки → Telegram Premium", "«Отключить Premium»", "Подтверди отмену"],
        "note": "Если оплата через Apple — отменяй в подписках Apple ID."},
    "3zaem": {"name": "3zaem", "emoji": "💸", "where": "сайт",
        "steps": ["Открой 3zaem.ru → личный кабинет", "Раздел «Подписки»", "«Отменить подписку» → подтверди по SMS"],
        "note": "Проверь через месяц, что списаний больше нет."},
    "apple": {"name": "Apple (подписки)", "emoji": "🍎", "where": "iPhone / iPad",
        "steps": ["Настройки → твоё имя (Apple ID)", "«Подписки»", "Выбери подписку → «Отменить подписку»"],
        "note": "Здесь отменяются все подписки, оплаченные через Apple ID."},
    "google": {"name": "Google Play (подписки)", "emoji": "▶️", "where": "Android",
        "steps": ["Play Маркет → иконка профиля", "«Платежи и подписки» → «Подписки»", "Выбери подписку → «Отменить подписку»"],
        "note": "Здесь отменяются все подписки, оплаченные через Google Play."},
}

WELCOME = (
    "🟣 <b>SubOff</b> — подписки под контролем\n\n"
    "Сколько уходит в месяц, когда следующее списание и как отменить любую подписку за минуту.\n\n"
    "Всё внутри приложения: каталог 12 сервисов, твои подписки с суммами, календарь списаний.\n\n"
    "За 3 дня до списания напишу сюда."
)


def load_store():
    global store
    try:
        with open(STORE_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and isinstance(data.get("users"), dict):
            store = data
            log.info("Store loaded: %s users", len(store["users"]))
    except FileNotFoundError:
        pass
    except Exception as e:
        log.warning("Store load failed: %s", e)


def save_store():
    try:
        tmp = STORE_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(store, f, ensure_ascii=False)
        os.replace(tmp, STORE_PATH)
    except Exception as e:
        log.warning("Store save failed: %s", e)


def validate_init_data(init_data: str):
    if not init_data:
        return None
    try:
        pairs = urllib.parse.parse_qsl(init_data, keep_blank_values=True)
    except Exception:
        return None
    data = dict(pairs)
    received = data.pop("hash", "")
    if not received:
        return None

    check_string = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
    secret = hmac.new(b"WebAppData", TOKEN.encode(), hashlib.sha256).digest()
    calc = hmac.new(secret, check_string.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(calc, received):
        return None

    try:
        auth_date = int(data.get("auth_date", "0"))
    except ValueError:
        return None
    if auth_date and time.time() - auth_date > 86400:
        return None

    try:
        user = json.loads(data.get("user", "{}"))
    except Exception:
        return None
    if not user.get("id"):
        return None

    return {
        "ok": True,
        "id": user["id"],
        "username": user.get("username", ""),
        "first_name": user.get("first_name", ""),
    }


def parse_d(s):
    try:
        return date.fromisoformat(str(s)[:10])
    except Exception:
        return None


def advance(d, period):
    if period == "year":
        y = d.year + 1
        day = min(d.day, calendar.monthrange(y, d.month)[1])
        return date(y, d.month, day)
    m, y = d.month + 1, d.year
    if m > 12:
        m, y = 1, y + 1
    day = min(d.day, calendar.monthrange(y, m)[1])
    return date(y, m, day)


def clean_items(raw):
    out = []
    if not isinstance(raw, list):
        return out
    for it in raw[:100]:
        if not isinstance(it, dict):
            continue
        d = parse_d(it.get("next"))
        if not d:
            continue
        try:
            price = int(it.get("price") or 0)
        except Exception:
            price = 0
        out.append({
            "id": str(it.get("id") or "")[:40],
            "key": str(it.get("key") or "")[:40],
            "name": str(it.get("name") or "")[:60],
            "emoji": str(it.get("emoji") or "")[:8],
            "price": price,
            "period": "year" if it.get("period") == "year" else "month",
            "next": d.isoformat(),
            "status": "cancelled" if it.get("status") == "cancelled" else "active",
            "notified": str(it.get("notified") or "")[:10],
        })
    return out


HTML = '''<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no,viewport-fit=cover">
<title>Подписки</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<style>
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
:root{--bg:#0f1115;--card:#181c23;--card2:#20252e;--text:#e9ecf1;--hint:#8b93a1;--accent:#4c8dff;--line:#252b35}
body.tg{--bg:var(--tg-theme-bg-color,#0f1115);--card:var(--tg-theme-secondary-bg-color,#181c23);--card2:var(--tg-theme-secondary-bg-color,#20252e);--text:var(--tg-theme-text-color,#e9ecf1);--hint:var(--tg-theme-hint-color,#8b93a1);--accent:var(--tg-theme-button-color,#4c8dff)}
html,body{margin:0;min-height:100%;background:var(--bg);color:var(--text);font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Inter,sans-serif}
#err{display:none;margin:10px 16px 0;padding:10px 12px;border-radius:10px;background:#3a1d22;color:#ffb3b3;font-size:12.5px;line-height:1.4}
header{padding:18px 16px 10px}
h1{margin:0 0 4px;font-size:22px;letter-spacing:-.4px}
.sub{margin:0 0 12px;font-size:13px;color:var(--hint);line-height:1.4}
h3{margin:20px 0 8px;font-size:14px;color:var(--hint);font-weight:600;text-transform:uppercase;letter-spacing:.4px}
#q{width:100%;padding:12px 14px;border-radius:12px;border:1px solid var(--line);background:var(--card);color:var(--text);font-size:15px;outline:none}
#q::placeholder{color:var(--hint)}
main{padding-bottom:86px}
.screen{display:none;padding:0 16px 16px}
.screen.active{display:block}
.list{display:flex;flex-direction:column;gap:8px}
.card{display:flex;align-items:center;gap:12px;width:100%;padding:14px;border:1px solid var(--line);border-radius:14px;background:var(--card);color:var(--text);font:inherit;text-align:left;cursor:pointer;transition:transform .08s}
.card:active{transform:scale(.985)}
.emoji{font-size:22px;line-height:1}
.emoji.big{font-size:30px}
.txt{display:flex;flex-direction:column;gap:2px;flex:1;min-width:0}
.txt b{font-size:15px;font-weight:600}
.txt small{font-size:12px;color:var(--hint);line-height:1.35}
.chev{color:var(--hint);font-size:20px}
.empty{padding:24px 8px;color:var(--hint);font-size:14px;text-align:center;line-height:1.5}
.totals{display:flex;gap:10px;margin-bottom:14px}
.totals>div{flex:1;background:var(--card);border:1px solid var(--line);border-radius:14px;padding:14px}
.totals small{display:block;font-size:12px;color:var(--hint);margin-bottom:4px}
.totals b{font-size:20px;letter-spacing:-.5px}
.row{display:flex;align-items:center;gap:12px;padding:12px 14px;border:1px solid var(--line);border-radius:14px;background:var(--card);margin-bottom:8px}
.mini{padding:8px 12px;border-radius:10px;border:1px solid var(--line);background:transparent;color:var(--hint);font-size:12px;font-weight:600;cursor:pointer}
.calrow{display:flex;gap:12px;align-items:center;padding:12px 14px;border:1px solid var(--line);border-radius:14px;background:var(--card);margin-bottom:8px}
.calrow.soon{border-color:var(--accent)}
.calrow .date{display:flex;flex-direction:column;min-width:92px}
.calrow .date b{font-size:13px}
.calrow .date small{font-size:11px;color:var(--hint)}
.card2{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:16px}
.card2 b{font-size:15px}
.muted{font-size:13px;color:var(--hint);line-height:1.45;margin:6px 0 0}
.badge{display:inline-block;margin-left:6px;padding:2px 8px;border-radius:8px;background:rgba(76,141,255,.15);color:var(--accent);font-size:11px;font-weight:700;vertical-align:middle}
.tabs{position:fixed;left:0;right:0;bottom:0;display:flex;background:var(--card);border-top:1px solid var(--line);padding:6px 4px calc(6px + env(safe-area-inset-bottom));z-index:7}
.tab{flex:1;display:flex;flex-direction:column;align-items:center;gap:2px;padding:6px 0;background:none;border:0;color:var(--hint);font:inherit;cursor:pointer}
.tab span{font-size:19px;line-height:1}
.tab small{font-size:10px;font-weight:600}
.tab.active{color:var(--accent)}
#backdrop{position:fixed;inset:0;background:rgba(0,0,0,.55);opacity:0;pointer-events:none;transition:opacity .2s;z-index:8}
#backdrop.show{opacity:1;pointer-events:auto}
.sheet{position:fixed;left:0;right:0;bottom:0;transform:translateY(105%);transition:transform .26s cubic-bezier(.2,.8,.2,1);z-index:9;max-height:88vh;overflow:auto;background:var(--card2);border-radius:20px 20px 0 0;padding:8px 16px 24px}
.sheet.show{transform:translateY(0)}
.grab{width:36px;height:4px;border-radius:2px;background:var(--line);margin:6px auto 14px}
.sheet-head{display:flex;gap:12px;align-items:center;margin-bottom:14px}
.sheet-head b{font-size:18px;display:block}
.sheet-head small{font-size:12px;color:var(--hint)}
ol{margin:0 0 14px;padding-left:20px}
li{margin-bottom:10px;font-size:15px;line-height:1.45}
.note{font-size:12.5px;color:var(--hint);line-height:1.45;margin-bottom:16px}
.lbl{display:block;font-size:12px;color:var(--hint);margin:14px 0 6px}
.inp{width:100%;padding:12px 14px;border-radius:12px;border:1px solid var(--line);background:var(--card);color:var(--text);font-size:15px;outline:none;font-family:inherit}
.primary{width:100%;padding:14px;margin-top:16px;border:0;border-radius:12px;background:var(--accent);color:#fff;font-size:15px;font-weight:600;cursor:pointer}
</style>
</head>
<body>
<div id="err"></div>
<main>
  <section class="screen active" id="screen-catalog">
    <header>
      <h1>Каталог</h1>
      <p class="sub">Выбери сервис — покажу, как отписаться</p>
      <input id="q" placeholder="Поиск: яндекс, apple, okko…" autocomplete="off">
    </header>
    <div id="cat-list" class="list"></div>
  </section>

  <section class="screen" id="screen-mine">
    <header>
      <h1>Мои подписки</h1>
      <p class="sub">Сколько уходит и когда спишут</p>
    </header>
    <div id="mine-list"></div>
  </section>

  <section class="screen" id="screen-cal">
    <header>
      <h1>Календарь</h1>
      <p class="sub">Ближайшие списания по датам</p>
    </header>
    <div id="cal-list"></div>
  </section>

  <section class="screen" id="screen-profile">
    <header>
      <h1>Профиль</h1>
      <p class="sub">Аккаунт, экономия, история</p>
    </header>
    <div id="profile-body"></div>
  </section>
</main>

<nav class="tabs">
  <button class="tab active" data-tab="catalog"><span>📚</span><small>Каталог</small></button>
  <button class="tab" data-tab="mine"><span>💳</span><small>Мои</small></button>
  <button class="tab" data-tab="cal"><span>📅</span><small>Календарь</small></button>
  <button class="tab" data-tab="profile"><span>👤</span><small>Профиль</small></button>
</nav>

<div id="backdrop"></div>
<div class="sheet" id="sheet"><div class="grab"></div><div id="sheet-body"></div></div>

<script>
(function(){
  var BOT = "__BOT__";
  var VER = "__VER__";
  var tg = (window.Telegram && window.Telegram.WebApp) ? window.Telegram.WebApp : null;
  if (tg) { try { tg.ready(); tg.expand(); document.body.classList.add("tg"); } catch(e){} }

  var DATA = {};
  var state = { items: [] };
  var me = null;
  var cloud = false;
  var KEY = "subs_v1";

  function $(id){ return document.getElementById(id); }

  function showErr(msg){
    var el = $("err");
    if (!el) return;
    el.style.display = "block";
    el.textContent = "Ошибка: " + msg;
  }

  function pad(n){ return (n < 10 ? "0" : "") + n; }
  function iso(d){ return d.getFullYear() + "-" + pad(d.getMonth()+1) + "-" + pad(d.getDate()); }
  function addDays(n){ var d = new Date(); d.setDate(d.getDate() + n); return iso(d); }
  function parseDate(s){ var a = String(s).split("-").map(Number); return new Date(a[0], (a[1]||1)-1, a[2]||1); }
  function daysLeft(s){ var t = new Date(); t.setHours(0,0,0,0); return Math.round((parseDate(s) - t) / 86400000); }
  function fmtDate(s){ try { return parseDate(s).toLocaleDateString("ru-RU", { day:"numeric", month:"long" }); } catch(e){ return s; } }
  function fmt(n){ return (Number(n)||0).toLocaleString("ru-RU") + " ₽"; }
  function monthly(it){ return it.period === "year" ? Math.round(it.price / 12) : it.price; }

  function save(){
    var raw = JSON.stringify(state);
    try { localStorage.setItem(KEY, raw); } catch(e){}
    if (tg && tg.CloudStorage) {
      try {
        tg.CloudStorage.setItem(KEY, raw, function(err){ if (!err) { cloud = true; } });
      } catch(e){}
    }
    if (tg && tg.initData) {
      try {
        fetch("/api/sync", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ init_data: tg.initData, items: state.items })
        });
      } catch(e){}
    }
  }

  function loadLocal(){
    try {
      var raw = localStorage.getItem(KEY);
      if (raw) { var p = JSON.parse(raw); if (p && Array.isArray(p.items)) state = p; }
    } catch(e){}
  }

  function loadCloud(){
    if (!tg || !tg.CloudStorage) return;
    try {
      tg.CloudStorage.getItem(KEY, function(err, value){
        if (!err && value) {
          try {
            var p = JSON.parse(value);
            if (p && Array.isArray(p.items)) { state = p; cloud = true; renderAll(); }
          } catch(e){}
        }
      });
    } catch(e){}
  }

  function whoAmI(){
    if (!tg || !tg.initData) { renderProfile(); return; }
    try {
      fetch("/api/me", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ init_data: tg.initData })
      }).then(function(r){ return r.json(); }).then(function(d){
        if (d && d.ok) { me = d; }
        renderProfile();
      }).catch(function(){ renderProfile(); });
    } catch(e){ renderProfile(); }
  }

  function renderCatalog(){
    var s = (($("q").value) || "").trim().toLowerCase();
    var keys = Object.keys(DATA).filter(function(k){
      var d = DATA[k];
      return !s || (d.name || "").toLowerCase().indexOf(s) >= 0 || k.indexOf(s) >= 0;
    });
    var box = $("cat-list");
    if (!keys.length) {
      box.innerHTML = '<div class="empty">' +
        (Object.keys(DATA).length
          ? "Не нашлось. Напиши боту — добавим инструкцию."
          : "Сервисы не загрузились. Закрой и открой приложение заново.") +
        "</div>";
      return;
    }
    box.innerHTML = keys.map(function(k){
      var d = DATA[k];
      return '<button class="card" data-k="' + k + '"><span class="emoji">' + (d.emoji || "") + '</span>' +
        '<span class="txt"><b>' + d.name + '</b><small>' + (d.where || "") + '</small></span>' +
        '<span class="chev">›</span></button>';
    }).join("");
    var btns = box.querySelectorAll("[data-k]");
    for (var i = 0; i < btns.length; i++) {
      btns[i].addEventListener("click", function(){
        openService(this.getAttribute("data-k"));
      });
    }
  }

  function showSheet(){ $("sheet").classList.add("show"); $("backdrop").classList.add("show"); }
  function closeSheet(){ $("sheet").classList.remove("show"); $("backdrop").classList.remove("show"); }

  function openService(k){
    var d = DATA[k];
    if (!d) return;
    var steps = d.steps.map(function(s){ return "<li>" + s + "</li>"; }).join("");
    $("sheet-body").innerHTML =
      '<div class="sheet-head"><span class="emoji big">' + (d.emoji || "") + '</span>' +
      '<div><b>' + d.name + '</b><small>' + (d.where || "") + '</small></div></div>' +
      '<ol>' + steps + '</ol>' +
      (d.note ? '<div class="note">' + d.note + '</div>' : "") +
      '<button class="primary" id="usebtn">Я пользуюсь — добавить в «Мои»</button>';
    $("usebtn").addEventListener("click", function(){ openForm(k); });
    showSheet();
  }

  function openForm(k){
    var d = DATA[k];
    if (!d) return;
    $("sheet-body").innerHTML =
      '<div class="sheet-head"><span class="emoji big">' + (d.emoji || "") + '</span>' +
      '<div><b>' + d.name + '</b><small>Сумма и дата списания</small></div></div>' +
      '<label class="lbl">Сколько платишь, ₽</label>' +
      '<input class="inp" id="f-price" type="number" inputmode="numeric" placeholder="299">' +
      '<label class="lbl">Период</label>' +
      '<select class="inp" id="f-period"><option value="month">в месяц</option><option value="year">в год</option></select>' +
      '<label class="lbl">Дата следующего списания</label>' +
      '<input class="inp" id="f-date" type="date" value="' + addDays(30) + '">' +
      '<button class="primary" id="savebtn">Сохранить</button>';
    $("savebtn").addEventListener("click", function(){
      var price = parseInt($("f-price").value || "0", 10);
      if (!price || price <= 0) {
        if (tg && tg.showAlert) { tg.showAlert("Укажи сумму"); } else { alert("Укажи сумму"); }
        return;
      }
      state.items.push({
        id: String(Date.now()) + Math.floor(Math.random() * 1000),
        key: k, name: d.name, emoji: d.emoji || "",
        price: price,
        period: $("f-period").value,
        next: $("f-date").value || addDays(30),
        status: "active", notified: ""
      });
      save(); closeSheet(); renderAll(); switchTab("mine");
    });
    showSheet();
  }

  function renderMine(){
    var act = state.items.filter(function(i){ return i.status === "active"; })
      .sort(function(a,b){ return String(a.next).localeCompare(String(b.next)); });
    var m = 0, y = 0;
    act.forEach(function(i){ m += monthly(i); y += (i.period === "year" ? i.price : i.price * 12); });
    var html = '<div class="totals"><div><small>В месяц</small><b>' + fmt(m) + '</b></div>' +
               '<div><small>В год</small><b>' + fmt(y) + '</b></div></div>';
    if (!act.length) {
      html += '<div class="empty">Пока пусто. Открой каталог и добавь подписку — посчитаем, сколько уходит.</div>';
    }
    act.forEach(function(i){
      var dl = daysLeft(i.next);
      var tail = dl < 0 ? "просрочено" : (dl === 0 ? "сегодня" : "через " + dl + " дн.");
      html += '<div class="row"><span class="emoji">' + (i.emoji || "") + '</span>' +
        '<div class="txt"><b>' + i.name + '</b><small>' + fmt(i.price) +
        (i.period === "year" ? " / год" : " / мес") + ' · ' + fmtDate(i.next) + ' · ' + tail +
        '</small></div><button class="mini" data-cancel="' + i.id + '">Отменил</button></div>';
    });
    $("mine-list").innerHTML = html;
    var btns = document.querySelectorAll("[data-cancel]");
    for (var i = 0; i < btns.length; i++) {
      btns[i].addEventListener("click", function(){
        var id = this.getAttribute("data-cancel");
        state.items.forEach(function(it){
          if (it.id === id) { it.status = "cancelled"; it.cancelledAt = iso(new Date()); }
        });
        save(); renderAll();
      });
    }
  }

  function renderCal(){
    var act = state.items.filter(function(i){ return i.status === "active"; })
      .sort(function(a,b){ return String(a.next).localeCompare(String(b.next)); });
    if (!act.length) {
      $("cal-list").innerHTML = '<div class="empty">Добавь подписки — здесь появится лента списаний по датам.</div>';
      return;
    }
    $("cal-list").innerHTML = act.map(function(i){
      var dl = daysLeft(i.next);
      var soon = dl >= 0 && dl <= 7;
      var tail = dl < 0 ? "просрочено" : (dl === 0 ? "сегодня" : "через " + dl + " дн.");
      return '<div class="calrow' + (soon ? " soon" : "") + '">' +
        '<div class="date"><b>' + fmtDate(i.next) + '</b><small>' + tail + '</small></div>' +
        '<div class="txt"><b>' + (i.emoji || "") + " " + i.name + '</b><small>' + fmt(i.price) + '</small></div></div>';
    }).join("");
  }

  function renderProfile(){
    var acc;
    if (me && me.ok) {
      var name = me.username ? "@" + me.username : (me.first_name || "Ваш аккаунт");
      acc = '<div class="card2"><b>' + name + '<span class="badge">проверен</span></b>' +
            '<p class="muted">Telegram ID ' + me.id + '. Подписки привязаны к этому аккаунту: сменишь телефон — список останется.</p></div>';
    } else {
      acc = '<div class="card2"><b>Аккаунт не подтверждён</b>' +
            '<p class="muted">Открой приложение кнопкой в чате с ботом — тогда данные привяжутся к твоему Telegram ID.</p></div>';
    }

    var cancelled = state.items.filter(function(i){ return i.status === "cancelled"; });
    var saved = 0;
    cancelled.forEach(function(i){ saved += monthly(i); });

    var html = '<h3>Аккаунт</h3>' + acc;
    html += '<div class="totals"><div><small>Отменено</small><b>' + cancelled.length + '</b></div>' +
            '<div><small>Экономия в месяц</small><b>' + fmt(saved) + '</b></div></div>';

    if (cancelled.length) {
      html += '<h3>История</h3>';
      cancelled.forEach(function(i){
        html += '<div class="row"><span class="emoji">' + (i.emoji || "") + '</span>' +
          '<div class="txt"><b>' + i.name + '</b><small>' + fmt(i.price) +
          (i.cancelledAt ? " · отменено " + fmtDate(i.cancelledAt) : "") + '</small></div></div>';
      });
    }

    html += '<h3>Напоминания</h3><div class="card2"><b>За 3 дня до списания</b>' +
      '<p class="muted">Бот напишет в чат и подскажет, как отменить.</p></div>';

    html += '<h3>Хранение</h3><div class="card2"><b>' +
      (cloud ? "Облако Telegram" : "Это устройство") + '</b>' +
      '<p class="muted">' + (cloud
        ? "Список лежит в облаке Telegram и синхронизируется между устройствами. На сервере — только то, что нужно для напоминаний: Telegram ID, название сервиса, сумма и дата списания."
        : "Облако недоступно — список хранится только на этом устройстве.") + '</p></div>';

    $("profile-body").innerHTML = html;
  }

  function renderAll(){
    try { renderCatalog(); } catch(e){ showErr("каталог: " + e.message); }
    try { renderMine(); } catch(e){ showErr("мои: " + e.message); }
    try { renderCal(); } catch(e){ showErr("календарь: " + e.message); }
    try { renderProfile(); } catch(e){ showErr("профиль: " + e.message); }
  }

  function switchTab(name){
    var screens = document.querySelectorAll(".screen");
    for (var i = 0; i < screens.length; i++) { screens[i].classList.remove("active"); }
    var el = $("screen-" + name);
    if (el) el.classList.add("active");
    var tabs = document.querySelectorAll(".tab");
    for (var j = 0; j < tabs.length; j++) {
      tabs[j].classList.toggle("active", tabs[j].getAttribute("data-tab") === name);
    }
    window.scrollTo(0, 0);
  }

  function renderTabs(){
    var tabs = document.querySelectorAll(".tab");
    for (var i = 0; i < tabs.length; i++) {
      tabs[i].addEventListener("click", function(){
        switchTab(this.getAttribute("data-tab"));
      });
    }
  }

  function loadServices(){
    return fetch("/api/services?v=" + VER, { cache: "no-store" })
      .then(function(r){ return r.json(); })
      .then(function(d){ DATA = d || {}; })
      .catch(function(e){ showErr("каталог: " + e.message); });
  }

  function boot(){
    try { renderTabs(); } catch(e){ showErr("вкладки: " + e.message); }
    loadServices().then(function(){
      try { loadLocal(); } catch(e){}
      renderAll();
      try { loadCloud(); } catch(e){}
      whoAmI();
    });
  }

  $("backdrop").addEventListener("click", closeSheet);
  $("q").addEventListener("input", function(){ try { renderCatalog(); } catch(e){} });

  boot();
})();
</script>
</body>
</html>'''


def welcome_kb():
    return InlineKeyboardMarkup([[
        InlineKeyboardButton(
            "Открыть SubOff",
            web_app=WebAppInfo(url=BASE_URL + "/?v=" + APP_VERSION),
        )
    ]])


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(WELCOME, parse_mode="HTML", reply_markup=welcome_kb())


async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if q.data.startswith("s:"):
        k = q.data[2:]
        d = SERVICES.get(k)
        if not d:
            return
        body = "\n".join(f"{i}. {s}" for i, s in enumerate(d["steps"], 1))
        text = f"{d['emoji']} <b>{d['name']}</b>\n\n{body}"
        if d.get("note"):
            text += "\n\n<i>" + d["note"] + "</i>"
        await q.edit_message_text(text, parse_mode="HTML", reply_markup=welcome_kb())


async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    t = (update.message.text or "").strip().lower()
    found = None
    for k, d in SERVICES.items():
        if t == k or t in d["name"].lower():
            found = k
            break
    if found:
        d = SERVICES[found]
        body = "\n".join(f"{i}. {s}" for i, s in enumerate(d["steps"], 1))
        text = f"{d['emoji']} <b>{d['name']}</b>\n\n{body}"
        if d.get("note"):
            text += "\n\n<i>" + d["note"] + "</i>"
        await update.message.reply_text(text, parse_mode="HTML", reply_markup=welcome_kb())
    else:
        await update.message.reply_text(
            "Такого сервиса пока нет в каталоге.\n\n"
            "Открой приложение — там поиск по всем сервисам.",
            reply_markup=welcome_kb(),
        )


BOT_USERNAME = ""
application = None


async def handle_index(request):
    html = HTML.replace("__BOT__", BOT_USERNAME).replace("__VER__", APP_VERSION)
    return web.Response(
        text=html,
        content_type="text/html",
        headers={"Cache-Control": "no-store, max-age=0"},
    )


async def handle_services(request):
    return web.json_response(
        SERVICES,
        headers={"Cache-Control": "no-store, max-age=0"},
    )


async def handle_health(request):
    return web.Response(text="ok")


async def handle_me(request):
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"ok": False})
    res = validate_init_data(body.get("init_data", ""))
    if res:
        log.info("WebApp user id=%s @%s", res["id"], res["username"])
        return web.json_response(res)
    return web.json_response({"ok": False})


async def handle_sync(request):
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"ok": False})
    res = validate_init_data(body.get("init_data", ""))
    if not res:
        return web.json_response({"ok": False})
    items = clean_items(body.get("items"))
    async with store_lock:
        store["users"][str(res["id"])] = {
            "username": res["username"],
            "items": items,
            "updated": int(time.time()),
        }
        save_store()
    log.info("Sync user id=%s items=%s", res["id"], len(items))
    return web.json_response({"ok": True, "items": len(items)})


async def check_reminders():
    today = date.today()
    changed = False
    async with store_lock:
        for uid, u in list(store["users"].items()):
            for it in u.get("items", []):
                if it.get("status") != "active":
                    continue
                d = parse_d(it.get("next"))
                if not d:
                    continue
                moved = False
                while d < today:
                    d = advance(d, it.get("period", "month"))
                    moved = True
                if moved:
                    it["next"] = d.isoformat()
                    changed = True
                days = (d - today).days
                if days < 0 or days > 3:
                    continue
                if it.get("notified") == today.isoformat():
                    continue
                when = "сегодня" if days == 0 else f"через {days} дн."
                text = (
                    f"⏰ <b>{it.get('emoji','')} {it.get('name','')}</b>\n\n"
                    f"{when} спишут {it.get('price',0)} ₽.\n"
                    f"Дата: {d.strftime('%d.%m.%Y')}.\n\n"
                    "Если подписка не нужна — открой приложение и отмени по инструкции."
                )
                try:
                    await application.bot.send_message(
                        chat_id=int(uid), text=text, parse_mode="HTML",
                        reply_markup=welcome_kb(),
                    )
                    it["notified"] = today.isoformat()
                    changed = True
                    log.info("Reminder sent uid=%s item=%s days=%s", uid, it.get("name"), days)
                except Exception as e:
                    log.warning("Reminder failed uid=%s: %s", uid, e)
        if changed:
            save_store()


async def reminder_loop():
    await asyncio.sleep(20)
    log.info("Reminders loop started")
    while True:
        try:
            await check_reminders()
        except Exception as e:
            log.exception("Reminder loop error: %s", e)
        await asyncio.sleep(1800)


async def handle_webhook(request):
    try:
        data = await request.json()
    except Exception:
        return web.Response(status=400)
    update = Update.de_json(data, application.bot)
    await application.process_update(update)
    return web.Response(text="ok")


async def main():
    global application, BOT_USERNAME

    load_store()

    application = Application.builder().token(TOKEN).build()
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("help", start))
    application.add_handler(CallbackQueryHandler(on_callback))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))

    await application.initialize()
    await application.start()

    me = await application.bot.get_me()
    BOT_USERNAME = me.username or ""
    log.info("Bot @%s", BOT_USERNAME)

    await application.bot.set_webhook(BASE_URL + "/" + TOKEN, drop_pending_updates=True)
    await application.bot.set_chat_menu_button(
        menu_button=MenuButtonWebApp(
            text="SubOff",
            web_app=WebAppInfo(url=BASE_URL + "/?v=" + APP_VERSION),
        )
    )
    log.info("Menu button set, app version %s", APP_VERSION)

    app = web.Application()
    app.router.add_get("/", handle_index)
    app.router.add_get("/api/services", handle_services)
    app.router.add_get("/health", handle_health)
    app.router.add_post("/api/me", handle_me)
    app.router.add_post("/api/sync", handle_sync)
    app.router.add_post("/" + TOKEN, handle_webhook)

    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", PORT).start()

    asyncio.create_task(reminder_loop())

    log.info("Mini App: %s/?v=%s", BASE_URL, APP_VERSION)
    log.info("Application started")
    await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(main())