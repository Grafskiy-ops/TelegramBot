from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from handlers.trading import keyboards, texts
from handlers.trading.callbacks import TradingAction, TradingCallback
from utils.telegram import edit_callback_message, safe_delete

router = Router(name="trading.menu")

# Открытие раздела по кнопке «📈 Трейдинг» обрабатывается в handlers/main_menu.py.


@router.callback_query(TradingCallback.filter(F.action == TradingAction.MENU))
async def back_to_menu(callback: CallbackQuery, state: FSMContext) -> None:
    # Сбрасываем незаконченный ввод (результат, дату, период).
    await state.clear()
    await edit_callback_message(callback, texts.TRADING_MENU, keyboards.trading_menu())
    await callback.answer()


@router.callback_query(TradingCallback.filter(F.action == TradingAction.CLOSE))
async def close_menu(callback: CallbackQuery) -> None:
    if isinstance(callback.message, Message):
        await safe_delete(callback.message)
    await callback.answer()
