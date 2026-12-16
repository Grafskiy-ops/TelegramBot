"""Добавление расхода/дохода: способ -> категория -> (название) -> сумма."""

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from database import Database
from database.models import Category, PaymentMethod, TransactionKind
from handlers.finance import keyboards, texts
from handlers.finance.callbacks import AddCallback, CategoryCallback, MethodCallback
from handlers.finance.catalog import CATEGORIES_BY_KIND, MAX_TITLE_LENGTH
from handlers.finance.states import AddTransaction
from services.finance import add_transaction, parse_amount
from utils.telegram import edit_callback_message, edit_prompt, safe_delete

router = Router(name="finance.transactions")


# ---- Шаги с кнопками ---------------------------------------------------------


@router.callback_query(AddCallback.filter())
async def choose_method(callback: CallbackQuery, callback_data: AddCallback) -> None:
    kind = callback_data.kind
    await edit_callback_message(
        callback, texts.choose_method(kind), keyboards.method_picker(kind)
    )
    await callback.answer()


@router.callback_query(MethodCallback.filter())
async def choose_category(
    callback: CallbackQuery, callback_data: MethodCallback
) -> None:
    kind, method = callback_data.kind, callback_data.method
    await edit_callback_message(
        callback,
        texts.choose_category(kind, method),
        keyboards.category_picker(kind, method),
    )
    await callback.answer()


@router.callback_query(CategoryCallback.filter())
async def category_chosen(
    callback: CallbackQuery, callback_data: CategoryCallback, state: FSMContext
) -> None:
    kind = callback_data.kind
    method = callback_data.method
    category = callback_data.category

    if category not in CATEGORIES_BY_KIND[kind]:
        await callback.answer("❌ Неизвестная категория.", show_alert=True)
        return

    needs_title = category is Category.OTHER
    text = (
        texts.ask_title(kind, method)
        if needs_title
        else texts.ask_amount(kind, method, category)
    )
    message = await edit_callback_message(callback, text, keyboards.back_to_menu())

    if message is not None:
        # В FSM кладём простые значения (строки): так их можно хранить где угодно.
        await state.set_data(
            {
                "kind": kind.value,
                "method": method.value,
                "category": category.value,
                "custom_title": None,
                "prompt_message_id": message.message_id,
            }
        )
        await state.set_state(
            AddTransaction.waiting_for_title
            if needs_title
            else AddTransaction.waiting_for_amount
        )
    await callback.answer()


# ---- Шаги с вводом текста ----------------------------------------------------


@router.message(AddTransaction.waiting_for_title, F.text)
async def process_title(message: Message, state: FSMContext, bot: Bot) -> None:
    await safe_delete(message)

    data = await state.get_data()
    kind = TransactionKind(data["kind"])
    method = PaymentMethod(data["method"])
    prompt_id: int = data["prompt_message_id"]
    title = message.text.strip()

    error = None
    if not title:
        error = texts.TITLE_EMPTY_ERROR
    elif len(title) > MAX_TITLE_LENGTH:
        error = texts.TITLE_TOO_LONG_ERROR.format(limit=MAX_TITLE_LENGTH)
    if error is not None:
        await edit_prompt(
            bot, message.chat.id, prompt_id,
            error + texts.ask_title(kind, method),
            keyboards.back_to_menu(),
        )
        return

    await state.update_data(custom_title=title)
    await state.set_state(AddTransaction.waiting_for_amount)
    await edit_prompt(
        bot, message.chat.id, prompt_id,
        texts.ask_amount(kind, method, Category.OTHER, title),
        keyboards.back_to_menu(),
    )


@router.message(AddTransaction.waiting_for_amount, F.text)
async def process_amount(
    message: Message, state: FSMContext, bot: Bot, db: Database
) -> None:
    await safe_delete(message)

    data = await state.get_data()
    kind = TransactionKind(data["kind"])
    method = PaymentMethod(data["method"])
    category = Category(data["category"])
    custom_title: str | None = data["custom_title"]
    prompt_id: int = data["prompt_message_id"]

    try:
        amount = parse_amount(message.text)
    except ValueError:
        await edit_prompt(
            bot, message.chat.id, prompt_id,
            f"{texts.ask_amount(kind, method, category, custom_title)}\n\n"
            + texts.AMOUNT_ERROR,
            keyboards.back_to_menu(),
        )
        return

    await add_transaction(
        db,
        kind=kind,
        method=method,
        category=category,
        custom_title=custom_title,
        amount=amount,
    )

    await state.clear()
    await edit_prompt(
        bot, message.chat.id, prompt_id,
        texts.transaction_added(kind, method, category, custom_title, amount),
        keyboards.back_to_menu(),
    )
