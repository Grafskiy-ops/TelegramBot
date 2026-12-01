from aiogram import Router
from aiogram.types import Message
from aiogram.filters import Command
from datetime import datetime

router = Router()

@router.message(Command('time'))
async def cmd_time(message: Message):
    await message.delete()
    now_time = datetime.now().strftime("%H:%M:%S")
    await message.answer(f"Текущее время: {now_time}")