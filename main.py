import os
import logging
from telegram import Update
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes

logging.basicConfig(level=logging.INFO)

TOKEN = os.environ["BOT_TOKEN"].strip()
PORT = int(os.environ.get("PORT", 8080))
BASE_URL = os.environ.get("RENDER_EXTERNAL_URL", "").strip().rstrip("/")

INSTRUCTIONS = {
    "3zaem": "📌 3zaem:\n1. Зайди на 3zaem.ru\n2. Личный кабинет → Подписки\n3. «Отменить подписку»\n4. Подтверди по SMS",
    "apple": "📌 Apple:\n1. Настройки → твоё имя\n2. Подписки\n3. Выбери подписку\n4. «Отменить подписку»",
    "google": "📌 Google Play:\n1. Google Play → Меню → Подписки\n2. Выбери подписку\n3. «Отменить подписку»",
    "spotify": "📌 Spotify:\n1. account.spotify.com\n2. План → Изменить план\n3. Отменить подписку",
    "yandex": "📌 Яндекс Плюс:\n1. plus.yandex.ru\n2. Подписка → Отменить\n3. Подтверди",
    "kinopoisk": "📌 Кинопоиск:\n1. kinopoisk.ru\n2. Профиль → Подписки\n3. Отменить",
}

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "👋 Привет! Помогу отменить ненужные подписки.\n\n"
        "Отправь название сервиса — пришлю инструкцию."
    )

async def handle(update: Update, context: ContextTypes.DEFAULT_TYPE):
    service = update.message.text.lower().strip()
    if service in INSTRUCTIONS:
        await update.message.reply_text(INSTRUCTIONS[service])
    else:
        await update.message.reply_text(
            f"🔍 Инструкции для «{service}» пока нет.\n\n"
            "Попробуй: настройки сервиса → раздел «Подписки» → «Отменить»."
        )

def main():
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle))
    app.run_webhook(
        listen="0.0.0.0",
        port=PORT,
        url_path=TOKEN,
        webhook_url=f"{BASE_URL}/{TOKEN}",
        drop_pending_updates=True,
    )

if __name__ == "__main__":
    main()