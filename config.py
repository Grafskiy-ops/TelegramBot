import os
from dotenv import load_dotenv

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN")
DEVELOPER = os.getenv("DEVELOPER_NAME")

if not BOT_TOKEN:
    raise ValueError(
        "BOT_TOKEN не найден. Проверьте, что файл .env существует "
        "и содержит строку BOT_TOKEN=ваш_токен"
    )