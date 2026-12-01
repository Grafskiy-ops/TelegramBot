from aiogram import Router
from aiogram.types import Message
from aiogram.filters import CommandStart
from config import DEVELOPER

router = Router()

@router.message(CommandStart())
async def cmd_start(message: Message):
    await message.delete()
    await message.answer(
        f"Привет, {message.from_user.full_name}!\n"
        "Я бот-призрак. Вот что я умею:\n"
        "/time - показать текущее время\n"
        "/date - показать сегодняшнюю дату\n"
        f"\nМой создатель - {DEVELOPER}"
    )