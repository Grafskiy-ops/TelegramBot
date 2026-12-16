from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from database import Database
from database import expenses as expenses_repo
from handlers.printer import keyboards, texts
from handlers.printer.callbacks import (
    ExpenseMethodCallback,
    ExpensesAction,
    ExpensesCallback,
    PrinterAction,
    PrinterCallback,
)
from handlers.printer.states import AddExpense
from services.expenses import add_printer_expense
from utils.telegram import edit_callback_message, edit_prompt, safe_delete

router = Router(name="printer.expenses")

# Больше строк в одно сообщение Telegram (лимит 4096 символов) не поместится.
EXPENSES_ON_SCREEN = 30


class ExpenseParseError(ValueError):
    """Пользователь ввёл расход в неверном формате. Текст - сообщение для него."""


def parse_expense(text: str) -> tuple[str, int]:
    """«Бумага 500 лист. 500» -> («Бумага 500 лист.», 500)."""
    parts = text.strip().rsplit(maxsplit=1)
    if len(parts) != 2:
        raise ExpenseParseError(texts.EXPENSE_FORMAT_ERROR)

    description, amount_text = parts
    try:
        amount = int(amount_text)
    except ValueError:
        raise ExpenseParseError(texts.EXPENSE_AMOUNT_ERROR) from None
    if amount <= 0:
        raise ExpenseParseError(texts.EXPENSE_AMOUNT_ERROR)

    return description, amount


@router.callback_query(PrinterCallback.filter(F.action == PrinterAction.EXPENSES))
async def show_expenses(callback: CallbackQuery, db: Database) -> None:
    expenses = await expenses_repo.get_recent(db.conn, EXPENSES_ON_SCREEN)
    total_count = await expenses_repo.count(db.conn)

    await edit_callback_message(
        callback,
        texts.expenses_table(expenses, total_count),
        keyboards.expenses_menu(),
    )
    await callback.answer()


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
    await state.update_data(expense_description=description, expense_amount=amount)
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
    amount: int = data["expense_amount"]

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
