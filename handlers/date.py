from aiogram import Router
from aiogram.types import Message
from aiogram.filters import Command
from datetime import datetime

router = Router()

@router.message(Command('date'))
async def cmd_date(message: Message):
    await message.delete()
    now_date = datetime.now().strftime("%d.%m.%Y")
    await message.answer(f"Сегодняшняя дата: {now_date}")