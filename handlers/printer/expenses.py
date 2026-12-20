from decimal import Decimal

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from database import Database
from database import expenses as expenses_repo
from handlers.printer import keyboards, texts, views
from handlers.printer.callbacks import (
    ExpenseMethodCallback,
    ExpensesAction,
    ExpensesCallback,
    PrinterAction,
    PrinterCallback,
)
from handlers.printer.states import AddExpense, EditExpense
from services import expenses as expenses_service
from services.expenses import add_printer_expense
from services.numbers import parse_money
from utils.telegram import edit_callback_message, edit_prompt, safe_delete
from utils.text import esc

router = Router(name="printer.expenses")

class ExpenseParseError(ValueError):
    """Пользователь ввёл расход в неверном формате. Текст - сообщение для него."""


def parse_expense(text: str) -> tuple[str, Decimal]:
    """«Бумага 500 лист. 99,90» -> («Бумага 500 лист.», Decimal('99.9'))."""
    parts = text.strip().rsplit(maxsplit=1)
    if len(parts) != 2:
        raise ExpenseParseError(texts.EXPENSE_FORMAT_ERROR)

    description, amount_text = parts
    try:
        amount = parse_money(amount_text)
    except ValueError:
        raise ExpenseParseError(texts.EXPENSE_AMOUNT_ERROR) from None

    return description, amount


@router.callback_query(PrinterCallback.filter(F.action == PrinterAction.EXPENSES))
async def show_expenses(callback: CallbackQuery, db: Database) -> None:
    await views.render_expenses_list(callback, db)
    await callback.answer()


@router.callback_query(ExpensesCallback.filter(F.action == ExpensesAction.LIST))
async def show_expenses_page(
    callback: CallbackQuery,
    callback_data: ExpensesCallback,
    state: FSMContext,
    db: Database,
) -> None:
    await state.clear()  # сюда же ведёт «Назад» из карточки расхода
    await views.render_expenses_list(callback, db, callback_data.page)
    await callback.answer()


# ---- Карточка расхода: правка и удаление ---------------------------------------------


@router.callback_query(ExpensesCallback.filter(F.action == ExpensesAction.OPEN))
async def open_expense(
    callback: CallbackQuery,
    callback_data: ExpensesCallback,
    state: FSMContext,
    db: Database,
) -> None:
    await state.clear()  # сюда же ведёт «Назад» из запроса новых данных
    expense = await expenses_repo.get(db.conn, callback_data.expense_id)
    if expense is None:
        await callback.answer(texts.EXPENSE_GONE, show_alert=True)
        return
    await edit_callback_message(
        callback,
        texts.expense_card(expense),
        keyboards.expense_card(expense, callback_data.page),
    )
    await callback.answer()


@router.callback_query(ExpensesCallback.filter(F.action == ExpensesAction.EDIT))
async def ask_expense_edit(
    callback: CallbackQuery,
    callback_data: ExpensesCallback,
    state: FSMContext,
    db: Database,
) -> None:
    expense = await expenses_repo.get(db.conn, callback_data.expense_id)
    if expense is None:
        await callback.answer(texts.EXPENSE_GONE, show_alert=True)
        return
    message = await edit_callback_message(
        callback,
        texts.ask_expense_edit(expense),
        keyboards.back_to_expense(expense.id, callback_data.page),
    )
    if message is not None:
        await state.set_state(EditExpense.waiting_for_text)
        await state.set_data(
            {
                "expense_id": expense.id,
                "page": callback_data.page,
                "prompt_message_id": message.message_id,
            }
        )
    await callback.answer()


@router.message(EditExpense.waiting_for_text, F.text)
async def process_expense_edit(
    message: Message, state: FSMContext, bot: Bot, db: Database
) -> None:
    await safe_delete(message)
    data = await state.get_data()
    expense_id: int = data["expense_id"]
    page: int = data["page"]
    prompt_id: int = data["prompt_message_id"]
    chat_id = message.chat.id

    expense = await expenses_repo.get(db.conn, expense_id)
    if expense is None:
        await state.clear()
        await edit_prompt(
            bot, chat_id, prompt_id, texts.EXPENSE_GONE, keyboards.back_to_printer_menu()
        )
        return

    try:
        description, amount = parse_expense(message.text)
    except ExpenseParseError as error:
        await edit_prompt(
            bot, chat_id, prompt_id,
            f"{error}\n\n{texts.ask_expense_edit(expense)}",
            keyboards.back_to_expense(expense_id, page),
        )
        return

    updated = await expenses_service.update_printer_expense(
        db, expense_id, description, amount
    )
    await state.clear()
    if updated is None:
        await edit_prompt(
            bot, chat_id, prompt_id, texts.EXPENSE_GONE, keyboards.back_to_printer_menu()
        )
        return
    await edit_prompt(
        bot, chat_id, prompt_id,
        f"{texts.expense_updated(updated)}\n\n{texts.expense_card(updated)}",
        keyboards.expense_card(updated, page),
    )


@router.callback_query(ExpensesCallback.filter(F.action == ExpensesAction.REMOVE))
async def confirm_remove_expense(
    callback: CallbackQuery, callback_data: ExpensesCallback, db: Database
) -> None:
    expense = await expenses_repo.get(db.conn, callback_data.expense_id)
    if expense is None:
        await callback.answer(texts.EXPENSE_GONE, show_alert=True)
        return
    await edit_callback_message(
        callback,
        texts.confirm_remove_expense(expense),
        keyboards.confirm_remove_expense(expense.id, callback_data.page),
    )
    await callback.answer()


@router.callback_query(ExpensesCallback.filter(F.action == ExpensesAction.REMOVE_YES))
async def remove_expense(
    callback: CallbackQuery, callback_data: ExpensesCallback, db: Database
) -> None:
    expense = await expenses_service.delete_printer_expense(db, callback_data.expense_id)
    notice = (
        texts.EXPENSE_GONE
        if expense is None
        else f"✅ Расход «{esc(expense.description)}» удалён (и из «Финансов»)."
    )
    await views.render_expenses_list(callback, db, callback_data.page, notice)
    await callback.answer()


# ---- Добавление ------------------------------------------------------------------------


@router.callback_query(ExpensesCallback.filter(F.action == ExpensesAction.ADD))
async def ask_expense(callback: CallbackQuery, state: FSMContext) -> None:
    message = await edit_callback_message(
        callback, texts.EXPENSE_PROMPT, keyboards.back_to_printer_menu()
    )
    if message is not None:
        await state.set_state(AddExpense.waiting_for_text)
        await state.update_data(prompt_message_id=message.message_id)
    await callback.answer()


@router.message(AddExpense.waiting_for_text, F.text)
async def process_expense(
    message: Message, state: FSMContext, bot: Bot
) -> None:
    await safe_delete(message)

    data = await state.get_data()
    prompt_message_id: int = data["prompt_message_id"]

    try:
        description, amount = parse_expense(message.text)
    except ExpenseParseError as error:
        await edit_prompt(
            bot, message.chat.id, prompt_message_id, str(error),
            keyboards.back_to_printer_menu(),
        )
        return

    # Запись создадим после выбора способа оплаты; пока помним введённое в состоянии.
    await state.update_data(
        expense_description=description, expense_amount=str(amount)
    )
    await state.set_state(AddExpense.waiting_for_method)
    await edit_prompt(
        bot, message.chat.id, prompt_message_id,
        texts.choose_expense_method(description, amount),
        keyboards.expense_method_picker(),
    )


@router.callback_query(ExpenseMethodCallback.filter(), AddExpense.waiting_for_method)
async def process_expense_method(
    callback: CallbackQuery,
    callback_data: ExpenseMethodCallback,
    state: FSMContext,
    db: Database,
) -> None:
    data = await state.get_data()
    description: str = data["expense_description"]
    amount = Decimal(data["expense_amount"])

    await add_printer_expense(db, description, amount, callback_data.method)

    await state.clear()
    await edit_callback_message(
        callback,
        texts.expense_added(description, amount, callback_data.method),
        keyboards.back_to_printer_menu(),
    )
    await callback.answer()


@router.callback_query(ExpenseMethodCallback.filter())
async def expense_method_expired(callback: CallbackQuery) -> None:
    """Кнопка из старого сообщения: введённые данные уже потеряны (например,
    после перезапуска бота), поэтому записывать нечего."""
    await callback.answer(
        "Это сообщение устарело. Добавьте расход заново.", show_alert=True
    )
