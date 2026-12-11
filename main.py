import os
import re
import json
import asyncio
import logging

from aiohttp import web
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
from telegram.ext import (
    Application, CommandHandler, MessageHandler,
    CallbackQueryHandler, filters, ContextTypes,
)

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("bot")

TOKEN = re.sub(r"\s+", "", os.environ.get("BOT_TOKEN", ""))
BASE_URL = os.environ.get("RENDER_EXTERNAL_URL", "").strip().rstrip("/")
PORT = int(os.environ.get("PORT", 8080))

if not re.fullmatch(r"\d{8,12}:[A-Za-z0-9_-]{30,45}", TOKEN):
    log.error("BOT_TOKEN битый: длина=%s", len(TOKEN))
    raise SystemExit(1)
if not BASE_URL.startswith("https://"):
    log.error("RENDER_EXTERNAL_URL пустой: %r", BASE_URL)
    raise SystemExit(1)

log.info("TOKEN OK, length=%s", len(TOKEN))

SERVICES = {
    "yandex": {
        "name": "Яндекс Плюс", "emoji": "🟡", "where": "сайт или приложение",
        "steps": [
            "Открой plus.yandex.ru и войди в аккаунт",
            "Раздел «Подписка» → «Отменить подписку»",
            "Подтверди отмену",
        ],
        "note": "Доступ сохранится до конца оплаченного периода.",
    },
    "kinopoisk": {
        "name": "Кинопоиск", "emoji": "🎬", "where": "сайт или приложение",
        "steps": [
            "Открой kinopoisk.ru → профиль",
            "Раздел «Подписки»",
            "Выбери подписку → «Отменить»",
        ],
        "note": "Если подписка через Яндекс Плюс — отменяется там же, в Плюсе.",
    },
    "spotify": {
        "name": "Spotify", "emoji": "🎧", "where": "только сайт",
        "steps": [
            "Открой account.spotify.com в браузере",
            "Раздел «План» → «Изменить план»",
            "Прокрути вниз → «Отменить Premium»",
        ],
        "note": "В приложении отменить нельзя, только через сайт.",
    },
    "apple": {
        "name": "Apple", "emoji": "🍎", "where": "iPhone / iPad",
        "steps": [
            "Настройки → твоё имя (Apple ID)",
            "«Подписки»",
            "Выбери подписку → «Отменить подписку»",
        ],
        "note": "Отмена действует до конца оплаченного периода.",
    },
    "google": {
        "name": "Google Play", "emoji": "▶️", "where": "Android",
        "steps": [
            "Play Маркет → иконка профиля",
            "«Платежи и подписки» → «Подписки»",
            "Выбери подписку → «Отменить подписку»",
        ],
        "note": "Доступ сохранится до конца оплаченного периода.",
    },
    "vk": {
        "name": "VK Музыка", "emoji": "🎵", "where": "сайт или приложение",
        "steps": [
            "Открой vk.com → «Сервисы» → VK Музыка",
            "Раздел «Подписка»",
            "«Отменить подписку» → подтверди",
        ],
        "note": "Подписка может идти через VK Pay — тогда отменяй в разделе платежей.",
    },
    "telegram": {
        "name": "Telegram Premium", "emoji": "✈️", "where": "в Telegram",
        "steps": [
            "Настройки → Telegram Premium",
            "«Отключить Premium»",
            "Подтверди отмену",
        ],
        "note": "Если оплата через Apple — отменяй в настройках подписок Apple ID.",
    },
    "ivi": {
        "name": "Иви", "emoji": "🎥", "where": "сайт или приложение",
        "steps": [
            "Открой ivi.ru → войди в аккаунт",
            "Профиль → «Мои подписки»",
            "«Отменить подписку» → подтверди",
        ],
        "note": "Отмена действует до конца оплаченного периода.",
    },
    "wink": {
        "name": "Wink", "emoji": "📺", "where": "сайт или приложение",
        "steps": [
            "Открой wink.ru → профиль",
            "Раздел «Подписка»",
            "«Отменить» → подтверди",
        ],
        "note": "Если подписка через Ростелеком — отменяется в личном кабинете провайдера.",
    },
    "okko": {
        "name": "Okko", "emoji": "🍿", "where": "сайт или приложение",
        "steps": [
            "Открой okko.tv → профиль",
            "Раздел «Подписки»",
            "«Отменить подписку» → подтверди",
        ],
        "note": "Подписка может идти через СберПрайм — тогда отменяй в СберБанк Онлайн.",
    },
    "sber": {
        "name": "СберПрайм", "emoji": "🟢", "where": "СберБанк Онлайн",
        "steps": [
            "СберБанк Онлайн → «СберПрайм»",
            "Раздел «Подписка»",
            "«Отключить» → подтверди",
        ],
        "note": "Проверь, что отключил именно подписку, а не только уведомления.",
    },
    "3zaem": {
        "name": "3zaem", "emoji": "💸", "where": "сайт",
        "steps": [
            "Открой 3zaem.ru → личный кабинет",
            "Раздел «Подписки»",
            "«Отменить подписку» → подтверди по SMS",
        ],
        "note": "Проверь, что списаний больше нет, через месяц.",
    },
}

WELCOME = (
    "👋 <b>Отмена подписок</b>\n\n"
    "Выбери сервис — пришлю пошаговую инструкцию, как отписаться.\n\n"
    "Или открой каталог: там поиск и все инструкции сразу."
)


def main_kb():
    rows, keys = [], list(SERVICES)
    for i in range(0, len(keys), 2):
        rows.append([
            InlineKeyboardButton(SERVICES[k]["name"], callback_data="s:" + k)
            for k in keys[i:i + 2]
        ])
    rows.append([InlineKeyboardButton("📚 Открыть каталог", web_app=WebAppInfo(url=BASE_URL + "/"))])
    return InlineKeyboardMarkup(rows)


def service_text(k):
    d = SERVICES[k]
    body = "\n".join(f"{i}. {s}" for i, s in enumerate(d["steps"], 1))
    text = f"{d['emoji']} <b>{d['name']}</b>\n\n{body}"
    if d.get("note"):
        text += "\n\n<i>" + d["note"] + "</i>"
    return text


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(WELCOME, parse_mode="HTML", reply_markup=main_kb())


async def on_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    if q.data == "back":
        await q.edit_message_text(WELCOME, parse_mode="HTML", reply_markup=main_kb())
        return
    if q.data.startswith("s:"):
        k = q.data[2:]
        if k in SERVICES:
            await q.edit_message_text(
                service_text(k), parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup([[
                    InlineKeyboardButton("‹ Все сервисы", callback_data="back")
                ]]),
            )


async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    t = (update.message.text or "").strip().lower()
    found = None
    for k, d in SERVICES.items():
        if t == k or t in d["name"].lower():
            found = k
            break
    if found:
        await update.message.reply_text(
            service_text(found), parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("‹ Все сервисы", callback_data="back")
            ]]),
        )
    else:
        await update.message.reply_text(
            "Такого сервиса пока нет в каталоге.\n\n"
            "Открой каталог — там поиск, или напиши название иначе.",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("📚 Каталог", web_app=WebAppInfo(url=BASE_URL + "/"))
            ]]),
        )


HTML = '''<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no,viewport-fit=cover">
<title>Отмена подписок</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<style>
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
:root{--bg:#0f1115;--card:#181c23;--card2:#20252e;--text:#e9ecf1;--hint:#8b93a1;--accent:#4c8dff;--line:#252b35}
body.tg{--bg:var(--tg-theme-bg-color,#0f1115);--card:var(--tg-theme-secondary-bg-color,#181c23);--card2:var(--tg-theme-secondary-bg-color,#20252e);--text:var(--tg-theme-text-color,#e9ecf1);--hint:var(--tg-theme-hint-color,#8b93a1);--accent:var(--tg-theme-button-color,#4c8dff)}
html,body{margin:0;min-height:100%;background:var(--bg);color:var(--text);font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Inter,sans-serif}
header{padding:18px 16px 10px;position:sticky;top:0;background:var(--bg);z-index:5}
h1{margin:0 0 4px;font-size:22px;letter-spacing:-.4px}
.sub{margin:0 0 12px;font-size:13px;color:var(--hint);line-height:1.4}
#q{width:100%;padding:12px 14px;border-radius:12px;border:1px solid var(--line);background:var(--card);color:var(--text);font-size:15px;outline:none}
#q::placeholder{color:var(--hint)}
main{padding:4px 16px 28px;display:flex;flex-direction:column;gap:8px}
.card{display:flex;align-items:center;gap:12px;width:100%;padding:14px;border:1px solid var(--line);border-radius:14px;background:var(--card);color:var(--text);font:inherit;text-align:left;cursor:pointer;transition:transform .08s}
.card:active{transform:scale(.985)}
.emoji{font-size:22px;line-height:1}
.card .txt{display:flex;flex-direction:column;gap:2px;flex:1}
.card b{font-size:15px;font-weight:600}
.card small{font-size:12px;color:var(--hint)}
.chev{color:var(--hint);font-size:20px}
.empty{padding:24px 8px;color:var(--hint);font-size:14px;text-align:center}
#backdrop{position:fixed;inset:0;background:rgba(0,0,0,.55);opacity:0;pointer-events:none;transition:opacity .2s;z-index:8}
#backdrop.show{opacity:1;pointer-events:auto}
.sheet{position:fixed;left:0;right:0;bottom:0;transform:translateY(105%);transition:transform .26s cubic-bezier(.2,.8,.2,1);z-index:9;max-height:88vh;overflow:auto;background:var(--card2);border-radius:20px 20px 0 0;padding:8px 16px 24px}
.sheet.show{transform:translateY(0)}
.grab{width:36px;height:4px;border-radius:2px;background:var(--line);margin:6px auto 14px}
.sheet-head{display:flex;gap:12px;align-items:center;margin-bottom:14px}
.emoji.big{font-size:30px}
.sheet-head b{font-size:18px;display:block}
.sheet-head small{font-size:12px;color:var(--hint)}
ol{margin:0 0 14px;padding-left:20px}
li{margin-bottom:10px;font-size:15px;line-height:1.45}
.note{font-size:12.5px;color:var(--hint);line-height:1.45;margin-bottom:16px}
.primary{width:100%;padding:14px;border:0;border-radius:12px;background:var(--accent);color:#fff;font-size:15px;font-weight:600;cursor:pointer}
</style>
</head>
<body>
<header>
  <h1>Отмена подписок</h1>
  <p class="sub">Выбери сервис — покажу, как отписаться за минуту</p>
  <input id="q" placeholder="Поиск: яндекс, apple, okko…" autocomplete="off">
</header>
<main id="list"></main>
<div id="backdrop"></div>
<div class="sheet" id="sheet"><div class="grab"></div><div id="sheet-body"></div></div>
<script>
const DATA = __DATA__;
const BOT = "__BOT__";
const tg = window.Telegram ? window.Telegram.WebApp : null;
if (tg) { tg.ready(); tg.expand(); document.body.classList.add('tg'); }

const keys = Object.keys(DATA);
const list = document.getElementById('list');
const q = document.getElementById('q');
const sheet = document.getElementById('sheet');
const backdrop = document.getElementById('backdrop');

function render(f){
  const s = (f||'').trim().toLowerCase();
  list.innerHTML = '';
  const shown = keys.filter(k => {
    const d = DATA[k];
    return !s || d.name.toLowerCase().includes(s) || k.includes(s);
  });
  shown.forEach(k => {
    const d = DATA[k];
    const b = document.createElement('button');
    b.className = 'card';
    b.innerHTML = '<span class="emoji">' + d.emoji + '</span>' +
      '<span class="txt"><b>' + d.name + '</b><small>' + d.where + '</small></span>' +
      '<span class="chev">›</span>';
    b.addEventListener('click', () => open(k));
    list.appendChild(b);
  });
  if (!shown.length) {
    list.innerHTML = '<div class="empty">Не нашлось. Напиши боту — добавим инструкцию.</div>';
  }
}

function open(k){
  const d = DATA[k];
  const steps = d.steps.map(s => '<li>' + s + '</li>').join('');
  document.getElementById('sheet-body').innerHTML =
    '<div class="sheet-head"><span class="emoji big">' + d.emoji + '</span>' +
    '<div><b>' + d.name + '</b><small>' + d.where + '</small></div></div>' +
    '<ol>' + steps + '</ol>' +
    '<div class="note">' + (d.note || '') + '</div>' +
    '<button class="primary" id="ask">Не получилось — написать боту</button>';
  document.getElementById('ask').addEventListener('click', () => {
    if (tg) { tg.openTelegramLink('https://t.me/' + BOT); }
    else { location.href = 'https://t.me/' + BOT; }
  });
  sheet.classList.add('show');
  backdrop.classList.add('show');
}

function close(){
  sheet.classList.remove('show');
  backdrop.classList.remove('show');
}
backdrop.addEventListener('click', close);
q.addEventListener('input', e => render(e.target.value));
render('');
</script>
</body>
</html>'''

BOT_USERNAME = ""
application = None


async def handle_index(request):
    html = (HTML
            .replace("__DATA__", json.dumps(SERVICES, ensure_ascii=False))
            .replace("__BOT__", BOT_USERNAME))
    return web.Response(text=html, content_type="text/html")


async def handle_health(request):
    return web.Response(text="ok")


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

    app = web.Application()
    app.router.add_get("/", handle_index)
    app.router.add_get("/health", handle_health)
    app.router.add_post("/" + TOKEN, handle_webhook)

    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", PORT).start()

    log.info("Mini App: %s/", BASE_URL)
    log.info("Application started")
    await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(main())