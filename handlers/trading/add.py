from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from database import Database
from handlers.trading import keyboards, texts
from handlers.trading.callbacks import TradingAction, TradingCallback
from handlers.trading.states import AddResult
from services.trading import (
    InvalidNumberError,
    ResultsParseError,
    WrongCountError,
    get_today,
    parse_operations,
    save_today,
)
from utils.telegram import edit_callback_message, edit_prompt, safe_delete

router = Router(name="trading.add")


@router.callback_query(TradingCallback.filter(F.action == TradingAction.ADD))
async def ask_value(callback: CallbackQuery, state: FSMContext, db: Database) -> None:
    message = await edit_callback_message(
        callback, texts.add_prompt(await get_today(db)), keyboards.back_to_menu()
    )
    if message is not None:
        await state.set_state(AddResult.waiting_for_value)
        await state.update_data(prompt_message_id=message.message_id)
    await callback.answer()


@router.message(AddResult.waiting_for_value, F.text)
async def process_value(
    message: Message, state: FSMContext, bot: Bot, db: Database
) -> None:
    await safe_delete(message)

    data = await state.get_data()
    prompt_id: int = data["prompt_message_id"]

    try:
        operations = parse_operations(message.text)
    except ResultsParseError as error:
        if isinstance(error, InvalidNumberError):
            problem = texts.number_error(error.position, error.token)
        elif isinstance(error, WrongCountError):
            problem = texts.count_error(error.count)
        else:
            problem = texts.VALUE_ERROR
        await edit_prompt(
            bot, message.chat.id, prompt_id,
            problem + texts.add_prompt(await get_today(db)),
            keyboards.back_to_menu(),
        )
        return

    outcome = await save_today(db, operations)
    await state.clear()
    await edit_prompt(
        bot, message.chat.id, prompt_id,
        texts.result_saved(outcome),
        keyboards.back_to_menu(),
    )
