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

import asyncpg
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
APP_VERSION = "11"

if not re.fullmatch(r"\d{8,12}:[A-Za-z0-9_-]{30,45}", TOKEN):
    log.error("BOT_TOKEN битый: длина=%s", len(TOKEN))
    raise SystemExit(1)
if not BASE_URL.startswith("https://"):
    log.error("RENDER_EXTERNAL_URL пустой: %r", BASE_URL)
    raise SystemExit(1)

log.info("TOKEN OK, length=%s", len(TOKEN))

DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
STORE_PATH = "reminders.json"
store = {"users": {}}
store_lock = asyncio.Lock()
pool = None

SERVICES = {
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
        "note": "Может идти через партнёра — тогда отменяй там."},
    "viju": {"name": "Viju", "emoji": "👁️", "where": "сайт или приложение",
        "steps": ["Открой viju.ru → профиль", "Раздел «Подписка»", "«Отменить» → подтверди"],
        "note": "Отмена действует до конца оплаченного периода."},
    "megogo": {"name": "Megogo", "emoji": "🟣", "where": "сайт или приложение",
        "steps": ["Открой megogo.net → профиль", "Раздел «Подписка»", "«Отменить» → подтверди"],
        "note": "Проверь, что отключил подписку, а не пробный период."},
    "smotrim": {"name": "Смотрим", "emoji": "📡", "where": "сайт или приложение",
        "steps": ["Открой smotrim.ru → профиль", "Раздел «Подписка»", "«Отменить» → подтверди"],
        "note": "Доступ сохранится до конца оплаченного периода."},
    "tricolor": {"name": "Триколор Кино и ТВ", "emoji": "🛰️", "where": "сайт или приложение",
        "steps": ["Открой id.tricolor.tv → войди", "Раздел «Мои подписки»", "«Отключить» → подтверди"],
        "note": "Оборудование остаётся у тебя, отключается только пакет."},
    "netflix": {"name": "Netflix", "emoji": "🍎", "where": "только сайт",
        "steps": ["Открой netflix.com/account", "Раздел «Membership»", "«Cancel Membership» → подтверди"],
        "note": "В РФ работает только с зарубежной картой или через посредника."},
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
    "yandex360": {"name": "Яндекс 360", "emoji": "☁️", "where": "сайт или приложение",
        "steps": ["Открой 360.yandex.ru → войди", "Раздел «Подписка»", "«Отменить» → подтверди"],
        "note": "После отмены лишние файлы станут доступны только для чтения."},
    "cloudmail": {"name": "Облако Mail.ru", "emoji": "📦", "where": "сайт или приложение",
        "steps": ["Открой cloud.mail.ru → профиль", "Раздел «Подписка»", "«Отключить» → подтверди"],
        "note": "Проверь, что тариф не входит в подписку Mail.ru Combo."},
    "icloud": {"name": "iCloud+", "emoji": "🍏", "where": "iPhone / iPad",
        "steps": ["Настройки → твоё имя (Apple ID)", "«Подписки» → iCloud+", "«Отменить подписку»"],
        "note": "При отмене место уменьшится до 5 ГБ."},
    "googleone": {"name": "Google One", "emoji": "🔷", "where": "сайт или приложение",
        "steps": ["Открой one.google.com", "Раздел «Настройки»", "«Отменить подписку» → подтверди"],
        "note": "После отмены место уменьшится до 15 ГБ."},
    "dropbox": {"name": "Dropbox", "emoji": "🗂️", "where": "только сайт",
        "steps": ["Открой dropbox.com/account/plan", "Нажми «Cancel plan»", "Подтверди отмену"],
        "note": "Файлы сверх лимита останутся, но новые не загрузятся."},
    "onedrive": {"name": "OneDrive", "emoji": "🌐", "where": "только сайт",
        "steps": ["Открой account.microsoft.com/services", "Найди OneDrive", "«Отменить» → подтверди"],
        "note": "Может быть частью Microsoft 365 — проверь, что отменяешь нужное."},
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
        "note": "Проекты останутся, часть функций станет платной по лимитам."},
    "ms365": {"name": "Microsoft 365", "emoji": "🪟", "where": "только сайт",
        "steps": ["Открой account.microsoft.com/services", "Найди Microsoft 365", "«Отменить» → подтверди"],
        "note": "После отмены Word и Excel перейдут в режим чтения."},
    "adobe": {"name": "Adobe Creative Cloud", "emoji": "🅰️", "where": "только сайт",
        "steps": ["Открой account.adobe.com/plans", "Найди свой план", "«Cancel plan» → подтверди"],
        "note": "При отмене годового плана может быть штраф за досрочное расторжение."},
    "kaspersky": {"name": "Kaspersky", "emoji": "🛡️", "where": "сайт или приложение",
        "steps": ["Открой my.kaspersky.com", "Раздел «Подписки»", "«Отключить автопродление»"],
        "note": "Отключай автопродление, лицензия работает до конца срока."},
    "perplexity": {"name": "Perplexity Pro", "emoji": "🔎", "where": "только сайт",
        "steps": ["Открой perplexity.ai → Settings", "Раздел «Subscription»", "«Cancel» → подтверди"],
        "note": "Если оплата через Apple — отменяй в подписках Apple ID."},
    "zoom": {"name": "Zoom", "emoji": "📹", "where": "только сайт",
        "steps": ["Открой zoom.us → Profile", "Раздел «Billing»", "«Cancel Subscription» → подтверди"],
        "note": "Бесплатный тариф останется, встречи ограничатся 40 минутами."},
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
        "note": "Проверь, что отключил подписку, а не уведомления."},
    "sber": {"name": "СберПрайм", "emoji": "🟢", "where": "СберБанк Онлайн",
        "steps": ["СберБанк Онлайн → «СберПрайм»", "Раздел «Подписка»", "«Отключить» → подтверди"],
        "note": "Проверь, что отключил подписку, а не уведомления."},
    "tbank": {"name": "Т-Банк Pro", "emoji": "🟡", "where": "приложение банка",
        "steps": ["Открой приложение Т-Банка", "Профиль → «Pro»", "«Отключить» → подтверди"],
        "note": "Кэшбэк и проценты вернутся к базовым."},
    "alfa": {"name": "Альфа-Смарт", "emoji": "🔴", "where": "приложение банка",
        "steps": ["Открой Альфа-Мобайл", "Раздел «Альфа-Смарт»", "«Отключить» → подтверди"],
        "note": "Проверь, не привязана ли подписка к пакету услуг."},
    "vtb": {"name": "ВТБ Привилегия", "emoji": "🔵", "where": "приложение банка",
        "steps": ["Открой ВТБ Онлайн", "Раздел «Привилегия»", "«Отключить» → подтверди"],
        "note": "Условия пакета могут требовать минимальный остаток."},
    "gazprom": {"name": "Газпром Бонус", "emoji": "⛽", "where": "приложение",
        "steps": ["Открой приложение «Газпром Бонус»", "Профиль → «Подписка»", "«Отключить» → подтверди"],
        "note": "Проверь, не входит ли в зарплатный пакет."},
    "mtspremium": {"name": "МТС Premium", "emoji": "📱", "where": "сайт или приложение",
        "steps": ["Открой mts.ru → личный кабинет", "Раздел «Подписки»", "«Отключить» → подтверди"],
        "note": "Часто включён в тариф — уточни, что не отключишь связь."},
    "beeline": {"name": "Билайн Premium", "emoji": "🟡", "where": "приложение",
        "steps": ["Открой «Мой Билайн»", "Раздел «Подписки»", "«Отключить» → подтверди"],
        "note": "Проверь, что подписка не входит в тарифный план."},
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
        "note": "Проверь, что отменил подписку, а не пробный период."},
    "psplus": {"name": "PlayStation Plus", "emoji": "🎮", "where": "на консоли",
        "steps": ["Настройки → «Управление учётной записью»", "«Подписки»", "«Отключить автоматическое продление»"],
        "note": "Отключай автопродление, иначе спишут за следующий период."},
    "gamepass": {"name": "Xbox Game Pass", "emoji": "🟩", "where": "только сайт",
        "steps": ["Открой account.microsoft.com/services", "Найди Game Pass", "«Отключить периодическое списание»"],
        "note": "Игры перестанут запускаться после окончания срока."},
    "vkplay": {"name": "VK Play", "emoji": "🕹️", "where": "сайт или приложение",
        "steps": ["Открой vkplay.ru → профиль", "Раздел «Подписка»", "«Отменить» → подтверди"],
        "note": "Купленные игры остаются, подписка — нет."},
    "geforce": {"name": "GeForce Now", "emoji": "🖥️", "where": "только сайт",
        "steps": ["Открой geforce.com/account", "Раздел «Membership»", "«Cancel» → подтверди"],
        "note": "Доступ закроется в конце оплаченного периода."},
    "tinder": {"name": "Tinder", "emoji": "🔥", "where": "приложение",
        "steps": ["Открой Tinder → профиль", "«Управление подпиской»", "«Отменить подписку» → подтверди"],
        "note": "Если оплата через Apple или Google — отменяй в подписках магазина."},
    "mamba": {"name": "Мамба", "emoji": "💬", "where": "сайт или приложение",
        "steps": ["Открой mamba.ru → профиль", "Раздел «Подписка»", "«Отменить» → подтверди"],
        "note": "Проверь, что отключил подписку, а не отдельную услугу."},
    "skyeng": {"name": "Skyeng", "emoji": "🗣️", "where": "сайт или приложение",
        "steps": ["Открой skyeng.ru → личный кабинет", "Раздел «Оплата»", "«Отменить занятия» → подтверди"],
        "note": "Если куплен пакет уроков — уточни условия возврата."},
    "skillbox": {"name": "Skillbox", "emoji": "🎓", "where": "сайт или приложение",
        "steps": ["Открой skillbox.ru → личный кабинет", "Раздел «Мои курсы»", "«Отменить подписку» → подтверди"],
        "note": "Доступ к курсу может остаться до конца оплаченного срока."},
    "puzzle": {"name": "Puzzle English", "emoji": "🧠", "where": "сайт или приложение",
        "steps": ["Открой puzzle-english.com → профиль", "Раздел «Подписка»", "«Отменить» → подтверди"],
        "note": "Проверь, что отключил автопродление."},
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

DOMAINS = {
    "yandex": "yandex.ru", "kinopoisk": "kinopoisk.ru", "ivi": "ivi.ru",
    "wink": "wink.ru", "okko": "okko.tv", "moretv": "more.tv",
    "start": "start.ru", "premier": "premier.one", "kion": "kion.ru",
    "amediateka": "amediateka.ru", "viju": "viju.ru", "megogo": "megogo.net",
    "smotrim": "smotrim.ru", "tricolor": "tricolor.tv", "netflix": "netflix.com",
    "spotify": "spotify.com", "vk": "vk.com", "zvuk": "zvuk.com",
    "mtsmusic": "music.mts.ru", "ytpremium": "youtube.com",
    "yandex360": "360.yandex.ru", "cloudmail": "cloud.mail.ru",
    "icloud": "icloud.com", "googleone": "one.google.com",
    "dropbox": "dropbox.com", "onedrive": "onedrive.live.com",
    "chatgpt": "chatgpt.com", "midjourney": "midjourney.com",
    "notion": "notion.so", "canva": "canva.com", "figma": "figma.com",
    "ms365": "microsoft.com", "adobe": "adobe.com", "kaspersky": "kaspersky.ru",
    "perplexity": "perplexity.ai", "zoom": "zoom.us",
    "ozon": "ozon.ru", "wb": "wildberries.ru", "yammarket": "market.yandex.ru",
    "samokat": "samokat.ru", "kuper": "kuper.ru",
    "sber": "sberbank.ru", "tbank": "tbank.ru", "alfa": "alfabank.ru",
    "vtb": "vtb.ru", "gazprom": "gazprombonus.ru",
    "mtspremium": "mts.ru", "beeline": "beeline.ru",
    "litres": "litres.ru", "mybook": "mybook.ru", "bookmate": "bookmate.com",
    "storytel": "storytel.com", "psplus": "playstation.com",
    "gamepass": "xbox.com", "vkplay": "vkplay.ru", "geforce": "geforce.com",
    "tinder": "tinder.com", "mamba": "mamba.ru", "skyeng": "skyeng.ru",
    "skillbox": "skillbox.ru", "puzzle": "puzzle-english.com",
    "telegram": "telegram.org", "3zaem": "3zaem.ru",
    "apple": "apple.com", "google": "play.google.com",
}


def services_payload():
    out = {}
    for k, d in SERVICES.items():
        item = dict(d)
        item["domain"] = DOMAINS.get(k, "")
        out[k] = item
    return out


WELCOME = (
    "🟣 <b>SubOff</b> — подписки под контролем\n\n"
    "Сколько уходит в месяц, когда следующее списание и как отменить любую подписку за минуту.\n\n"
    "Всё внутри приложения: каталог сервисов, твои подписки с суммами, календарь списаний.\n\n"
    "За 3 дня до списания напишу сюда."
)


def dsn_clean(url):
    """asyncpg не понимает sslmode и channel_binding в query — вырезаем, ssl включаем отдельно."""
    if not url:
        return "", False
    need_ssl = ("sslmode=require" in url) or ("neon.tech" in url)
    if "?" in url:
        url = url.split("?", 1)[0]
    return url, need_ssl


async def db_connect():
    global pool
    url, need_ssl = dsn_clean(DATABASE_URL)
    if not url:
        log.warning("DATABASE_URL пустой — работаем без базы, данные будут теряться")
        return
    pool = await asyncpg.create_pool(
        dsn=url,
        ssl="require" if need_ssl else None,
        min_size=1,
        max_size=5,
        statement_cache_size=0,
        command_timeout=15,
    )
    async with pool.acquire() as con:
        await con.execute(
            """
            CREATE TABLE IF NOT EXISTS subs_users (
                user_id  BIGINT PRIMARY KEY,
                username TEXT,
                items    JSONB NOT NULL DEFAULT '[]'::jsonb,
                updated  BIGINT
            )
            """
        )
    log.info("DB connected")


async def load_store():
    global store
    if pool:
        try:
            async with pool.acquire() as con:
                rows = await con.fetch("SELECT user_id, username, items FROM subs_users")
            store = {"users": {}}
            for r in rows:
                items = r["items"]
                if isinstance(items, str):
                    items = json.loads(items)
                store["users"][str(r["user_id"])] = {
                    "username": r["username"] or "",
                    "items": items or [],
                    "updated": 0,
                }
            log.info("Store loaded from DB: %s users", len(store["users"]))
            return
        except Exception as e:
            log.warning("DB load failed: %s", e)

    try:
        with open(STORE_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and isinstance(data.get("users"), dict):
            store = data
            log.info("Store loaded from file: %s users", len(store["users"]))
    except FileNotFoundError:
        pass
    except Exception as e:
        log.warning("Store load failed: %s", e)


async def persist_user(uid):
    """Сохранить одного пользователя: в базу, при её отсутствии — в файл."""
    u = store["users"].get(str(uid))
    if not u:
        return
    if pool:
        try:
            async with pool.acquire() as con:
                await con.execute(
                    """
                    INSERT INTO subs_users (user_id, username, items, updated)
                    VALUES ($1, $2, $3::jsonb, $4)
                    ON CONFLICT (user_id) DO UPDATE
                       SET username = EXCLUDED.username,
                           items    = EXCLUDED.items,
                           updated  = EXCLUDED.updated
                    """,
                    int(uid),
                    u.get("username", ""),
                    json.dumps(u.get("items", []), ensure_ascii=False),
                    int(time.time()),
                )
            return
        except Exception as e:
            log.warning("DB save failed uid=%s: %s", uid, e)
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
<title>SubOff</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<style>
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
:root{--bg:#05060b;--text:#eef1f7;--hint:#8f98aa;--accent:#8b5cff;--accent2:#25d0e6;--line:rgba(255,255,255,.10)}
html,body{margin:0;min-height:100%;background:var(--bg);color:var(--text);font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Inter,sans-serif;overflow-x:hidden}
#bg{position:fixed;inset:0;z-index:0;overflow:hidden;pointer-events:none;contain:strict;transform:translateZ(0)}
#mesh{position:absolute;inset:-30%;background:conic-gradient(from 0deg at 50% 50%,#7b5cff,#1fb6ff,#25d0e6,#2ee6a8,#ffd166,#ff4fa3,#a855f7,#7b5cff);opacity:.28}
#bg .blob{position:absolute;border-radius:50%;opacity:.60;animation:drift 30s ease-in-out infinite;will-change:transform}
#bg .blob:nth-child(2){width:78vmax;height:78vmax;left:-22%;top:-18%;background:radial-gradient(circle at 50% 50%,#7b5cff 0%,rgba(123,92,255,.5) 38%,transparent 72%)}
#bg .blob:nth-child(3){width:66vmax;height:66vmax;right:-20%;top:-2%;background:radial-gradient(circle at 50% 50%,#1fb6ff 0%,rgba(31,182,255,.5) 38%,transparent 72%);animation-duration:36s;animation-delay:-8s}
#bg .blob:nth-child(4){width:60vmax;height:60vmax;left:-12%;bottom:-20%;background:radial-gradient(circle at 50% 50%,#ff4fa3 0%,rgba(255,79,163,.5) 38%,transparent 72%);animation-duration:33s;animation-delay:-16s}
#bg .blob:nth-child(5){width:54vmax;height:54vmax;right:-10%;bottom:-14%;background:radial-gradient(circle at 50% 50%,#2ee6a8 0%,rgba(46,230,168,.5) 38%,transparent 72%);animation-duration:40s;animation-delay:-22s}
@keyframes drift{0%,100%{transform:translate3d(0,0,0) scale(1)}50%{transform:translate3d(6%,-7%,0) scale(1.12)}}
#veil{position:fixed;inset:0;z-index:1;pointer-events:none;background:linear-gradient(180deg,rgba(5,6,11,.20) 0%,rgba(5,6,11,.48) 42%,rgba(5,6,11,.78) 100%)}
.glass{background:linear-gradient(160deg,rgba(255,255,255,.11),rgba(255,255,255,.035));border:1px solid var(--line);backdrop-filter:blur(20px) saturate(150%);-webkit-backdrop-filter:blur(20px) saturate(150%);box-shadow:0 10px 34px rgba(0,0,0,.38),inset 0 1px 0 rgba(255,255,255,.14)}
main{position:relative;z-index:2;padding-bottom:112px}
#err{display:none;margin:10px 16px 0;padding:10px 12px;border-radius:14px;background:rgba(255,80,80,.14);border:1px solid rgba(255,120,120,.3);color:#ffc2c2;font-size:12.5px;line-height:1.4}
header{padding:20px 18px 10px}
.kicker{font-size:12px;letter-spacing:2.4px;text-transform:uppercase;color:var(--hint);margin-bottom:8px}
h1{margin:0 0 6px;font-size:30px;line-height:1.1;letter-spacing:-1px;font-weight:700;background:linear-gradient(120deg,#fff 20%,#c9b8ff 55%,#8fe6ff 85%,#b6ffe4 100%);-webkit-background-clip:text;background-clip:text;-webkit-text-fill-color:transparent}
.sub{margin:0 0 16px;font-size:13.5px;color:var(--hint);line-height:1.45}
h3{margin:24px 0 10px;font-size:11.5px;color:var(--hint);font-weight:700;text-transform:uppercase;letter-spacing:1.4px}
.screen{display:none;padding:0 16px 20px}
.screen.active{display:block}
.list{display:flex;flex-direction:column;gap:10px}
.search{position:relative}
.search svg{position:absolute;left:14px;top:50%;transform:translateY(-50%);width:18px;height:18px;color:var(--hint)}
#q{width:100%;padding:14px 16px 14px 42px;border-radius:18px;border:1px solid var(--line);background:rgba(255,255,255,.06);backdrop-filter:blur(18px);-webkit-backdrop-filter:blur(18px);color:var(--text);font-size:15px;outline:none;font-family:inherit}
#q::placeholder{color:var(--hint)}
.card{display:flex;align-items:center;gap:14px;width:100%;padding:15px 16px;border-radius:20px;color:var(--text);font:inherit;text-align:left;cursor:pointer;transition:transform .12s ease,box-shadow .2s}
.card:active{transform:scale(.975)}
.emoji{font-size:24px;line-height:1;filter:drop-shadow(0 4px 10px rgba(0,0,0,.4))}
.emoji.big{font-size:34px}
.logo{position:relative;width:42px;height:42px;flex:0 0 auto;display:flex;align-items:center;justify-content:center;border-radius:50%;background:rgba(255,255,255,.06);border:1px solid rgba(255,255,255,.09);overflow:hidden}
.logo .emoji{font-size:21px}
.logo img{position:absolute;inset:0;width:100%;height:100%;object-fit:contain;padding:7px;background:transparent;border-radius:50%;filter:drop-shadow(0 2px 6px rgba(0,0,0,.45))}
.logo.big{width:54px;height:54px}
.logo.big .emoji{font-size:27px}
.logo.big img{padding:9px}
.txt{display:flex;flex-direction:column;gap:3px;flex:1;min-width:0}
.txt b{font-size:15.5px;font-weight:600;letter-spacing:-.2px}
.txt small{font-size:12px;color:var(--hint);line-height:1.35}
.chev{color:var(--hint);font-size:20px;opacity:.7}
.empty{padding:30px 10px;color:var(--hint);font-size:14px;text-align:center;line-height:1.55}
.totals{display:flex;gap:10px;margin-bottom:16px}
.totals>div{flex:1;border-radius:20px;padding:16px}
.totals small{display:block;font-size:11.5px;color:var(--hint);margin-bottom:6px;letter-spacing:.4px}
.totals b{font-size:22px;letter-spacing:-.7px;font-weight:700}
.row{display:flex;align-items:center;gap:12px;padding:14px 16px;border-radius:20px;margin-bottom:10px}
.mini{padding:9px 13px;border-radius:12px;border:1px solid var(--line);background:rgba(255,255,255,.07);color:var(--text);font-size:12px;font-weight:600;cursor:pointer;transition:transform .12s}
.mini:active{transform:scale(.94)}
.calrow{display:flex;gap:14px;align-items:center;padding:14px 16px;border-radius:20px;margin-bottom:10px}
.calrow.soon{border-color:rgba(139,92,255,.55);box-shadow:0 0 0 1px rgba(139,92,255,.25),0 10px 34px rgba(80,40,200,.3)}
.calrow .date{display:flex;flex-direction:column;min-width:96px}
.calrow .date b{font-size:13px}
.calrow .date small{font-size:11px;color:var(--hint)}
.card2{border-radius:20px;padding:18px}
.card2 b{font-size:15px}
.muted{font-size:13px;color:var(--hint);line-height:1.5;margin:8px 0 0}
.badge{display:inline-block;margin-left:8px;padding:3px 9px;border-radius:9px;background:rgba(139,92,255,.22);color:#c9b8ff;font-size:10.5px;font-weight:700;letter-spacing:.4px;vertical-align:middle}
.switch{display:flex;align-items:center;justify-content:space-between;gap:14px;margin-top:14px}
.track{width:52px;height:30px;border-radius:15px;background:rgba(255,255,255,.12);border:1px solid var(--line);position:relative;transition:background .25s;flex:0 0 auto}
.track.on{background:linear-gradient(120deg,#8b5cff,#25d0e6)}
.knob{position:absolute;top:3px;left:3px;width:22px;height:22px;border-radius:50%;background:#fff;transition:transform .25s cubic-bezier(.3,.9,.2,1);box-shadow:0 2px 6px rgba(0,0,0,.35)}
.track.on .knob{transform:translateX(22px)}
.tabs{position:fixed;left:12px;right:12px;bottom:calc(10px + env(safe-area-inset-bottom));display:flex;padding:8px;border-radius:26px;z-index:7}
#ind{position:absolute;top:8px;bottom:8px;left:8px;width:calc((100% - 16px) / 4);border-radius:20px;background:linear-gradient(160deg,rgba(255,255,255,.20),rgba(255,255,255,.06));border:1px solid rgba(255,255,255,.18);box-shadow:0 6px 20px rgba(0,0,0,.35),inset 0 1px 0 rgba(255,255,255,.25);transition:transform .34s cubic-bezier(.3,.9,.2,1);z-index:1}
.tab{flex:1;position:relative;z-index:2;display:flex;flex-direction:column;align-items:center;gap:3px;padding:8px 0;background:none;border:0;color:var(--hint);font:inherit;cursor:pointer;transition:color .25s}
.tab svg{width:21px;height:21px}
.tab small{font-size:10px;font-weight:600;letter-spacing:.2px}
.tab.active{color:#fff}
#backdrop{position:fixed;inset:0;background:rgba(0,0,0,.6);backdrop-filter:blur(3px);opacity:0;pointer-events:none;transition:opacity .22s;z-index:8}
#backdrop.show{opacity:1;pointer-events:auto}
.sheet{position:fixed;left:0;right:0;bottom:0;transform:translateY(105%);transition:transform .3s cubic-bezier(.2,.85,.2,1);z-index:9;max-height:88vh;overflow:auto;border-radius:28px 28px 0 0;padding:10px 18px calc(26px + env(safe-area-inset-bottom))}
.sheet.show{transform:translateY(0)}
.grab{width:40px;height:4px;border-radius:2px;background:rgba(255,255,255,.22);margin:8px auto 18px}
.sheet-head{display:flex;gap:14px;align-items:center;margin-bottom:18px}
.sheet-head b{font-size:19px;display:block;letter-spacing:-.3px}
.sheet-head small{font-size:12px;color:var(--hint)}
ol{margin:0 0 16px;padding-left:0;list-style:none;counter-reset:s}
li{counter-increment:s;margin-bottom:12px;font-size:15px;line-height:1.45;padding-left:38px;position:relative}
li::before{content:counter(s);position:absolute;left:0;top:-1px;width:26px;height:26px;border-radius:9px;display:flex;align-items:center;justify-content:center;font-size:12px;font-weight:700;color:#c9b8ff;background:rgba(139,92,255,.18);border:1px solid rgba(139,92,255,.3)}
.note{font-size:12.5px;color:var(--hint);line-height:1.5;margin-bottom:18px;padding:12px 14px;border-radius:14px;background:rgba(255,255,255,.05);border:1px solid var(--line)}
.lbl{display:block;font-size:12px;color:var(--hint);margin:16px 0 8px;letter-spacing:.3px}
.inp{width:100%;padding:14px 16px;border-radius:16px;border:1px solid var(--line);background:rgba(255,255,255,.07);color:var(--text);font-size:15px;outline:none;font-family:inherit;appearance:none}
.primary{width:100%;padding:16px;margin-top:20px;border:0;border-radius:18px;background:linear-gradient(120deg,#8b5cff,#5a8dff 45%,#25d0e6 75%,#2ee6a8 100%);color:#fff;font-size:15.5px;font-weight:700;cursor:pointer;letter-spacing:.2px;box-shadow:0 12px 30px rgba(90,80,255,.4);transition:transform .12s}
.primary:active{transform:scale(.975)}
@media (prefers-reduced-motion: reduce){#bg .blob{animation:none}}
</style>
</head>
<body>
<div id="bg">
  <div id="mesh"></div>
  <span class="blob"></span><span class="blob"></span>
  <span class="blob"></span><span class="blob"></span>
</div>
<div id="veil"></div>
<div id="err"></div>
<main>
  <section class="screen active" id="screen-catalog">
    <header>
      <div class="kicker">SubOff</div>
      <h1>Каталог</h1>
      <p class="sub">Выбери сервис — покажу, как отписаться</p>
      <div class="search">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"><circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/></svg>
        <input id="q" placeholder="Поиск: яндекс, apple, okko…" autocomplete="off">
      </div>
    </header>
    <div id="cat-list" class="list"></div>
  </section>

  <section class="screen" id="screen-mine">
    <header>
      <div class="kicker">SubOff</div>
      <h1>Мои подписки</h1>
      <p class="sub">Сколько уходит и когда спишут</p>
    </header>
    <div id="mine-list"></div>
  </section>

  <section class="screen" id="screen-cal">
    <header>
      <div class="kicker">SubOff</div>
      <h1>Календарь</h1>
      <p class="sub">Ближайшие списания по датам</p>
    </header>
    <div id="cal-list"></div>
  </section>

  <section class="screen" id="screen-profile">
    <header>
      <div class="kicker">SubOff</div>
      <h1>Профиль</h1>
      <p class="sub">Аккаунт, экономия, история</p>
    </header>
    <div id="profile-body"></div>
  </section>
</main>

<nav class="tabs glass" id="tabs">
  <div id="ind"></div>
  <button class="tab active" data-tab="catalog">
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="7" height="7" rx="2"/><rect x="14" y="3" width="7" height="7" rx="2"/><rect x="3" y="14" width="7" height="7" rx="2"/><rect x="14" y="14" width="7" height="7" rx="2"/></svg>
    <small>Каталог</small>
  </button>
  <button class="tab" data-tab="mine">
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="2.5" y="5" width="19" height="14" rx="3.5"/><path d="M2.5 10h19"/></svg>
    <small>Мои</small>
  </button>
  <button class="tab" data-tab="cal">
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="5" width="18" height="16" rx="3.5"/><path d="M8 3v4M16 3v4M3 11h18"/></svg>
    <small>Календарь</small>
  </button>
  <button class="tab" data-tab="profile">
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="8" r="3.6"/><path d="M4.5 20c1.4-3.6 4.2-5.4 7.5-5.4S18.1 16.4 19.5 20"/></svg>
    <small>Профиль</small>
  </button>
</nav>

<div id="backdrop"></div>
<div class="sheet glass" id="sheet"><div class="grab"></div><div id="sheet-body"></div></div>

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
  var SND = "snd_v1";
  var soundOn = true;
  try { var s = localStorage.getItem(SND); if (s === "0") soundOn = false; } catch(e){}

  var AC = null;
  function click(freq){
    if (!soundOn) return;
    try {
      var Ctx = window.AudioContext || window.webkitAudioContext;
      if (!Ctx) return;
      AC = AC || new Ctx();
      if (AC.state === "suspended") AC.resume();
      var t = AC.currentTime;
      var f = freq || 620;
      var o = AC.createOscillator();
      var g = AC.createGain();
      o.type = "sine";
      o.frequency.setValueAtTime(f, t);
      o.frequency.exponentialRampToValueAtTime(f * 0.55, t + 0.10);
      g.gain.setValueAtTime(0.0001, t);
      g.gain.exponentialRampToValueAtTime(0.09, t + 0.012);
      g.gain.exponentialRampToValueAtTime(0.0001, t + 0.14);
      o.connect(g); g.connect(AC.destination);
      o.start(t); o.stop(t + 0.16);
    } catch(e){}
    try { if (tg && tg.HapticFeedback) tg.HapticFeedback.impactOccurred("light"); } catch(e){}
  }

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
  function parseDate(v){ var a = String(v).split("-").map(Number); return new Date(a[0], (a[1]||1)-1, a[2]||1); }
  function daysLeft(v){ var t = new Date(); t.setHours(0,0,0,0); return Math.round((parseDate(v) - t) / 86400000); }
  function fmtDate(v){ try { return parseDate(v).toLocaleDateString("ru-RU", { day:"numeric", month:"long" }); } catch(e){ return v; } }
  function fmt(n){ return (Number(n)||0).toLocaleString("ru-RU") + " ₽"; }
  function monthly(it){ return it.period === "year" ? Math.round(it.price / 12) : it.price; }

  function logo(d, big){
    var em = '<span class="emoji">' + (d.emoji || "") + '</span>';
    if (!d || !d.domain) return '<span class="logo' + (big ? " big" : "") + '">' + em + '</span>';
    return '<span class="logo' + (big ? " big" : "") + '">' + em +
      '<img src="https://icons.duckduckgo.com/ip3/' + d.domain + '.ico" alt="" loading="lazy" onerror="this.remove()"></span>';
  }

  function save(){
    var raw = JSON.stringify(state);
    try { localStorage.setItem(KEY, raw); } catch(e){}
    if (tg && tg.CloudStorage) {
      try { tg.CloudStorage.setItem(KEY, raw, function(err){ if (!err) { cloud = true; } }); } catch(e){}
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
    var term = (($("q").value) || "").trim().toLowerCase();
    var keys = Object.keys(DATA).filter(function(k){
      var d = DATA[k];
      return !term || (d.name || "").toLowerCase().indexOf(term) >= 0 || k.indexOf(term) >= 0;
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
      return '<button class="card glass" data-k="' + k + '">' +
        logo(d) +
        '<span class="txt"><b>' + d.name + '</b><small>' + (d.where || "") + '</small></span>' +
        '<span class="chev">›</span></button>';
    }).join("");
    var btns = box.querySelectorAll("[data-k]");
    for (var i = 0; i < btns.length; i++) {
      btns[i].addEventListener("click", function(){
        click(700);
        openService(this.getAttribute("data-k"));
      });
    }
  }

  function showSheet(){ $("sheet").classList.add("show"); $("backdrop").classList.add("show"); }
  function closeSheet(){ $("sheet").classList.remove("show"); $("backdrop").classList.remove("show"); }

  function openService(k){
    var d = DATA[k];
    if (!d) return;
    var steps = d.steps.map(function(x){ return "<li>" + x + "</li>"; }).join("");
    $("sheet-body").innerHTML =
      '<div class="sheet-head">' + logo(d, true) +
      '<div><b>' + d.name + '</b><small>' + (d.where || "") + '</small></div></div>' +
      '<ol>' + steps + '</ol>' +
      (d.note ? '<div class="note">' + d.note + '</div>' : "") +
      '<button class="primary" id="usebtn">Я пользуюсь — добавить в «Мои»</button>';
    $("usebtn").addEventListener("click", function(){ click(560); openForm(k); });
    showSheet();
  }

  function openForm(k){
    var d = DATA[k];
    if (!d) return;
    $("sheet-body").innerHTML =
      '<div class="sheet-head">' + logo(d, true) +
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
      click(520);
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
    var html = '<div class="totals">' +
      '<div class="glass"><small>В месяц</small><b>' + fmt(m) + '</b></div>' +
      '<div class="glass"><small>В год</small><b>' + fmt(y) + '</b></div></div>';
    if (!act.length) {
      html += '<div class="empty">Пока пусто. Открой каталог и добавь подписку — посчитаем, сколько уходит.</div>';
    }
    act.forEach(function(i){
      var dl = daysLeft(i.next);
      var tail = dl < 0 ? "просрочено" : (dl === 0 ? "сегодня" : "через " + dl + " дн.");
      html += '<div class="row glass"><span class="emoji">' + (i.emoji || "") + '</span>' +
        '<div class="txt"><b>' + i.name + '</b><small>' + fmt(i.price) +
        (i.period === "year" ? " / год" : " / мес") + ' · ' + fmtDate(i.next) + ' · ' + tail +
        '</small></div><button class="mini" data-cancel="' + i.id + '">Отменил</button></div>';
    });
    $("mine-list").innerHTML = html;
    var btns = document.querySelectorAll("[data-cancel]");
    for (var i = 0; i < btns.length; i++) {
      btns[i].addEventListener("click", function(){
        click(420);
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
      return '<div class="calrow glass' + (soon ? " soon" : "") + '">' +
        '<div class="date"><b>' + fmtDate(i.next) + '</b><small>' + tail + '</small></div>' +
        '<div class="txt"><b>' + (i.emoji || "") + " " + i.name + '</b><small>' + fmt(i.price) + '</small></div></div>';
    }).join("");
  }

  function renderProfile(){
    var acc;
    if (me && me.ok) {
      var name = me.username ? "@" + me.username : (me.first_name || "Ваш аккаунт");
      acc = '<div class="card2 glass"><b>' + name + '<span class="badge">ПРОВЕРЕН</span></b>' +
            '<p class="muted">Telegram ID ' + me.id + '. Подписки привязаны к этому аккаунту: сменишь телефон — список останется.</p></div>';
    } else {
      acc = '<div class="card2 glass"><b>Аккаунт не подтверждён</b>' +
            '<p class="muted">Открой приложение кнопкой в чате с ботом — тогда данные привяжутся к твоему Telegram ID.</p></div>';
    }

    var cancelled = state.items.filter(function(i){ return i.status === "cancelled"; });
    var saved = 0;
    cancelled.forEach(function(i){ saved += monthly(i); });

    var html = '<h3>Аккаунт</h3>' + acc;
    html += '<div class="totals">' +
      '<div class="glass"><small>Отменено</small><b>' + cancelled.length + '</b></div>' +
      '<div class="glass"><small>Экономия в месяц</small><b>' + fmt(saved) + '</b></div></div>';

    if (cancelled.length) {
      html += '<h3>История</h3>';
      cancelled.forEach(function(i){
        html += '<div class="row glass"><span class="emoji">' + (i.emoji || "") + '</span>' +
          '<div class="txt"><b>' + i.name + '</b><small>' + fmt(i.price) +
          (i.cancelledAt ? " · отменено " + fmtDate(i.cancelledAt) : "") + '</small></div></div>';
      });
    }

    html += '<h3>Звук</h3><div class="card2 glass"><b>Звук нажатий</b>' +
      '<p class="muted">Короткий отклик на тапы по карточкам и вкладкам.</p>' +
      '<div class="switch"><span class="muted">' + (soundOn ? "Включён" : "Выключен") + '</span>' +
      '<div class="track' + (soundOn ? " on" : "") + '" id="sndtrack"><div class="knob"></div></div></div></div>';

    html += '<h3>Напоминания</h3><div class="card2 glass"><b>За 3 дня до списания</b>' +
      '<p class="muted">Бот напишет в чат и подскажет, как отменить.</p></div>';

    html += '<h3>Хранение</h3><div class="card2 glass"><b>' +
      (cloud ? "Облако Telegram" : "Это устройство") + '</b>' +
      '<p class="muted">' + (cloud
        ? "Список лежит в облаке Telegram и синхронизируется между устройствами. На сервере — только то, что нужно для напоминаний: Telegram ID, название сервиса, сумма и дата списания."
        : "Облако недоступно — список хранится только на этом устройстве.") + '</p></div>';

    $("profile-body").innerHTML = html;

    var track = $("sndtrack");
    if (track) {
      track.addEventListener("click", function(){
        soundOn = !soundOn;
        try { localStorage.setItem(SND, soundOn ? "1" : "0"); } catch(e){}
        if (soundOn) click(760);
        renderProfile();
      });
    }
  }

  function renderAll(){
    try { renderCatalog(); } catch(e){ showErr("каталог: " + e.message); }
    try { renderMine(); } catch(e){ showErr("мои: " + e.message); }
    try { renderCal(); } catch(e){ showErr("календарь: " + e.message); }
    try { renderProfile(); } catch(e){ showErr("профиль: " + e.message); }
  }

  function moveInd(name){
    var tabs = document.querySelectorAll(".tab");
    var idx = 0;
    for (var i = 0; i < tabs.length; i++) {
      if (tabs[i].getAttribute("data-tab") === name) { idx = i; }
    }
    var ind = $("ind");
    if (ind) ind.style.transform = "translateX(" + (idx * 100) + "%)";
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
    moveInd(name);
    window.scrollTo(0, 0);
  }

  function renderTabs(){
    var tabs = document.querySelectorAll(".tab");
    for (var i = 0; i < tabs.length; i++) {
      tabs[i].addEventListener("click", function(){
        click(660);
        switchTab(this.getAttribute("data-tab"));
      });
    }
    moveInd("catalog");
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
        services_payload(),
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
        await persist_user(res["id"])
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
            for uid in store["users"]:
                await persist_user(uid)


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

    await db_connect()
    await load_store()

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