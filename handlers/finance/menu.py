from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from handlers.finance import keyboards, texts
from handlers.finance.callbacks import FinanceAction, FinanceCallback
from utils.telegram import edit_callback_message, safe_delete

router = Router(name="finance.menu")

# Открытие раздела по кнопке главного меню («💼 Финансы») обрабатывается
# в handlers/main_menu.py.


@router.callback_query(FinanceCallback.filter(F.action == FinanceAction.MENU))
async def back_to_menu(callback: CallbackQuery, state: FSMContext) -> None:
    # Сбрасываем незаконченный ввод (название, сумма, период).
    await state.clear()
    await edit_callback_message(callback, texts.FINANCE_MENU, keyboards.finance_menu())
    await callback.answer()


@router.callback_query(FinanceCallback.filter(F.action == FinanceAction.CLOSE))
async def close_menu(callback: CallbackQuery) -> None:
    if isinstance(callback.message, Message):
        await safe_delete(callback.message)
    await callback.answer()
