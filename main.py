import os
import re
import json
import time
import hmac
import hashlib
import asyncio
import html
import logging
import calendar
import urllib.parse
from datetime import date, datetime, timedelta

import aiohttp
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
APP_VERSION = "13"
DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()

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
pool = None

SERVICES = {
    "yandex": {"name": "Яндекс Плюс", "emoji": "🟡", "where": "сайт или приложение", "steps": ["Открой plus.yandex.ru и войди в аккаунт", "Раздел «Подписка» → «Отменить подписку»", "Подтверди отмену"], "note": "Доступ сохранится до конца оплаченного периода."},
    "kinopoisk": {"name": "Кинопоиск", "emoji": "🎬", "where": "сайт или приложение", "steps": ["Открой kinopoisk.ru → профиль", "Раздел «Подписки»", "Выбери подписку → «Отменить»"], "note": "Если подписка идёт через Яндекс Плюс — отменяется там же."},
    "ivi": {"name": "Иви", "emoji": "🎥", "where": "сайт или приложение", "steps": ["Открой ivi.ru → войди в аккаунт", "Профиль → «Мои подписки»", "«Отменить подписку» → подтверди"], "note": "Отмена действует до конца оплаченного периода."},
    "wink": {"name": "Wink", "emoji": "📺", "where": "сайт или приложение", "steps": ["Открой wink.ru → профиль", "Раздел «Подписка»", "«Отменить» → подтверди"], "note": "Если подписка через Ростелеком — отменяется в кабинете провайдера."},
    "okko": {"name": "Okko", "emoji": "🍿", "where": "сайт или приложение", "steps": ["Открой okko.tv → профиль", "Раздел «Подписки»", "«Отменить подписку» → подтверди"], "note": "Если подписка через СберПрайм — отменяй в СберБанк Онлайн."},
    "moretv": {"name": "More.tv", "emoji": "🎞️", "where": "сайт или приложение", "steps": ["Открой more.tv → профиль", "Раздел «Подписка»", "«Отменить подписку» → подтверди"], "note": "Проверь, не идёт ли оплата через сторонний сервис."},
    "start": {"name": "START", "emoji": "🎭", "where": "сайт или приложение", "steps": ["Открой start.ru → профиль", "«Моя подписка»", "«Отменить» → подтверди"], "note": "Отмена действует до конца оплаченного периода."},
    "premier": {"name": "PREMIER", "emoji": "🌟", "where": "сайт или приложение", "steps": ["Открой premier.one → профиль", "Раздел «Подписка»", "«Отменить» → подтверди"], "note": "Если оплата через Apple — отменяй в подписках Apple ID."},
    "kion": {"name": "Kion", "emoji": "🔵", "where": "сайт или приложение", "steps": ["Открой kion.ru → профиль", "Раздел «Подписка»", "«Отменить» → подтверди"], "note": "Если подписка через МТС — отменяется в приложении МТС."},
    "amediateka": {"name": "Амедиатека", "emoji": "🎪", "where": "сайт или приложение", "steps": ["Открой amediateka.ru → профиль", "Раздел «Подписка»", "«Отменить» → подтверди"], "note": "Может идти через партнёра — тогда отменяй там."},
    "viju": {"name": "Viju", "emoji": "👁️", "where": "сайт или приложение", "steps": ["Открой viju.ru → профиль", "Раздел «Подписка»", "«Отменить» → подтверди"], "note": "Отмена действует до конца оплаченного периода."},
    "megogo": {"name": "Megogo", "emoji": "🟣", "where": "сайт или приложение", "steps": ["Открой megogo.net → профиль", "Раздел «Подписка»", "«Отменить» → подтверди"], "note": "Проверь, что отключил подписку, а не пробный период."},
    "smotrim": {"name": "Смотрим", "emoji": "📡", "where": "сайт или приложение", "steps": ["Открой smotrim.ru → профиль", "Раздел «Подписка»", "«Отменить» → подтверди"], "note": "Доступ сохранится до конца оплаченного периода."},
    "tricolor": {"name": "Триколор Кино и ТВ", "emoji": "🛰️", "where": "сайт или приложение", "steps": ["Открой id.tricolor.tv → войди", "Раздел «Мои подписки»", "«Отключить» → подтверди"], "note": "Оборудование остаётся у тебя, отключается только пакет."},
    "netflix": {"name": "Netflix", "emoji": "🍎", "where": "только сайт", "steps": ["Открой netflix.com/account", "Раздел «Membership»", "«Cancel Membership» → подтверди"], "note": "В РФ работает только с зарубежной картой или через посредника."},
    "spotify": {"name": "Spotify", "emoji": "🎧", "where": "только сайт", "steps": ["Открой account.spotify.com в браузере", "Раздел «План» → «Изменить план»", "Прокрути вниз → «Отменить Premium»"], "note": "В приложении отменить нельзя, только через сайт."},
    "vk": {"name": "VK Музыка", "emoji": "🎵", "where": "сайт или приложение", "steps": ["Открой vk.com → «Сервисы» → VK Музыка", "Раздел «Подписка»", "«Отменить подписку» → подтверди"], "note": "Если оплата через VK Pay — отменяй в разделе платежей."},
    "zvuk": {"name": "Звук", "emoji": "🔊", "where": "сайт или приложение", "steps": ["Открой zvuk.com → профиль", "Раздел «Подписка»", "«Отменить» → подтверди"], "note": "Может идти через СберПрайм — тогда отменяй в СберБанк Онлайн."},
    "mtsmusic": {"name": "МТС Музыка", "emoji": "🎶", "where": "сайт или приложение", "steps": ["Открой music.mts.ru → профиль", "Раздел «Подписка»", "«Отключить» → подтверди"], "note": "Часто входит в тариф МТС — проверь, не отключится ли вместе с ним."},
    "ytpremium": {"name": "YouTube Premium", "emoji": "▶️", "where": "только сайт", "steps": ["Открой youtube.com/paid_memberships", "Найди свою подписку", "«Отменить» → подтверди"], "note": "Если оформлено через Apple — отменяй в подписках Apple ID."},
    "yandex360": {"name": "Яндекс 360", "emoji": "☁️", "where": "сайт или приложение", "steps": ["Открой 360.yandex.ru → войди", "Раздел «Подписка»", "«Отменить» → подтверди"], "note": "После отмены лишние файлы станут доступны только для чтения."},
    "cloudmail": {"name": "Облако Mail.ru", "emoji": "📦", "where": "сайт или приложение", "steps": ["Открой cloud.mail.ru → профиль", "Раздел «Подписка»", "«Отключить» → подтверди"], "note": "Проверь, что тариф не входит в подписку Mail.ru Combo."},
    "icloud": {"name": "iCloud+", "emoji": "🍏", "where": "iPhone / iPad", "steps": ["Настройки → твоё имя (Apple ID)", "«Подписки» → iCloud+", "«Отменить подписку»"], "note": "При отмене место уменьшится до 5 ГБ."},
    "googleone": {"name": "Google One", "emoji": "🔷", "where": "сайт или приложение", "steps": ["Открой one.google.com", "Раздел «Настройки»", "«Отменить подписку» → подтверди"], "note": "После отмены место уменьшится до 15 ГБ."},
    "dropbox": {"name": "Dropbox", "emoji": "🗂️", "where": "только сайт", "steps": ["Открой dropbox.com/account/plan", "Нажми «Cancel plan»", "Подтверди отмену"], "note": "Файлы сверх лимита останутся, но новые не загрузятся."},
    "onedrive": {"name": "OneDrive", "emoji": "🌐", "where": "только сайт", "steps": ["Открой account.microsoft.com/services", "Найди OneDrive", "«Отменить» → подтверди"], "note": "Может быть частью Microsoft 365 — проверь, что отменяешь нужное."},
    "chatgpt": {"name": "ChatGPT Plus", "emoji": "🤖", "where": "только сайт", "steps": ["Открой chatgpt.com → Settings", "Раздел «Subscription»", "«Cancel plan» → подтверди"], "note": "Если оплата через Apple — отменяй в подписках Apple ID."},
    "midjourney": {"name": "Midjourney", "emoji": "🎨", "where": "только сайт", "steps": ["Открой midjourney.com/account", "Раздел «Manage Sub»", "«Cancel Plan» → подтверди"], "note": "Отмена действует до конца оплаченного месяца."},
    "notion": {"name": "Notion", "emoji": "📝", "where": "сайт или приложение", "steps": ["Открой notion.so → Settings", "Раздел «Plans»", "«Downgrade» → подтверди"], "note": "Данные останутся, часть блоков станет недоступна."},
    "canva": {"name": "Canva Pro", "emoji": "🖌️", "where": "сайт или приложение", "steps": ["Открой canva.com → профиль", "«Платежи и планы»", "«Отменить подписку» → подтверди"], "note": "Скачанные работы остаются у тебя."},
    "figma": {"name": "Figma", "emoji": "🧩", "where": "только сайт", "steps": ["Открой figma.com → Settings", "Раздел «Plans»", "«Downgrade» → подтверди"], "note": "Проекты останутся, часть функций станет платной по лимитам."},
    "ms365": {"name": "Microsoft 365", "emoji": "🪟", "where": "только сайт", "steps": ["Открой account.microsoft.com/services", "Найди Microsoft 365", "«Отменить» → подтверди"], "note": "После отмены Word и Excel перейдут в режим чтения."},
    "adobe": {"name": "Adobe Creative Cloud", "emoji": "🅰️", "where": "только сайт", "steps": ["Открой account.adobe.com/plans", "Найди свой план", "«Cancel plan» → подтверди"], "note": "При отмене годового плана может быть штраф за досрочное расторжение."},
    "kaspersky": {"name": "Kaspersky", "emoji": "🛡️", "where": "сайт или приложение", "steps": ["Открой my.kaspersky.com", "Раздел «Подписки»", "«Отключить автопродление»"], "note": "Отключай автопродление, лицензия работает до конца срока."},
    "perplexity": {"name": "Perplexity Pro", "emoji": "🔎", "where": "только сайт", "steps": ["Открой perplexity.ai → Settings", "Раздел «Subscription»", "«Cancel» → подтверди"], "note": "Если оплата через Apple — отменяй в подписках Apple ID."},
    "zoom": {"name": "Zoom", "emoji": "📹", "where": "только сайт", "steps": ["Открой zoom.us → Profile", "Раздел «Billing»", "«Cancel Subscription» → подтверди"], "note": "Бесплатный тариф останется, встречи ограничатся 40 минутами."},
    "ozon": {"name": "Ozon Premium", "emoji": "🔵", "where": "сайт или приложение", "steps": ["Открой ozon.ru → профиль", "Раздел «Ozon Premium»", "«Отключить» → подтверди"], "note": "Проверь, не оплачен ли год вперёд — тогда деньги не вернут."},
    "wb": {"name": "WB Клуб", "emoji": "🟣", "where": "сайт или приложение", "steps": ["Открой wildberries.ru → профиль", "Раздел «WB Клуб»", "«Отменить подписку» → подтверди"], "note": "Скидки по клубу перестанут действовать сразу."},
    "yammarket": {"name": "Яндекс Маркет Плюс", "emoji": "🛒", "where": "сайт или приложение", "steps": ["Открой market.yandex.ru → профиль", "Раздел «Плюс»", "«Отменить» → подтверди"], "note": "Может быть частью общего Яндекс Плюса — тогда отменяется там."},
    "samokat": {"name": "Самокат Прайм", "emoji": "🛴", "where": "приложение", "steps": ["Открой приложение Самокат", "Профиль → «Прайм»", "«Отключить» → подтверди"], "note": "Бесплатная доставка перестанет действовать сразу."},
    "kuper": {"name": "Купер", "emoji": "🥕", "where": "приложение", "steps": ["Открой приложение Купер", "Профиль → «Подписка»", "«Отключить» → подтверди"], "note": "Проверь, что отключил подписку, а не уведомления."},
    "sber": {"name": "СберПрайм", "emoji": "🟢", "where": "СберБанк Онлайн", "steps": ["СберБанк Онлайн → «СберПрайм»", "Раздел «Подписка»", "«Отключить» → подтверди"], "note": "Проверь, что отключил подписку, а не уведомления."},
    "tbank": {"name": "Т-Банк Pro", "emoji": "🟡", "where": "приложение банка", "steps": ["Открой приложение Т-Банка", "Профиль → «Pro»", "«Отключить» → подтверди"], "note": "Кэшбэк и проценты вернутся к базовым."},
    "alfa": {"name": "Альфа-Смарт", "emoji": "🔴", "where": "приложение банка", "steps": ["Открой Альфа-Мобайл", "Раздел «Альфа-Смарт»", "«Отключить» → подтверди"], "note": "Проверь, не привязана ли подписка к пакету услуг."},
    "vtb": {"name": "ВТБ Привилегия", "emoji": "🔵", "where": "приложение банка", "steps": ["Открой ВТБ Онлайн", "Раздел «Привилегия»", "«Отключить» → подтверди"], "note": "Условия пакета могут требовать минимальный остаток."},
    "gazprom": {"name": "Газпром Бонус", "emoji": "⛽", "where": "приложение", "steps": ["Открой приложение «Газпром Бонус»", "Профиль → «Подписка»", "«Отключить» → подтверди"], "note": "Проверь, не входит ли в зарплатный пакет."},
    "mtspremium": {"name": "МТС Premium", "emoji": "📱", "where": "сайт или приложение", "steps": ["Открой mts.ru → личный кабинет", "Раздел «Подписки»", "«Отключить» → подтверди"], "note": "Часто включён в тариф — уточни, что не отключишь связь."},
    "beeline": {"name": "Билайн Premium", "emoji": "🟡", "where": "приложение", "steps": ["Открой «Мой Билайн»", "Раздел «Подписки»", "«Отключить» → подтверди"], "note": "Проверь, что подписка не входит в тарифный план."},
    "litres": {"name": "Литрес", "emoji": "📚", "where": "сайт или приложение", "steps": ["Открой litres.ru → профиль", "Раздел «Подписка»", "«Отменить» → подтверди"], "note": "Купленные книги остаются у тебя навсегда."},
    "mybook": {"name": "MyBook", "emoji": "📖", "where": "сайт или приложение", "steps": ["Открой mybook.ru → профиль", "Раздел «Подписка»", "«Отменить» → подтверди"], "note": "Доступ закроется в конце оплаченного периода."},
    "bookmate": {"name": "Bookmate", "emoji": "📕", "where": "сайт или приложение", "steps": ["Открой bookmate.com → профиль", "Раздел «Подписка»", "«Отменить» → подтверди"], "note": "Если оплата через Apple — отменяй в подписках Apple ID."},
    "storytel": {"name": "Storytel", "emoji": "🎧", "where": "сайт или приложение", "steps": ["Открой storytel.com → профиль", "Раздел «Подписка»", "«Отменить» → подтверди"], "note": "Проверь, что отменил подписку, а не пробный период."},
    "psplus": {"name": "PlayStation Plus", "emoji": "🎮", "where": "на консоли", "steps": ["Настройки → «Управление учётной записью»", "«Подписки»", "«Отключить автоматическое продление»"], "note": "Отключай автопродление, иначе спишут за следующий период."},
    "gamepass": {"name": "Xbox Game Pass", "emoji": "🟩", "where": "только сайт", "steps": ["Открой account.microsoft.com/services", "Найди Game Pass", "«Отключить периодическое списание»"], "note": "Игры перестанут запускаться после окончания срока."},
    "vkplay": {"name": "VK Play", "emoji": "🕹️", "where": "сайт или приложение", "steps": ["Открой vkplay.ru → профиль", "Раздел «Подписка»", "«Отменить» → подтверди"], "note": "Купленные игры остаются, подписка — нет."},
    "geforce": {"name": "GeForce Now", "emoji": "🖥️", "where": "только сайт", "steps": ["Открой geforce.com/account", "Раздел «Membership»", "«Cancel» → подтверди"], "note": "Доступ закроется в конце оплаченного периода."},
    "tinder": {"name": "Tinder", "emoji": "🔥", "where": "приложение", "steps": ["Открой Tinder → профиль", "«Управление подпиской»", "«Отменить подписку» → подтверди"], "note": "Если оплата через Apple или Google — отменяй в подписках магазина."},
    "mamba": {"name": "Мамба", "emoji": "💬", "where": "сайт или приложение", "steps": ["Открой mamba.ru → профиль", "Раздел «Подписка»", "«Отменить» → подтверди"], "note": "Проверь, что отключил подписку, а не отдельную услугу."},
    "skyeng": {"name": "Skyeng", "emoji": "🗣️", "where": "сайт или приложение", "steps": ["Открой skyeng.ru → личный кабинет", "Раздел «Оплата»", "«Отменить занятия» → подтверди"], "note": "Если куплен пакет уроков — уточни условия возврата."},
    "skillbox": {"name": "Skillbox", "emoji": "🎓", "where": "сайт или приложение", "steps": ["Открой skillbox.ru → личный кабинет", "Раздел «Мои курсы»", "«Отменить подписку» → подтверди"], "note": "Доступ к курсу может остаться до конца оплаченного срока."},
    "puzzle": {"name": "Puzzle English", "emoji": "🧠", "where": "сайт или приложение", "steps": ["Открой puzzle-english.com → профиль", "Раздел «Подписка»", "«Отменить» → подтверди"], "note": "Проверь, что отключил автопродление."},
    "telegram": {"name": "Telegram Premium", "emoji": "✈️", "where": "в Telegram", "steps": ["Настройки → Telegram Premium", "«Отключить Premium»", "Подтверди отмену"], "note": "Если оплата через Apple — отменяй в подписках Apple ID."},
    "3zaem": {"name": "3zaem", "emoji": "💸", "where": "сайт", "steps": ["Открой 3zaem.ru → личный кабинет", "Раздел «Подписки»", "«Отменить подписку» → подтверди по SMS"], "note": "Проверь через месяц, что списаний больше нет."},
    "apple": {"name": "Apple (подписки)", "emoji": "🍎", "where": "iPhone / iPad", "steps": ["Настройки → твоё имя (Apple ID)", "«Подписки»", "Выбери подписку → «Отменить подписку»"], "note": "Здесь отменяются все подписки, оплаченные через Apple ID."},
    "nordvpn": {"name": "NordVPN", "emoji": "🔐", "where": "только сайт", "steps": ["Открой my.nordaccount.com и войди", "Раздел «Billing» → «Subscriptions»", "Отключи автопродление («Cancel auto-renewal»)"], "note": "Доступ остаётся до конца оплаченного срока. Если оплата через Apple или Google, отменяй там."},
    "expressvpn": {"name": "ExpressVPN", "emoji": "🔐", "where": "только сайт", "steps": ["Открой expressvpn.com и войди в аккаунт", "Раздел «Подписка» («Subscriptions»)", "Отключи автопродление и подтверди"], "note": "Доступ остаётся до конца оплаченного срока."},
    "surfshark": {"name": "Surfshark", "emoji": "🦈", "where": "только сайт", "steps": ["Открой my.surfshark.com и войди", "Раздел «Подписка» («Subscription»)", "«Отменить» → подтверди"], "note": "Если оплата через магазин приложений, отменяй в подписках Apple ID или Google Play."},
    "protonvpn": {"name": "Proton (VPN, почта)", "emoji": "🟪", "where": "только сайт", "steps": ["Открой account.proton.me и войди", "Раздел «Подписка» или «Dashboard»", "«Отменить подписку» → подтверди"], "note": "Платный тариф работает до конца оплаченного периода."},
    "claude": {"name": "Claude Pro / Max", "emoji": "🧡", "where": "только сайт", "steps": ["Открой claude.ai → профиль → «Settings»", "Раздел «Billing»", "«Cancel plan» → подтверди"], "note": "Если оплата через Apple или Google, отменяй в их подписках."},
    "gemini": {"name": "Google AI Pro (Gemini)", "emoji": "✨", "where": "сайт или приложение", "steps": ["Открой one.google.com", "Раздел «Настройки»", "«Отменить подписку» → подтверди"], "note": "Часто идёт в одном плане с Google One."},
    "copilot": {"name": "GitHub Copilot", "emoji": "🐙", "where": "только сайт", "steps": ["Открой github.com/settings/billing", "Найди Copilot в подписках", "«Cancel» → подтверди"], "note": "Доступ сохранится до конца оплаченного цикла."},
    "jetbrains": {"name": "JetBrains", "emoji": "🧰", "where": "только сайт", "steps": ["Открой account.jetbrains.com → Subscriptions", "Выбери подписку", "Отключи автопродление"], "note": "Купленная версия остаётся рабочей по правилам лицензии, уточни условия на сайте."},
    "cursor": {"name": "Cursor", "emoji": "🖱️", "where": "только сайт", "steps": ["Открой cursor.com → Dashboard", "Раздел «Billing»", "«Manage subscription» → отменить"], "note": "Проверь дату окончания оплаченного периода."},
    "grammarly": {"name": "Grammarly", "emoji": "✍️", "where": "только сайт", "steps": ["Открой grammarly.com/account", "Раздел «Subscription»", "«Cancel subscription» → подтверди"], "note": "Бесплатная версия останется."},
    "linkedin": {"name": "LinkedIn Premium", "emoji": "💼", "where": "сайт или приложение", "steps": ["Открой linkedin.com → «Я» → «Premium»", "«Управление подпиской»", "«Отменить подписку» → подтверди"], "note": "Если оплата через Apple или Google, отменяй там."},
    "duolingo": {"name": "Duolingo Super", "emoji": "🦉", "where": "сайт или магазин приложений", "steps": ["Открой duolingo.com → настройки → «Super»", "«Управление подпиской»", "Отключи продление"], "note": "Если оплата через Apple или Google, отменяй в магазине приложений."},
    "coursera": {"name": "Coursera", "emoji": "🎓", "where": "только сайт", "steps": ["Открой coursera.org → профиль → «Settings»", "Раздел «Subscriptions»", "«Cancel subscription» → подтверди"], "note": "Проверь, что отменил подписку, а не отдельный курс."},
    "primevideo": {"name": "Amazon Prime", "emoji": "📦", "where": "только сайт", "steps": ["Открой amazon.com → «Account»", "Раздел «Prime»", "«End membership» → подтверди"], "note": "Возврат возможен, если подписка почти не использовалась (правила Amazon)."},
    "twitch": {"name": "Twitch", "emoji": "🟣", "where": "только сайт", "steps": ["Открой twitch.tv → профиль → «Subscriptions»", "Выбери канал", "«Не продлевать» → подтверди"], "note": "Подписка действует до конца оплаченного периода."},
    "patreon": {"name": "Patreon", "emoji": "🎗️", "where": "сайт или приложение", "steps": ["Открой patreon.com → «Memberships»", "Выбери автора → «Edit»", "«Cancel membership» → подтверди"], "note": "Доступ к постам сохранится до конца оплаченного месяца."},
    "boosty": {"name": "Boosty", "emoji": "🚀", "where": "сайт или приложение", "steps": ["Открой boosty.to → профиль", "Раздел «Подписки»", "Выбери автора → отключи подписку"], "note": "Проверь, что отключено продление."},
    "discord": {"name": "Discord Nitro", "emoji": "💬", "where": "сайт или приложение", "steps": ["Открой Discord → «Настройки пользователя»", "Раздел «Подписки»", "«Отменить Nitro» → подтверди"], "note": "Если оплата через Apple или Google, отменяй в их подписках."},
    "google": {"name": "Google Play (подписки)", "emoji": "▶️", "where": "Android", "steps": ["Play Маркет → иконка профиля", "«Платежи и подписки» → «Подписки»", "Выбери подписку → «Отменить подписку»"], "note": "Здесь отменяются все подписки, оплаченные через Google Play."},
}

DOMAINS = {
    "yandex": "yandex.ru", "kinopoisk": "kinopoisk.ru", "ivi": "ivi.ru", "wink": "wink.ru",
    "okko": "okko.tv", "moretv": "more.tv", "start": "start.ru", "premier": "premier.one",
    "kion": "kion.ru", "amediateka": "amediateka.ru", "viju": "viju.ru", "megogo": "megogo.net",
    "smotrim": "smotrim.ru", "tricolor": "tricolor.tv", "netflix": "netflix.com",
    "spotify": "spotify.com", "vk": "vk.com", "zvuk": "zvuk.com", "mtsmusic": "music.mts.ru",
    "ytpremium": "youtube.com", "yandex360": "360.yandex.ru", "cloudmail": "cloud.mail.ru",
    "icloud": "icloud.com", "googleone": "one.google.com", "dropbox": "dropbox.com",
    "onedrive": "onedrive.live.com", "chatgpt": "chatgpt.com", "midjourney": "midjourney.com",
    "notion": "notion.so", "canva": "canva.com", "figma": "figma.com", "ms365": "microsoft.com",
    "adobe": "adobe.com", "kaspersky": "kaspersky.ru", "perplexity": "perplexity.ai",
    "zoom": "zoom.us", "ozon": "ozon.ru", "wb": "wildberries.ru",
    "yammarket": "market.yandex.ru", "samokat": "samokat.ru", "kuper": "kuper.ru",
    "sber": "sberbank.ru", "tbank": "tbank.ru", "alfa": "alfabank.ru", "vtb": "vtb.ru",
    "gazprom": "gazprombonus.ru", "mtspremium": "mts.ru", "beeline": "beeline.ru",
    "litres": "litres.ru", "mybook": "mybook.ru", "bookmate": "bookmate.com",
    "storytel": "storytel.com", "psplus": "playstation.com", "gamepass": "xbox.com",
    "vkplay": "vkplay.ru", "geforce": "geforce.com", "tinder": "tinder.com",
    "mamba": "mamba.ru", "skyeng": "skyeng.ru", "skillbox": "skillbox.ru",
    "puzzle": "puzzle-english.com", "telegram": "telegram.org", "3zaem": "3zaem.ru",
    "apple": "apple.com", "google": "play.google.com",
    "nordvpn": "nordvpn.com", "expressvpn": "expressvpn.com", "surfshark": "surfshark.com",
    "protonvpn": "proton.me", "claude": "claude.ai", "gemini": "gemini.google.com",
    "copilot": "github.com", "jetbrains": "jetbrains.com", "cursor": "cursor.com",
    "grammarly": "grammarly.com", "linkedin": "linkedin.com", "duolingo": "duolingo.com",
    "coursera": "coursera.org", "primevideo": "primevideo.com", "twitch": "twitch.tv",
    "patreon": "patreon.com", "boosty": "boosty.to", "discord": "discord.com",
}

EXTRA_ALIASES = {
    "yandex": ["яндекс плюс", "yandex plus", "yandexplus", "плюс подписка"],
    "kinopoisk": ["кинопоиск", "kinopoisk"],
    "ivi": ["иви", "ivi.ru"],
    "okko": ["окко", "okko.tv"],
    "wink": ["винк", "wink", "ростелеком тв"],
    "sber": ["сберпрайм", "sberprime", "сбер прайм"],
    "tbank": ["т-банк pro", "tinkoff pro", "тинькофф pro", "тбанк pro", "t-bank pro"],
    "vk": ["vk музыка", "вк музыка", "vk music"],
    "zvuk": ["звук", "zvuk.com"],
    "mtsmusic": ["мтс музыка", "music.mts"],
    "ytpremium": ["youtube premium", "ютуб премиум", "youtube"],
    "apple": ["apple.com/bill", "itunes", "apple music", "apple tv"],
    "google": ["google play", "googleplay", "гугл плей"],
    "chatgpt": ["openai", "chatgpt", "чатгпт"],
    "telegram": ["telegram premium", "телеграм премиум", "tg premium"],
    "ozon": ["ozon premium", "озон premium", "озон премиум"],
    "wb": ["wb клуб", "wildberries", "вайлдберриз", "вб клуб"],
    "litres": ["литрес", "litres"],
    "yandex360": ["яндекс 360", "yandex 360", "яндекс диск"],
    "cloudmail": ["облако mail", "cloud.mail", "мейл облако"],
    "icloud": ["icloud", "айклауд"],
    "3zaem": ["3zaem", "займ 3"],
    "yammarket": ["маркет плюс", "market.yandex"],
    "mtspremium": ["мтс premium", "мтс премиум"],
    "beeline": ["билайн premium", "билайн премиум"],
    "psplus": ["playstation plus", "ps plus", "пс плюс"],
    "gamepass": ["game pass", "xbox game"],
    "geforce": ["geforce now", "geforcenow"],
    "skyeng": ["skyeng", "скайенг"],
    "puzzle": ["puzzle english", "пазл инглиш"],
    "nordvpn": ["nord vpn", "nordsec"],
    "claude": ["anthropic", "claude.ai"],
    "copilot": ["github copilot"],
    "primevideo": ["amazon prime", "prime video"],
    "discord": ["discord nitro"],
    "boosty": ["бусти"],
    "duolingo": ["дуолинго"],
    "protonvpn": ["proton"],
}


CATS = {}
for _cat, _keys in {
    "Видео": "yandex kinopoisk ivi wink okko moretv start premier kion amediateka viju megogo smotrim tricolor netflix ytpremium primevideo twitch",
    "Музыка": "spotify vk zvuk mtsmusic",
    "Облако": "icloud googleone dropbox onedrive yandex360 cloudmail",
    "Софт и ИИ": "chatgpt claude gemini cursor copilot jetbrains midjourney perplexity notion canva figma ms365 adobe kaspersky zoom grammarly",
    "VPN": "nordvpn expressvpn surfshark protonvpn",
    "Магазины": "ozon wb yammarket samokat kuper",
    "Банки и связь": "sber tbank alfa vtb gazprom mtspremium beeline",
    "Книги": "litres mybook bookmate storytel",
    "Игры": "psplus gamepass vkplay geforce discord",
    "Учёба": "skyeng skillbox puzzle duolingo coursera",
    "Другое": "telegram tinder mamba 3zaem apple google linkedin patreon boosty",
}.items():
    for _k in _keys.split():
        CATS[_k] = _cat

# порядок = порядок показа в блоке «Популярные»
POPULAR = ["yandex", "kinopoisk", "ivi", "okko", "wink", "spotify", "ytpremium", "sber", "tbank",
           "telegram", "chatgpt", "icloud", "apple", "google", "ozon", "wb", "vk", "netflix"]


def services_payload():
    out = {}
    for k, d in SERVICES.items():
        item = dict(d)
        item["domain"] = DOMAINS.get(k, "")
        item["cat"] = CATS.get(k, "Другое")
        item["pop"] = POPULAR.index(k) + 1 if k in POPULAR else 0
        out[k] = item
    return out


WELCOME = (
    "🟣 <b>SubOff</b> — подписки под контролем\n\n"
    "Сколько уходит в месяц, когда следующее списание и как отменить любую подписку за минуту.\n\n"
    "Внутри: каталог сервисов, сканер выписки, пробные периоды, календарь списаний.\n\n"
    "За 3 дня до списания напишу сюда."
)

# ==================== СКАНЕР ====================

CUR = r"(?:₽|руб(?:\.|лей|ля)?|rub|rur|р\.)"
AMOUNT_CUR_RE = re.compile(r"(\d{1,3}(?:[ \u00a0]\d{3})+|\d{1,7})(?:[.,](\d{1,2}))?\s*" + CUR, re.I)
PLAIN_NUM_RE = re.compile(r"(\d{2,6})(?:[.,]\d{2})?")
DATE_RE = re.compile(r"\b(\d{1,2})[./](\d{1,2})(?:[./](\d{2,4}))?\b")
DATE_WORD_RE = re.compile(r"\b(\d{1,2})\s+(янв|фев|мар|апр|ма[йя]|июн|июл|авг|сен|окт|ноя|дек)\w*\s*(\d{4})?", re.I)
MONTHS = {"янв": 1, "фев": 2, "мар": 3, "апр": 4, "май": 5, "мая": 5, "июн": 6,
          "июл": 7, "авг": 8, "сен": 9, "окт": 10, "ноя": 11, "дек": 12}


def norm_text(s):
    s = str(s or "").lower().replace("ё", "е")
    s = s.replace("\u00a0", " ").replace("\u2009", " ").replace("\t", " ")
    return re.sub(r"[ ]{2,}", " ", s)


def build_matchers():
    out = []
    for k, d in SERVICES.items():
        al = {d["name"].lower(), k}
        for e in EXTRA_ALIASES.get(k, []):
            al.add(e)
        for a in al:
            a = a.strip()
            if len(a) >= 3:
                out.append((k, a))
    out.sort(key=lambda x: len(x[1]), reverse=True)
    return out


MATCHERS = build_matchers()


def find_amount(line):
    m = AMOUNT_CUR_RE.search(line)
    if m:
        try:
            return int(m.group(1).replace(" ", "").replace("\u00a0", ""))
        except Exception:
            pass
    for m in PLAIN_NUM_RE.finditer(line):
        v = int(m.group(1))
        if 20 <= v <= 100000:
            return v
    return 0


def find_date(line):
    m = DATE_RE.search(line)
    if m:
        try:
            dd = int(m.group(1))
            mm = int(m.group(2))
            yy = m.group(3)
            year = date.today().year
            if yy:
                year = int(yy)
                if year < 100:
                    year += 2000
            if 1 <= dd <= 31 and 1 <= mm <= 12:
                return date(year, mm, dd)
        except Exception:
            pass
    m = DATE_WORD_RE.search(line)
    if m:
        try:
            dd = int(m.group(1))
            mm = MONTHS.get(m.group(2)[:3])
            yy = m.group(3)
            year = int(yy) if yy else date.today().year
            if mm and 1 <= dd <= 31:
                return date(year, mm, dd)
        except Exception:
            pass
    return None


def next_month(d):
    m, y = d.month + 1, d.year
    if m > 12:
        m, y = 1, y + 1
    day = min(d.day, calendar.monthrange(y, m)[1])
    return date(y, m, day)


SCAN_MAX_LINES = 400
SCAN_MAX_LINE_LEN = 300


def scan_text(raw):
    text = norm_text(raw)
    found = {}
    for line in text.split("\n")[:SCAN_MAX_LINES]:
        line = line.strip()[:SCAN_MAX_LINE_LEN]
        if not line or len(line) < 3:
            continue
        for key, alias in MATCHERS:
            pat = re.escape(alias)
            if re.search(pat, line):
                rec = found.setdefault(key, {"prices": [], "dates": []})
                p = find_amount(line)
                if p:
                    rec["prices"].append(p)
                d = find_date(line)
                if d:
                    rec["dates"].append(d)
                break

    out = []
    today = date.today()
    for key, rec in found.items():
        d = SERVICES.get(key)
        if not d:
            continue
        prices = rec["prices"]
        price = max(set(prices), key=prices.count) if prices else 0
        dates = sorted(rec["dates"])
        if dates:
            nxt = next_month(dates[-1])
            while nxt < today:
                nxt = next_month(nxt)
        else:
            nxt = today + timedelta(days=30)
        out.append({
            "key": key, "name": d["name"], "emoji": d["emoji"],
            "price": price, "period": "month", "next": nxt.isoformat(),
            "domain": DOMAINS.get(key, ""), "hits": len(prices),
        })
    out.sort(key=lambda x: (-x["price"], x["name"]))
    return out


async def ocr_image(data: bytes) -> str:
    key = os.environ.get("OCR_API_KEY", "helloworld").strip() or "helloworld"
    try:
        form = aiohttp.FormData()
        form.add_field("apikey", key)
        form.add_field("language", "rus")
        form.add_field("OCREngine", "2")
        form.add_field("scale", "true")
        form.add_field("isTable", "true")
        form.add_field("file", data, filename="scan.jpg", content_type="image/jpeg")
        timeout = aiohttp.ClientTimeout(total=35)
        async with aiohttp.ClientSession(timeout=timeout) as sess:
            async with sess.post("https://api.ocr.space/parse/image", data=form) as r:
                j = await r.json(content_type=None)
        if j.get("IsErroredOnProcessing"):
            log.warning("OCR error: %s", j.get("ErrorMessage"))
            return ""
        parts = j.get("ParsedResults") or []
        return "\n".join(p.get("ParsedText", "") for p in parts)
    except Exception as e:
        log.warning("OCR failed: %s", e)
        return ""


def fmt_short(d):
    try:
        return d.strftime("%d.%m.%Y")
    except Exception:
        return str(d)


def scan_reply(found):
    if not found:
        return (
            "🔍 Подписок не нашёл.\n\n"
            "Пришли выписку за месяц целиком или вставь текст из СМС — "
            "в нём должно быть название сервиса и сумма."
        )
    total = sum(f["price"] for f in found)
    lines = []
    for f in found:
        p = f"{f['price']} ₽" if f["price"] else "сумма не распознана"
        lines.append(f"• {f['emoji']} {f['name']} — {p} · {fmt_short(date.fromisoformat(f['next']))}")
    head = f"🔍 Нашёл <b>{len(found)}</b>"
    if total:
        head += f" на <b>{total} ₽/мес</b> ({total * 12} ₽/год)"
    return head + ":\n\n" + "\n".join(lines) + "\n\nОткрой приложение → «Сканер» → добавь в «Мои»."

# ==================== ХРАНИЛИЩЕ ====================


def dsn_clean(url):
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
        dsn=url, ssl="require" if need_ssl else None,
        min_size=1, max_size=5, statement_cache_size=0, command_timeout=15,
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
    try:
        await support_init()
    except Exception as e:
        log.warning("support table failed: %s", e)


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
                    "username": r["username"] or "", "items": items or [], "updated": 0,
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
                    int(uid), u.get("username", ""),
                    json.dumps(u.get("items", []), ensure_ascii=False), int(time.time()),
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
        "ok": True, "id": user["id"],
        "username": user.get("username", ""), "first_name": user.get("first_name", ""),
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
    return next_month(d)


def clean_items(raw):
    out = []
    if not isinstance(raw, list):
        return out
    for it in raw[:200]:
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
            "trial": bool(it.get("trial")),
        })
    return out


HTML = r'''<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no,viewport-fit=cover">
<title>SubOff</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<style>
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
:root{--bg:#07050f;--text:#f1eefa;--hint:#9d98b4;--accent:#8b5cff;--line:rgba(255,255,255,.10)}
html,body{margin:0;min-height:100%;background:var(--bg);color:var(--text);font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Inter,sans-serif;overflow-x:hidden}
#bg{position:fixed;inset:0;z-index:0;overflow:hidden;pointer-events:none;background:radial-gradient(1100px 700px at 12% -8%,#2a1262 0%,transparent 60%),radial-gradient(900px 700px at 100% 108%,#3b0f58 0%,transparent 60%),#07050f}
#mesh{position:absolute;left:50%;top:50%;width:170vmax;height:170vmax;margin:-85vmax 0 0 -85vmax;background:conic-gradient(from 0deg at 50% 50%,#7c3aed,#a855f7,#c026d3,#6366f1,#8b5cff,#d946ef,#4c1d95,#7c3aed);opacity:.34;animation:spin 70s linear infinite;will-change:transform}
#bg .blob{position:absolute;border-radius:50%;opacity:.62;animation:drift 30s ease-in-out infinite,pulse 9s ease-in-out infinite;will-change:transform,opacity}
#bg .blob:nth-child(2){width:78vmax;height:78vmax;left:-22%;top:-18%;background:radial-gradient(circle at 50% 50%,#7c3aed 0%,rgba(124,58,237,.5) 38%,transparent 72%)}
#bg .blob:nth-child(3){width:66vmax;height:66vmax;right:-20%;top:-2%;background:radial-gradient(circle at 50% 50%,#c026d3 0%,rgba(192,38,211,.5) 38%,transparent 72%);animation-duration:36s,11s;animation-delay:-8s,-3s}
#bg .blob:nth-child(4){width:60vmax;height:60vmax;left:-12%;bottom:-20%;background:radial-gradient(circle at 50% 50%,#6366f1 0%,rgba(99,102,241,.5) 38%,transparent 72%);animation-duration:33s,8s;animation-delay:-16s,-5s}
#bg .blob:nth-child(5){width:54vmax;height:54vmax;right:-10%;bottom:-14%;background:radial-gradient(circle at 50% 50%,#a855f7 0%,rgba(168,85,247,.5) 38%,transparent 72%);animation-duration:40s,13s;animation-delay:-22s,-7s}
@keyframes spin{from{transform:rotate(0)}to{transform:rotate(360deg)}}
@keyframes pulse{0%,100%{opacity:.35}50%{opacity:.8}}
@keyframes drift{0%,100%{transform:translate3d(0,0,0) scale(1)}50%{transform:translate3d(7%,-8%,0) scale(1.15)}}
#veil{position:fixed;inset:0;z-index:1;pointer-events:none;background:linear-gradient(180deg,rgba(7,5,15,.20) 0%,rgba(7,5,15,.48) 42%,rgba(7,5,15,.78) 100%)}
.glass{background:linear-gradient(160deg,rgba(255,255,255,.11),rgba(255,255,255,.035));border:1px solid var(--line);backdrop-filter:blur(20px) saturate(150%);-webkit-backdrop-filter:blur(20px) saturate(150%);box-shadow:0 10px 34px rgba(0,0,0,.38),inset 0 1px 0 rgba(255,255,255,.14)}
main{position:relative;z-index:2;padding-bottom:112px}
#err{display:none;margin:10px 16px 0;padding:10px 12px;border-radius:14px;background:rgba(255,80,80,.14);border:1px solid rgba(255,120,120,.3);color:#ffc2c2;font-size:12.5px;line-height:1.4}
header{padding:20px 18px 10px}
.kicker{font-size:12px;letter-spacing:2.4px;text-transform:uppercase;color:var(--hint);margin-bottom:8px}
h1{margin:0 0 6px;font-size:30px;line-height:1.1;letter-spacing:-1px;font-weight:700;background:linear-gradient(120deg,#fff 20%,#d9ccff 55%,#f0b8ff 85%,#b6c9ff 100%);-webkit-background-clip:text;background-clip:text;-webkit-text-fill-color:transparent}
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
.logo{position:relative;width:42px;height:42px;flex:0 0 auto;display:flex;align-items:center;justify-content:center;border-radius:50%;background:rgba(255,255,255,.06);border:1px solid rgba(255,255,255,.26);box-shadow:inset 0 1px 0 rgba(255,255,255,.3);overflow:hidden}
.logo .emoji{font-size:21px}
.logo img{position:absolute;inset:0;width:100%;height:100%;object-fit:contain;padding:8px;background:transparent;border-radius:50%;filter:drop-shadow(0 0 1px rgba(255,255,255,.55)) drop-shadow(0 1px 3px rgba(0,0,0,.35))}
.logo.ok .emoji{visibility:hidden}
.logo.big{width:54px;height:54px}
.logo.big .emoji{font-size:27px}
.logo.big img{padding:9px}
.txt{display:flex;flex-direction:column;gap:3px;flex:1;min-width:0}
.txt b{font-size:15.5px;font-weight:600;letter-spacing:-.2px}
.txt small{font-size:12px;color:var(--hint);line-height:1.35}
.chev{color:var(--hint);font-size:20px;opacity:.7}
.chips{display:flex;gap:8px;overflow-x:auto;padding:4px 16px 14px;margin:0 -16px;scrollbar-width:none;-webkit-overflow-scrolling:touch}
.chips::-webkit-scrollbar{display:none}
.chip{flex:0 0 auto;border:1px solid rgba(255,255,255,.2);background:linear-gradient(160deg,rgba(255,255,255,.14),rgba(255,255,255,.04));backdrop-filter:blur(10px);-webkit-backdrop-filter:blur(10px);color:var(--hint);border-radius:999px;padding:8px 14px;font:600 13px -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;cursor:pointer;transition:all .2s}
.chip.on{color:#fff;border-color:transparent;background:linear-gradient(120deg,#8b5cff,#c026d3);box-shadow:0 6px 18px rgba(124,58,237,.4)}
.tiles{display:grid;grid-template-columns:repeat(auto-fill,minmax(78px,1fr));gap:8px}
.tiles .empty{grid-column:1/-1}
.tile{position:relative;overflow:hidden;display:flex;flex-direction:column;align-items:center;justify-content:flex-start;gap:7px;padding:11px 4px 9px;min-height:82px;border-radius:20px;color:var(--text);font:inherit;text-align:center;cursor:pointer;transition:transform .15s ease;animation:pop .45s cubic-bezier(.2,.9,.25,1.1) both;background:linear-gradient(165deg,rgba(255,255,255,.14),rgba(255,255,255,.04) 60%);border:1px solid rgba(255,255,255,.12);box-shadow:0 8px 20px rgba(0,0,0,.28),inset 0 1px 0 rgba(255,255,255,.2)}
.tile::before{content:"";position:absolute;left:-20%;right:-20%;top:-50%;height:90%;background:radial-gradient(closest-side,rgba(168,130,255,.34),transparent);pointer-events:none}
.tile:active{transform:scale(.94)}
.tile .logo{width:40px;height:40px;background:rgba(255,255,255,.06);border:1px solid rgba(255,255,255,.26);box-shadow:inset 0 1px 0 rgba(255,255,255,.35),0 3px 10px rgba(10,4,40,.35);overflow:visible}
.tile .logo img{background:transparent;padding:6px;image-rendering:auto;filter:drop-shadow(0 0 1px rgba(255,255,255,.6)) drop-shadow(0 1px 3px rgba(0,0,0,.35))}
.tile .logo.small img{padding:10px}
.tile .logo .emoji{font-size:20px}
.tname{position:relative;font-size:10.5px;font-weight:600;line-height:1.15;letter-spacing:-.1px;max-width:100%;padding:0;overflow:hidden;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow-wrap:break-word}
@keyframes pop{from{opacity:0;transform:translateY(10px) scale(.94)}to{opacity:1;transform:none}}
.tile:nth-child(4n+2){animation-delay:.03s}.tile:nth-child(4n+3){animation-delay:.06s}.tile:nth-child(4n){animation-delay:.09s}
.ghost{width:100%;padding:13px;margin-top:10px;border-radius:18px;border:1px solid rgba(255,255,255,.26);background:linear-gradient(160deg,rgba(255,255,255,.16),rgba(255,255,255,.05));backdrop-filter:blur(14px) saturate(160%);-webkit-backdrop-filter:blur(14px) saturate(160%);box-shadow:inset 0 1px 0 rgba(255,255,255,.4);color:var(--text);font:600 14px inherit;cursor:pointer}
.ghost:active{transform:scale(.98)}
.fine{font-size:11.5px;color:var(--hint);line-height:1.45;margin:12px 2px 0}
h1.big{font-size:38px;line-height:1.08;letter-spacing:-1.4px;margin:0 0 20px}
header.hero-h{padding-top:30px}
.sec{font-size:11px;letter-spacing:1.6px;text-transform:uppercase;color:var(--hint);font-weight:700;margin:24px 4px 10px}
.pills{display:flex;flex-wrap:wrap;gap:8px}
.pill{padding:10px 16px;border-radius:999px;border:1px solid rgba(255,255,255,.2);background:linear-gradient(160deg,rgba(255,255,255,.17),rgba(255,255,255,.05));backdrop-filter:blur(10px);-webkit-backdrop-filter:blur(10px);box-shadow:inset 0 1px 0 rgba(255,255,255,.25);color:var(--text);font:600 14px -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;cursor:pointer;transition:transform .12s}
.pill:active{transform:scale(.95)}
.steps{display:flex;gap:10px;padding:16px;border-radius:26px}
.steps div{flex:1;font-size:13px;line-height:1.35}
.steps span{display:flex;align-items:center;justify-content:center;width:26px;height:26px;border-radius:9px;background:rgba(139,92,255,.25);border:1px solid rgba(139,92,255,.4);color:#d9ccff;font-weight:700;font-size:12px;margin-bottom:8px}
.grp{border-radius:26px;overflow:hidden}
.lrow{display:flex;align-items:center;gap:12px;width:100%;padding:15px 18px;border:0;border-bottom:1px solid rgba(255,255,255,.08);background:none;color:var(--text);font:inherit;text-align:left;cursor:pointer}
.lrow:last-child{border-bottom:0}
.lrow:active{background:rgba(255,255,255,.07)}
.lrow b{flex:1;font-size:16px;font-weight:600;letter-spacing:-.2px}
.lrow small{font-size:12.5px;color:var(--hint)}
.lrow i{font-style:normal;color:var(--hint);font-size:20px;opacity:.7}
.lrow .txt{flex:1;min-width:0}.lrow .txt b{display:block}.lrow .txt small{display:block;margin-top:2px}
.lrow .dot{width:10px;height:10px;border-radius:50%;flex:0 0 auto}
.lrow .price{font-weight:700;font-variant-numeric:tabular-nums;font-size:15px}
.back{background:none;border:0;color:var(--hint);font:600 15px inherit;padding:14px 4px 0;cursor:pointer}
.hero{padding:22px 20px;border-radius:28px}
.hero small{color:var(--hint);font-size:12px;letter-spacing:.4px;display:block}
.hero .num{font-size:44px;font-weight:700;letter-spacing:-1.8px;line-height:1.05;margin:6px 0 4px}
.hero .bar{height:8px;border-radius:6px;background:rgba(255,255,255,.1);margin-top:14px;overflow:hidden}
.hero .bar i{display:block;height:100%;border-radius:6px;background:linear-gradient(90deg,#8b5cff,#d946ef)}
.hero .near{margin-top:9px}
.faq{border-radius:22px;margin-top:12px;overflow:hidden}
.faq details{border-bottom:1px solid rgba(255,255,255,.08);padding:0 18px}
.faq details:last-child{border-bottom:0}
.faq summary{list-style:none;cursor:pointer;padding:15px 22px 15px 0;font-size:15px;font-weight:600;position:relative}
.faq summary::-webkit-details-marker{display:none}
.faq summary::after{content:"+";position:absolute;right:0;top:50%;transform:translateY(-50%);color:var(--hint);font-size:20px}
.faq details[open] summary::after{content:"–"}
.faq p{margin:0 0 15px;font-size:13.5px;line-height:1.5;color:var(--hint)}
.empty{padding:30px 10px;color:var(--hint);font-size:14px;text-align:center;line-height:1.55}
.totals{display:flex;gap:10px;margin-bottom:16px}
.totals>div{flex:1;border-radius:20px;padding:16px}
.totals small{display:block;font-size:11.5px;color:var(--hint);margin-bottom:6px;letter-spacing:.4px}
.totals b{font-size:22px;letter-spacing:-.7px;font-weight:700}
.row{display:flex;align-items:center;gap:12px;padding:14px 16px;border-radius:20px;margin-bottom:10px}
.mini{padding:9px 13px;border-radius:14px;border:1px solid rgba(255,255,255,.26);background:linear-gradient(160deg,rgba(255,255,255,.18),rgba(255,255,255,.05));backdrop-filter:blur(12px);-webkit-backdrop-filter:blur(12px);box-shadow:inset 0 1px 0 rgba(255,255,255,.4);color:var(--text);font-size:12px;font-weight:600;cursor:pointer;transition:transform .12s}
.mini:active{transform:scale(.94)}
.calrow{display:flex;gap:14px;align-items:center;padding:14px 16px;border-radius:20px;margin-bottom:10px}
.calrow.soon{border-color:rgba(139,92,255,.55);box-shadow:0 0 0 1px rgba(139,92,255,.25),0 10px 34px rgba(80,40,200,.3)}
.calrow .date{display:flex;flex-direction:column;min-width:96px}
.calrow .date b{font-size:13px}
.calrow .date small{font-size:11px;color:var(--hint)}
.card2{border-radius:22px;padding:18px;margin-bottom:12px}
.card2 b{font-size:15px}
.muted{font-size:13px;color:var(--hint);line-height:1.5;margin:8px 0 0}
.badge{display:inline-block;margin-left:8px;padding:3px 9px;border-radius:9px;background:rgba(139,92,255,.22);color:#d9ccff;font-size:10.5px;font-weight:700;letter-spacing:.4px;vertical-align:middle}
.badge.trial{background:rgba(255,209,102,.18);color:#ffd166}
.switch{display:flex;align-items:center;justify-content:space-between;gap:14px;margin-top:14px}
.track{width:52px;height:30px;border-radius:15px;background:rgba(255,255,255,.12);border:1px solid var(--line);position:relative;transition:background .25s;flex:0 0 auto}
.track.on{background:linear-gradient(120deg,#8b5cff,#c026d3)}
.knob{position:absolute;top:3px;left:3px;width:22px;height:22px;border-radius:50%;background:#fff;transition:transform .25s cubic-bezier(.3,.9,.2,1);box-shadow:0 2px 6px rgba(0,0,0,.35)}
.track.on .knob{transform:translateX(22px)}
.tabs{position:fixed;left:12px;right:12px;bottom:calc(10px + env(safe-area-inset-bottom));display:flex;padding:7px;border-radius:30px;z-index:7;overflow:hidden;background:linear-gradient(160deg,rgba(255,255,255,.20),rgba(255,255,255,.05));border:1px solid rgba(255,255,255,.30);backdrop-filter:blur(28px) saturate(190%) brightness(1.08);-webkit-backdrop-filter:blur(28px) saturate(190%) brightness(1.08);box-shadow:0 18px 44px rgba(0,0,0,.5),inset 0 1px 0 rgba(255,255,255,.55),inset 0 -1px 0 rgba(255,255,255,.1),inset 0 0 24px rgba(255,255,255,.07)}
.tabs::before{content:"";position:absolute;left:0;right:0;top:0;height:55%;background:linear-gradient(180deg,rgba(255,255,255,.22),rgba(255,255,255,0));border-radius:30px 30px 60% 60%/30px 30px 24px 24px;pointer-events:none;z-index:0}
#ind{position:absolute;top:7px;bottom:7px;left:7px;width:calc((100% - 14px) / 5);border-radius:26px;background:radial-gradient(130% 150% at 50% 0%,rgba(255,255,255,.34),rgba(255,255,255,.08) 58%,rgba(10,4,40,.14));border:1px solid rgba(255,255,255,.5);box-shadow:inset 5px 0 9px -3px rgba(80,170,255,.85),inset -5px 0 9px -3px rgba(255,90,200,.75),inset 0 4px 9px -3px rgba(130,255,225,.65),inset 0 -4px 9px -3px rgba(190,110,255,.7),0 8px 22px rgba(20,8,60,.45);backdrop-filter:blur(2px) brightness(1.3) saturate(230%);-webkit-backdrop-filter:blur(2px) brightness(1.3) saturate(230%);transition:transform .42s cubic-bezier(.3,1.35,.4,1);z-index:1;cursor:grab}
.tabs{touch-action:none;user-select:none;-webkit-user-select:none}
.tabs.drag #ind{transition:transform .06s linear;cursor:grabbing}
.tab{transition:color .25s,transform .25s}
.tab.under{color:#fff;transform:scale(1.14)}
.tab{flex:1;position:relative;z-index:2;display:flex;flex-direction:column;align-items:center;gap:3px;padding:8px 0;background:none;border:0;color:var(--hint);font:inherit;cursor:pointer}
.tab svg{width:20px;height:20px}
.tab small{font-size:9.5px;font-weight:600;letter-spacing:.1px}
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
li::before{content:counter(s);position:absolute;left:0;top:-1px;width:26px;height:26px;border-radius:9px;display:flex;align-items:center;justify-content:center;font-size:12px;font-weight:700;color:#d9ccff;background:rgba(139,92,255,.18);border:1px solid rgba(139,92,255,.3)}
.note{font-size:12.5px;color:var(--hint);line-height:1.5;margin-bottom:18px;padding:12px 14px;border-radius:14px;background:rgba(255,255,255,.05);border:1px solid var(--line)}
.lbl{display:block;font-size:12px;color:var(--hint);margin:16px 0 8px;letter-spacing:.3px}
.inp{width:100%;padding:14px 16px;border-radius:16px;border:1px solid var(--line);background:rgba(255,255,255,.07);color:var(--text);font-size:15px;outline:none;font-family:inherit;appearance:none;resize:vertical}
.primary{position:relative;overflow:hidden;width:100%;padding:16px;margin-top:16px;border:1px solid rgba(255,255,255,.34);border-radius:20px;background:linear-gradient(135deg,rgba(139,92,255,.78),rgba(192,38,211,.62));backdrop-filter:blur(16px) saturate(170%);-webkit-backdrop-filter:blur(16px) saturate(170%);color:#fff;font-size:15.5px;font-weight:700;cursor:pointer;letter-spacing:.2px;box-shadow:0 12px 30px rgba(124,58,237,.42),inset 0 1px 0 rgba(255,255,255,.55),inset 0 -1px 0 rgba(255,255,255,.12);text-shadow:0 1px 6px rgba(40,10,90,.45);transition:transform .12s}
.primary::before{content:"";position:absolute;left:0;right:0;top:0;height:50%;background:linear-gradient(180deg,rgba(255,255,255,.28),rgba(255,255,255,0));pointer-events:none}
.primary:active{transform:scale(.975)}
@media (prefers-reduced-motion: reduce){#mesh{animation:none}#bg .blob{animation:pulse 16s ease-in-out infinite}.tile{animation:none!important}}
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
    <header class="hero-h">
      <div class="kicker">SubOff</div>
      <h1 class="big">Что будем<br>отменять?</h1>
      <div class="search">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"><circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/></svg>
        <input id="q" placeholder="Яндекс, Spotify, ChatGPT…" autocomplete="off">
      </div>
    </header>
    <div id="home">
      <div class="sec">Часто ищут</div>
      <div class="pills" id="pop-pills"></div>
      <div class="sec">Как это работает</div>
      <div class="glass steps"><div><span>1</span>Находишь сервис</div><div><span>2</span>Идёшь по шагам</div><div><span>3</span>Жмёшь «Отменил»</div></div>
      <div class="sec">Всё по темам</div>
      <div class="pills" id="cat-pills"></div>
    </div>
    <div id="results" style="display:none">
      <button class="back" id="back-home">‹ Назад</button>
      <div class="sec" id="res-title" style="margin-top:6px"></div>
      <div id="cat-list" class="grp glass"></div>
    </div>
  </section>

  <section class="screen" id="screen-mine">
    <header>
      <div class="kicker">SubOff</div>
      <h1>Мои подписки</h1>
      <p class="sub">Сколько уходит и когда спишут</p>
    </header>
    <div id="mine-list"></div>
  </section>

  <section class="screen" id="screen-scan">
    <header>
      <div class="kicker">SubOff</div>
      <h1>Сканер</h1>
      <p class="sub">Вставь текст из СМС или выписки банка — найду подписки</p>
    </header>
    <textarea id="scan-in" class="inp" rows="7" placeholder="12.12 ЯНДЕКС ПЛЮС 399,00 ₽&#10;10.12 SPOTIFY 199,00 ₽&#10;08.12 OZON PREMIUM 199 ₽"></textarea>
    <button class="primary" id="scan-go">Разобрать</button>
    <div id="scan-out" class="list" style="margin-top:16px"></div>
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
  <button class="tab" data-tab="scan">
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M4 8V5.5A1.5 1.5 0 015.5 4H8M16 4h2.5A1.5 1.5 0 0120 5.5V8M20 16v2.5a1.5 1.5 0 01-1.5 1.5H16M8 20H5.5A1.5 1.5 0 014 18.5V16"/><path d="M8 12h8"/></svg>
    <small>Сканер</small>
  </button>
  <button class="tab" data-tab="cal">
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="5" width="18" height="16" rx="3.5"/><path d="M8 3v4M16 3v4M3 11h18"/></svg>
    <small>Кален.</small>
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
  function toast(msg){
    try { if (tg && tg.showAlert) { tg.showAlert(msg); return; } } catch(e){}
    try { alert(msg); } catch(e){}
  }

  function pad(n){ return (n < 10 ? "0" : "") + n; }
  function iso(d){ return d.getFullYear() + "-" + pad(d.getMonth()+1) + "-" + pad(d.getDate()); }
  function addDays(n){ var d = new Date(); d.setDate(d.getDate() + n); return iso(d); }
  function parseDate(v){ var a = String(v).split("-").map(Number); return new Date(a[0], (a[1]||1)-1, a[2]||1); }
  function daysLeft(v){ var t = new Date(); t.setHours(0,0,0,0); return Math.round((parseDate(v) - t) / 86400000); }
  function fmtDate(v){ try { return parseDate(v).toLocaleDateString("ru-RU", { day:"numeric", month:"long" }); } catch(e){ return v; } }
  function fmt(n){ return (Number(n)||0).toLocaleString("ru-RU") + " ₽"; }
  function monthly(it){ return it.period === "year" ? Math.round(it.price / 12) : it.price; }

  // Настоящий логотип показываем вместо эмодзи (не поверх). Источники по очереди:
  // gstatic 256 px -> apple-touch-icon сайта -> DuckDuckGo -> эмодзи. Если пришла маленькая картинка (<64 px),
  // пробуем найти получше, а если лучше нет, оставляем маленькую (она показывается уменьшенной).
  function takeNext(img){
    var rest = img.getAttribute("data-f");
    if (!rest) return false;
    var parts = rest.split("|"), nx = parts.shift();
    img.setAttribute("data-f", parts.join("|"));
    img.src = nx;
    return true;
  }
  window.__il = function(img){
    var w = img.naturalWidth || 0;
    if (w < 64) {
      if (!img.getAttribute("data-keep")) img.setAttribute("data-keep", img.src);
      if (takeNext(img)) return;
      img.parentNode.classList.add("small");
    }
    img.parentNode.classList.add("ok");
  };
  window.__ie = function(img){
    if (takeNext(img)) return;
    var keep = img.getAttribute("data-keep");
    if (keep && img.src !== keep) { img.src = keep; return; }
    img.remove();
  };
  function attr(v){ return String(v).replace(/&/g, "&amp;").replace(/"/g, "&quot;"); }
  function logo(d, big){
    d = d || {};
    var cls = "logo" + (big ? " big" : "");
    var em = '<span class="emoji">' + (d.emoji || "") + '</span>';
    if (!d.domain) return '<span class="' + cls + '">' + em + '</span>';
    var a = "https://t1.gstatic.com/faviconV2?client=SOCIAL&type=FAVICON&fallback_opts=TYPE,SIZE,URL&size=256&url=https://" + d.domain;
    var t = "https://" + d.domain + "/apple-touch-icon.png";
    var b = "https://icons.duckduckgo.com/ip3/" + d.domain + ".ico";
    return '<span class="' + cls + '">' + em +
      '<img src="' + attr(a) + '" data-f="' + attr(t + "|" + b) + '" alt="" loading="lazy" decoding="async" onload="__il(this)" onerror="__ie(this)"></span>';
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

  var CAT_ORDER = ["Видео", "Музыка", "Облако", "Софт и ИИ", "VPN", "Магазины", "Банки и связь", "Книги", "Игры", "Учёба", "Другое"];
  var curCat = "";

  function esc(t){ return String(t == null ? "" : t).replace(/[&<>"]/g, function(c){ return {"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]; }); }
  function bindKeys(box){
    var bs = box.querySelectorAll("[data-k]");
    for (var i = 0; i < bs.length; i++) {
      bs[i].addEventListener("click", function(){ click(700); openService(this.getAttribute("data-k")); });
    }
  }

  function renderChips(){
    var pp = $("pop-pills"), cp = $("cat-pills");
    if (!pp || !cp || pp.childElementCount) return;
    var pop = Object.keys(DATA).filter(function(k){ return DATA[k].pop > 0; })
      .sort(function(a, b){ return DATA[a].pop - DATA[b].pop; }).slice(0, 10);
    pp.innerHTML = pop.map(function(k){ return '<button class="pill" data-k="' + k + '">' + esc(DATA[k].name) + '</button>'; }).join("");
    bindKeys(pp);
    var cats = CAT_ORDER.filter(function(c){ return Object.keys(DATA).some(function(k){ return DATA[k].cat === c; }); });
    cp.innerHTML = cats.map(function(c){ return '<button class="pill" data-c="' + esc(c) + '">' + esc(c) + '</button>'; }).join("") +
      '<button class="pill" data-c="*">Все</button>';
    var bs = cp.querySelectorAll("[data-c]");
    for (var i = 0; i < bs.length; i++) {
      bs[i].addEventListener("click", function(){
        click(500); curCat = this.getAttribute("data-c"); $("q").value = ""; renderCatalog(); window.scrollTo(0, 0);
      });
    }
  }

  function renderCatalog(){
    var term = (($("q").value) || "").trim().toLowerCase();
    var home = $("home"), res = $("results");
    if (!term && !curCat) { home.style.display = ""; res.style.display = "none"; return; }
    home.style.display = "none"; res.style.display = "";
    var keys = Object.keys(DATA).filter(function(k){
      var d = DATA[k];
      if (term) return (d.name || "").toLowerCase().indexOf(term) >= 0 || k.indexOf(term) >= 0;
      if (curCat === "*") return true;
      return d.cat === curCat;
    });
    $("res-title").textContent = term ? "Найдено: " + keys.length : (curCat === "*" ? "Все сервисы" : curCat) + " · " + keys.length;
    var box = $("cat-list");
    if (!keys.length) {
      box.innerHTML = '<div class="empty">' + (Object.keys(DATA).length
        ? "Не нашлось. Напиши боту — добавим инструкцию."
        : "Сервисы не загрузились. Закрой и открой приложение заново.") + "</div>";
      return;
    }
    box.innerHTML = keys.map(function(k){
      var d = DATA[k];
      return '<button class="lrow" data-k="' + k + '"><b>' + esc(d.name) + '</b><small>' + (term ? esc(d.cat || "") : "") + '</small><i>›</i></button>';
    }).join("");
    bindKeys(box);
  }

  function copyText(t){
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        return navigator.clipboard.writeText(t).then(function(){ return true; }).catch(function(){ return fallbackCopy(t); });
      }
    } catch(e){}
    return Promise.resolve(fallbackCopy(t));
  }
  function fallbackCopy(t){
    try {
      var ta = document.createElement("textarea");
      ta.value = t; ta.setAttribute("readonly", ""); ta.style.cssText = "position:fixed;top:-100px;opacity:0";
      document.body.appendChild(ta); ta.select(); ta.setSelectionRange(0, t.length);
      var ok = document.execCommand("copy"); document.body.removeChild(ta); return ok;
    } catch(e){ return false; }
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
      '<button class="primary" id="usebtn">Я пользуюсь — добавить в «Мои»</button>' +
      '<button class="ghost" id="supbtn">Скопировать текст для поддержки</button>' +
      '<button class="ghost" id="oldbtn">Инструкция устарела или не подошла</button>' +
      '<p class="fine">Не получается отменить? Вставь скопированный текст в чат поддержки сервиса. ' +
      'Инструкции составлены по общим правилам сервисов и могут устареть: если кнопки названы иначе, ищи в настройках «Подписка», «Оплата» или «Биллинг».</p>';
    $("usebtn").addEventListener("click", function(){ click(560); openForm(k); });
    $("supbtn").addEventListener("click", function(){
      var txt = "Здравствуйте! Прошу отключить автопродление подписки «" + d.name + "» для моего аккаунта и не списывать оплату за следующий период. " +
        "Если списание уже прошло по ошибке, прошу вернуть деньги. Подтвердите, пожалуйста, отмену. Спасибо.";
      click(480);
      copyText(txt).then(function(ok){ toast(ok ? "Текст скопирован" : "Не удалось скопировать, выдели и скопируй вручную:\n\n" + txt); });
    });
    $("oldbtn").addEventListener("click", function(){ click(480); openSupport("outdated", d.name); });
    showSheet();
  }

  function openSupport(kind, service){
    var titles = { outdated: "Инструкция устарела", missing: "Нужен новый сервис", other: "Написать нам" };
    var hints = {
      outdated: "Что не сходится? Например: «кнопки «Отменить» нет, вместо неё «Управлять»».",
      missing: "Напиши название сервиса и, если знаешь, как в нём отменяют подписку.",
      other: "Вопрос, ошибка или идея — всё сюда."
    };
    var needName = (kind === "missing");
    $("sheet-body").innerHTML =
      '<div class="sheet-head"><div><b>' + titles[kind] + '</b><small>' + (service ? esc(service) : "Ответ придёт в чат с ботом") + '</small></div></div>' +
      (needName ? '<label class="lbl">Сервис</label><input class="inp" id="s-name" maxlength="80" placeholder="Например, Кинопоиск">' : "") +
      '<label class="lbl">' + (kind === "outdated" ? "Что не так" : "Сообщение") + '</label>' +
      '<textarea class="inp" id="s-text" rows="4" maxlength="1000" placeholder="' + esc(hints[kind]) + '"></textarea>' +
      '<button class="primary" id="s-send">Отправить</button>';
    $("s-send").addEventListener("click", function(){
      var btn = this, text = $("s-text").value.trim(), name = needName ? $("s-name").value.trim() : (service || "");
      if (needName && !name) { toast("Напиши название сервиса"); return; }
      if (!needName && kind === "other" && text.length < 3) { toast("Напиши пару слов"); return; }
      if (!tg || !tg.initData) { toast("Открой приложение кнопкой в чате с ботом — иначе не смогу отправить."); return; }
      click(560); btn.disabled = true; btn.textContent = "Отправляю…";
      fetch("/api/support", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ init_data: tg.initData, kind: kind, service: name, text: text }) })
        .then(function(r){ return r.json(); })
        .then(function(r){
          if (r && r.ok) { closeSheet(); toast("Спасибо, получили"); return; }
          btn.disabled = false; btn.textContent = "Отправить";
          var m = { not_configured: "Поддержка временно недоступна, попробуй позже.", rate_limited: "Слишком часто. Попробуй через 10 минут.", save_failed: "Не получилось отправить, попробуй позже." };
          toast(m[r && r.error] || "Не получилось отправить, попробуй позже.");
        })
        .catch(function(){ btn.disabled = false; btn.textContent = "Отправить"; toast("Нет связи. Попробуй позже."); });
    });
    showSheet();
  }

  function openForm(k, preset){
    var d = DATA[k];
    if (!d) return;
    preset = preset || {};
    $("sheet-body").innerHTML =
      '<div class="sheet-head">' + logo(d, true) +
      '<div><b>' + d.name + '</b><small>Сумма и дата</small></div></div>' +
      '<label class="lbl">Сколько платишь, ₽</label>' +
      '<input class="inp" id="f-price" type="number" inputmode="numeric" placeholder="299" value="' + (preset.price || "") + '">' +
      '<label class="lbl">Период</label>' +
      '<select class="inp" id="f-period"><option value="month">в месяц</option><option value="year">в год</option></select>' +
      '<label class="lbl">Тип</label>' +
      '<select class="inp" id="f-kind"><option value="paid">обычная подписка</option><option value="trial">пробный период</option></select>' +
      '<label class="lbl" id="f-datelbl">Дата следующего списания</label>' +
      '<input class="inp" id="f-date" type="date" value="' + (preset.next || addDays(30)) + '">' +
      '<button class="primary" id="savebtn">Сохранить</button>';
    $("f-kind").addEventListener("change", function(){
      $("f-datelbl").textContent = (this.value === "trial")
        ? "Дата окончания пробного периода"
        : "Дата следующего списания";
    });
    $("savebtn").addEventListener("click", function(){
      var price = parseInt($("f-price").value || "0", 10);
      if (!price || price <= 0) { toast("Укажи сумму"); return; }
      click(520);
      state.items.push({
        id: String(Date.now()) + Math.floor(Math.random() * 1000),
        key: k, name: d.name, emoji: d.emoji || "",
        price: price, period: $("f-period").value,
        next: $("f-date").value || addDays(30),
        status: "active", notified: "",
        trial: $("f-kind").value === "trial"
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
    var COLS = ["#ff5a7a","#a855f7","#22c55e","#f59e0b","#38bdf8","#f472b6","#facc15","#34d399"];
    function colOf(n){ var h = 0; n = String(n || ""); for (var q = 0; q < n.length; q++) h = (h * 31 + n.charCodeAt(q)) >>> 0; return COLS[h % COLS.length]; }
    var soon = act.length ? act[0] : null;
    var html = '<div class="glass hero"><small>УХОДИТ В МЕСЯЦ</small><div class="num">' + fmt(m) + '</div>' +
      '<small>' + fmt(y) + ' в год · ' + act.length + ' ' + (act.length === 1 ? "подписка" : "подписок") + '</small>' +
      (soon ? '<div class="bar"><i style="width:' + Math.max(8, Math.min(100, Math.round(100 - Math.max(0, daysLeft(soon.next)) * 100 / 31))) + '%"></i></div>' +
        '<small class="near">Ближайшее: ' + esc(soon.name) + ', ' + (daysLeft(soon.next) <= 0 ? "сегодня" : daysLeft(soon.next) === 1 ? "завтра" : fmtDate(soon.next)) + ', ' + fmt(soon.price) + '</small>' : '') +
      '</div>';
    if (!act.length) {
      html += '<div class="empty">Пока пусто. Открой каталог или сканер — добавь подписку, и посчитаем, сколько уходит.</div>';
    } else {
      html += '<div class="sec">Скоро спишут</div><div class="grp glass">';
      act.forEach(function(i){
        var dl = daysLeft(i.next);
        var tail = dl < 0 ? "просрочено" : (dl === 0 ? "сегодня" : dl === 1 ? "завтра" : fmtDate(i.next));
        var tag = i.trial ? ' <span class="badge trial">ПРОБНЫЙ</span>' : "";
        var sub = i.trial ? "пробный до " + fmtDate(i.next) : tail + (i.period === "year" ? " · раз в год" : "");
        html += '<div class="lrow"><span class="dot" style="background:' + colOf(i.name) + '"></span>' +
          '<div class="txt"><b>' + esc(i.name) + tag + '</b><small>' + sub + '</small></div>' +
          '<span class="price">' + fmt(i.price) + '</span>' +
          '<button class="mini" data-cancel="' + i.id + '">Отменил</button></div>';
      });
      html += '</div>';
    }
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

  function renderScan(found){
    var box = $("scan-out");
    if (!found || !found.length) {
      box.innerHTML = '<div class="empty">Ничего не нашлось. Вставь выписку за месяц целиком или текст из СМС.</div>';
      return;
    }
    var total = 0;
    found.forEach(function(f){ total += (f.price || 0); });
    var head = '<div class="card2 glass" style="margin-bottom:10px"><b>Нашёл ' + found.length + '</b>' +
      '<p class="muted">Всего ' + fmt(total) + ' в месяц, ' + fmt(total * 12) + ' в год. Проверь суммы и добавь нужное.</p></div>';
    box.innerHTML = head + found.map(function(f, idx){
      return '<div class="row glass"><span class="emoji">' + (f.emoji || "") + '</span>' +
        '<div class="txt"><b>' + f.name + '</b><small>' +
        (f.price ? fmt(f.price) : "сумма не распознана") + ' · ' + fmtDate(f.next) +
        '</small></div><button class="mini" data-add="' + idx + '">Добавить</button></div>';
    }).join("");
    var btns = box.querySelectorAll("[data-add]");
    for (var i = 0; i < btns.length; i++) {
      btns[i].addEventListener("click", function(){
        var f = found[parseInt(this.getAttribute("data-add"), 10)];
        if (!f) return;
        click(560);
        if (!f.price) { openForm(f.key, { next: f.next }); return; }
        state.items.push({
          id: String(Date.now()) + Math.floor(Math.random() * 1000),
          key: f.key, name: f.name, emoji: f.emoji || "",
          price: f.price, period: "month", next: f.next,
          status: "active", notified: "", trial: false
        });
        save(); renderAll();
        this.textContent = "Добавлено";
        this.disabled = true;
      });
    }
  }

  function scanGo(){
    var t = ($("scan-in").value || "").trim();
    if (!t) { toast("Вставь текст выписки"); return; }
    click(660);
    $("scan-out").innerHTML = '<div class="empty">Разбираю…</div>';
    fetch("/api/scan", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: t })
    }).then(function(r){ return r.json(); })
      .then(function(d){ renderScan(d.found || []); })
      .catch(function(e){ showErr("сканер: " + e.message); });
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
      var tail = i.trial ? "конец пробного" : (dl < 0 ? "просрочено" : (dl === 0 ? "сегодня" : "через " + dl + " дн."));
      return '<div class="calrow glass' + (soon ? " soon" : "") + '">' +
        '<div class="date"><b>' + fmtDate(i.next) + '</b><small>' + tail + '</small></div>' +
        '<div class="txt"><b>' + esc(i.name) + '</b><small>' + fmt(i.price) + '</small></div></div>';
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

    html += '<h3>Напоминания</h3><div class="card2 glass"><b>Списания и пробные</b>' +
      '<p class="muted">За 3 дня до списания и за день до конца пробного периода — напишу в чат.</p></div>';

    html += '<h3>Поддержка</h3><div class="grp glass">' +
      '<button class="lrow" data-sup="other"><b>Написать нам</b><i>›</i></button>' +
      '<button class="lrow" data-sup="missing"><b>Нужного сервиса нет</b><i>›</i></button></div>' +
      '<div class="faq glass">' +
      '<details><summary>Как отменить подписку?</summary><p>Найди сервис в каталоге и пройди шаги из шторки. Потом нажми «Отменил» в «Мои».</p></details>' +
      '<details><summary>Приложение само отменяет подписки?</summary><p>Нет. Оно показывает шаги и напоминает о списаниях, отменять нужно самому в сервисе или банке.</p></details>' +
      '<details><summary>Шаги не сходятся с тем, что я вижу</summary><p>Сервисы меняют меню. Открой сервис в каталоге и нажми «Инструкция устарела» — я исправлю.</p></details>' +
      '<details><summary>Где хранятся мои подписки?</summary><p>В облаке Telegram и на устройстве. На сервере — только то, что нужно для напоминаний.</p></details>' +
      '</div>';

    html += '<h3>Хранение</h3><div class="card2 glass"><b>' +
      (cloud ? "Облако Telegram" : "Это устройство") + '</b>' +
      '<p class="muted">' + (cloud
        ? "Список лежит в облаке Telegram и синхронизируется между устройствами. На сервере — только то, что нужно для напоминаний: Telegram ID, название сервиса, сумма и дата."
        : "Облако недоступно — список хранится только на этом устройстве.") + '</p></div>';

    $("profile-body").innerHTML = html;

    var sb = document.querySelectorAll("[data-sup]");
    for (var q = 0; q < sb.length; q++) {
      sb[q].addEventListener("click", function(){ click(500); openSupport(this.getAttribute("data-sup"), ""); });
    }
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
    try { renderChips(); renderCatalog(); } catch(e){ showErr("каталог: " + e.message); }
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
    if (ind) ind.style.transform = "translateX(" + (idx * 100) + "%) scale(1,1)";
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
        if (window.__dragged) return;
        click(660);
        switchTab(this.getAttribute("data-tab"));
      });
    }
    moveInd("catalog");
    initLens();
  }

  // Стеклянная «линза» на нижней панели: её можно потянуть пальцем, она отпускается на ближайшую вкладку.
  function initLens(){
    var bar = $("tabs"), ind = $("ind");
    if (!bar || !ind || !window.PointerEvent) return;
    var tabs = bar.querySelectorAll(".tab");
    var startX = 0, pid = null, dragging = false, lastI = -1;
    function geom(){
      var r = bar.getBoundingClientRect(), inner = r.width - 14;
      return { left: r.left + 7, inner: inner, w: inner / tabs.length };
    }
    function idxAt(x){
      var g = geom();
      return Math.max(0, Math.min(tabs.length - 1, Math.floor((x - g.left) / g.w)));
    }
    function mark(i){
      for (var k = 0; k < tabs.length; k++) tabs[k].classList.toggle("under", k === i);
    }
    function finish(e, cancel){
      if (pid === null || e.pointerId !== pid) return;
      pid = null;
      if (!dragging) return;
      dragging = false;
      bar.classList.remove("drag");
      var i = cancel ? -1 : idxAt(e.clientX);
      mark(-1); lastI = -1;
      window.__dragged = true;
      setTimeout(function(){ window.__dragged = false; }, 400);
      if (i >= 0) { click(660); switchTab(tabs[i].getAttribute("data-tab")); }
      else { var cur = document.querySelector(".tab.active"); if (cur) moveInd(cur.getAttribute("data-tab")); }
    }
    bar.addEventListener("pointerdown", function(e){
      if (e.pointerType === "mouse" && e.button !== 0) return;
      pid = e.pointerId; startX = e.clientX; dragging = false;
    });
    bar.addEventListener("pointermove", function(e){
      if (pid === null || e.pointerId !== pid) return;
      if (!dragging) {
        if (Math.abs(e.clientX - startX) < 8) return;
        dragging = true;
        try { bar.setPointerCapture(pid); } catch(err){}
        bar.classList.add("drag");
      }
      var g = geom();
      var x = Math.max(g.left + g.w / 2, Math.min(g.left + g.inner - g.w / 2, e.clientX));
      ind.style.transform = "translateX(" + (x - g.left - g.w / 2) + "px) scale(1.2,1.28)";
      var i = idxAt(e.clientX);
      if (i !== lastI) {
        lastI = i; mark(i);
        try { if (tg && tg.HapticFeedback) tg.HapticFeedback.selectionChanged(); } catch(err){}
      }
    });
    bar.addEventListener("pointerup", function(e){ finish(e, false); });
    bar.addEventListener("pointercancel", function(e){ finish(e, true); });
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
      var m = /[?&]tab=([a-z]+)/.exec(location.search || "");
      if (m) switchTab(m[1]);
    });
  }

  $("backdrop").addEventListener("click", closeSheet);
  $("q").addEventListener("input", function(){ try { curCat = ""; renderCatalog(); } catch(e){} });
  $("back-home").addEventListener("click", function(){ click(400); curCat = ""; $("q").value = ""; renderCatalog(); });
  $("scan-go").addEventListener("click", scanGo);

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


async def on_scan(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🔍 <b>Сканер подписок</b>\n\n"
        "Пришли скриншот выписки из банка или вставь текст из СМС — найду подписки, суммы и даты.\n\n"
        "⚠️ Скриншот для распознавания текста отправляется на внешний сервис ocr.space. "
        "Если не хочешь передавать выписку третьим лицам, вставь текст сообщением: он обрабатывается только здесь.\n\n"
        "Пример текста:\n"
        "<code>12.12 ЯНДЕКС ПЛЮС 399,00 ₽\n10.12 SPOTIFY 199,00 ₽</code>",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton(
                "Открыть сканер",
                web_app=WebAppInfo(url=BASE_URL + "/?v=" + APP_VERSION + "&tab=scan"),
            )
        ]]),
    )


async def on_photo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    if not msg.photo:
        return
    await msg.chat.send_action("typing")
    try:
        f = await context.bot.get_file(msg.photo[-1].file_id)
        data = bytes(await f.download_as_bytearray())
    except Exception as e:
        log.warning("Photo download failed: %s", e)
        await msg.reply_text("Не смог скачать картинку. Пришли ещё раз или вставь текст.")
        return

    text = await ocr_image(data)
    if not text.strip():
        await msg.reply_text(
            "Картинку прочитать не удалось.\n\n"
            "Скопируй текст из СМС или выписки и пришли сообщением — разберу его точно.",
            reply_markup=welcome_kb(),
        )
        return

    found = await asyncio.to_thread(scan_text, text)
    log.info("Scan photo uid=%s found=%s", update.effective_user.id, len(found))
    await msg.reply_text(scan_reply(found), parse_mode="HTML", reply_markup=welcome_kb())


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
    if not t:
        return

    found_key = None
    for k, d in SERVICES.items():
        if t == k or t in d["name"].lower():
            found_key = k
            break

    if found_key:
        d = SERVICES[found_key]
        body = "\n".join(f"{i}. {s}" for i, s in enumerate(d["steps"], 1))
        text = f"{d['emoji']} <b>{d['name']}</b>\n\n{body}"
        if d.get("note"):
            text += "\n\n<i>" + d["note"] + "</i>"
        await update.message.reply_text(text, parse_mode="HTML", reply_markup=welcome_kb())
        return

    if len(t) > 40 or re.search(r"\d{2,}", t):
        found = await asyncio.to_thread(scan_text, t)
        if found:
            log.info("Scan text uid=%s found=%s", update.effective_user.id, len(found))
            await update.message.reply_text(scan_reply(found), parse_mode="HTML", reply_markup=welcome_kb())
            return

    await update.message.reply_text(
        "Такого сервиса пока нет в каталоге.\n\n"
        "Открой приложение — там поиск по всем сервисам и сканер выписки.",
        reply_markup=welcome_kb(),
    )


BOT_USERNAME = ""
application = None


async def handle_index(request):
    html = HTML.replace("__BOT__", BOT_USERNAME).replace("__VER__", APP_VERSION)
    return web.Response(
        text=html, content_type="text/html",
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


_scan_hits = {}
SCAN_RATE_LIMIT = 15      # запросов
SCAN_RATE_WINDOW = 60     # за столько секунд


def client_ip(request):
    fwd = request.headers.get("X-Forwarded-For", "")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.remote or "?"


def scan_rate_ok(ip):
    now = time.time()
    hits = [t for t in _scan_hits.get(ip, []) if now - t < SCAN_RATE_WINDOW]
    if len(hits) >= SCAN_RATE_LIMIT:
        _scan_hits[ip] = hits
        return False
    hits.append(now)
    _scan_hits[ip] = hits
    if len(_scan_hits) > 5000:
        for k in [k for k, v in _scan_hits.items() if not v or now - v[-1] >= SCAN_RATE_WINDOW]:
            _scan_hits.pop(k, None)
    return True


ADMIN_TOKEN = os.environ.get("ADMIN_TOKEN", "").strip()
SUPPORT_KINDS = {"outdated": "Инструкция устарела", "missing": "Нужен новый сервис", "other": "Вопрос или идея"}
_support_hits = {}
_admin_fails = {}


def support_rate_ok(uid):
    now = time.time()
    hits = [t for t in _support_hits.get(uid, []) if now - t < 600]
    if len(hits) >= 5:
        _support_hits[uid] = hits
        return False
    hits.append(now)
    _support_hits[uid] = hits
    if len(_support_hits) > 5000:
        for k in [k for k, v in _support_hits.items() if not v or now - v[-1] >= 600]:
            _support_hits.pop(k, None)
    return True


async def support_init():
    if not pool:
        return
    async with pool.acquire() as con:
        await con.execute(
            """
            CREATE TABLE IF NOT EXISTS support_reports (
                id       BIGSERIAL PRIMARY KEY,
                created  BIGINT NOT NULL,
                user_id  BIGINT NOT NULL,
                username TEXT,
                kind     TEXT NOT NULL,
                service  TEXT,
                body     TEXT,
                status   TEXT NOT NULL DEFAULT 'new'
            )
            """
        )


async def handle_support(request):
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "bad_request"}, status=400)
    user = validate_init_data(str(body.get("init_data") or ""))
    if not user:
        return web.json_response({"ok": False, "error": "auth"}, status=401)
    if not pool:
        return web.json_response({"ok": False, "error": "not_configured"})
    if not support_rate_ok(user["id"]):
        return web.json_response({"ok": False, "error": "rate_limited"}, status=429)
    kind = str(body.get("kind") or "other")
    if kind not in SUPPORT_KINDS:
        kind = "other"
    text = " ".join(str(body.get("text") or "").split())[:1000]
    service = " ".join(str(body.get("service") or "").split())[:80]
    if kind == "other" and len(text) < 3:
        return web.json_response({"ok": False, "error": "empty"}, status=400)
    try:
        async with pool.acquire() as con:
            await con.execute(
                "INSERT INTO support_reports (created, user_id, username, kind, service, body) VALUES ($1,$2,$3,$4,$5,$6)",
                int(time.time()), int(user["id"]), user.get("username") or "", kind, service, text,
            )
    except Exception as e:
        log.warning("support save failed: %s", e)
        return web.json_response({"ok": False, "error": "save_failed"})
    try:
        await application.bot.send_message(
            chat_id=int(user["id"]),
            text="Получили: «" + SUPPORT_KINDS[kind] + "»" + (" — " + service if service else "") +
                 ". Спасибо! Разберёмся и поправим инструкции.",
        )
    except Exception as e:
        log.info("support ack failed: %s", e)
    return web.json_response({"ok": True})


def admin_ok(request):
    """Токен в заголовке Authorization: Bearer ..., сравнение за постоянное время, 10 неудач за 10 минут с IP — блок."""
    if not ADMIN_TOKEN:
        return False
    ip = client_ip(request)
    now = time.time()
    fails = [t for t in _admin_fails.get(ip, []) if now - t < 600]
    if len(fails) >= 10:
        _admin_fails[ip] = fails
        return False
    got = request.headers.get("Authorization", "")
    ok = got.startswith("Bearer ") and hmac.compare_digest(got[7:].strip().encode(), ADMIN_TOKEN.encode())
    if not ok:
        fails.append(now)
        _admin_fails[ip] = fails
        if len(_admin_fails) > 2000:
            for k in [k for k, v in _admin_fails.items() if not v or now - v[-1] >= 600]:
                _admin_fails.pop(k, None)
    return ok


async def handle_admin_reports(request):
    if not admin_ok(request):
        return web.json_response({"ok": False}, status=401)
    if not pool:
        return web.json_response({"ok": False, "error": "no_db"}, status=503)
    status = request.query.get("status", "new")
    if status not in ("new", "done", "all"):
        status = "new"
    q = "SELECT id, created, user_id, username, kind, service, body, status FROM support_reports"
    args = []
    if status != "all":
        q += " WHERE status = $1"
        args.append(status)
    q += " ORDER BY id DESC LIMIT 200"
    async with pool.acquire() as con:
        rows = await con.fetch(q, *args)
    return web.json_response({"ok": True, "reports": [dict(r) for r in rows]})


async def handle_admin_resolve(request):
    if not admin_ok(request):
        return web.json_response({"ok": False}, status=401)
    if not pool:
        return web.json_response({"ok": False, "error": "no_db"}, status=503)
    try:
        body = await request.json()
        ids = [int(x) for x in (body.get("ids") or [])][:500]
    except Exception:
        return web.json_response({"ok": False, "error": "bad_request"}, status=400)
    async with pool.acquire() as con:
        await con.execute("UPDATE support_reports SET status = 'done' WHERE id = ANY($1::bigint[])", ids)
    return web.json_response({"ok": True, "done": len(ids)})


async def handle_scan(request):
    if not scan_rate_ok(client_ip(request)):
        return web.json_response({"found": [], "error": "rate_limited"}, status=429)
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"found": []})
    text = str(body.get("text") or "")[:20000]
    found = await asyncio.to_thread(scan_text, text)
    log.info("Scan api len=%s found=%s", len(text), len(found))
    return web.json_response({"found": found})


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
            "username": res["username"], "items": items, "updated": int(time.time()),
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

                if it.get("trial"):
                    days = (d - today).days
                    if days < 0:
                        it["trial"] = False
                        it["next"] = advance(d, it.get("period", "month")).isoformat()
                        it["notified"] = ""
                        changed = True
                        continue
                    if days > 1:
                        continue
                    if it.get("notified") == today.isoformat():
                        continue
                    when = "сегодня" if days == 0 else "завтра"
                    text = (
                        f"🧪 <b>Пробный период: {html.escape(str(it.get('emoji','')))} {html.escape(str(it.get('name','')))}</b>\n\n"
                        f"{when} он закончится и спишут {it.get('price',0)} ₽.\n"
                        f"Дата: {d.strftime('%d.%m.%Y')}.\n\n"
                        "Не нужна — отмени сегодня, иначе продлится автоматически."
                    )
                    try:
                        await application.bot.send_message(
                            chat_id=int(uid), text=text, parse_mode="HTML",
                            reply_markup=welcome_kb(),
                        )
                        it["notified"] = today.isoformat()
                        changed = True
                        log.info("Trial reminder uid=%s item=%s days=%s", uid, it.get("name"), days)
                    except Exception as e:
                        log.warning("Trial reminder failed uid=%s: %s", uid, e)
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
                    f"⏰ <b>{html.escape(str(it.get('emoji','')))} {html.escape(str(it.get('name','')))}</b>\n\n"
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
            for uid in list(store["users"].keys()):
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
    application.add_handler(CommandHandler("scan", on_scan))
    application.add_handler(CallbackQueryHandler(on_callback))
    application.add_handler(MessageHandler(filters.PHOTO, on_photo))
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
    app.router.add_post("/api/scan", handle_scan)
    app.router.add_post("/api/support", handle_support)
    app.router.add_get("/api/admin/reports", handle_admin_reports)
    app.router.add_post("/api/admin/reports/done", handle_admin_resolve)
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