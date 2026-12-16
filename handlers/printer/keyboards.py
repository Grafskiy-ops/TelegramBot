from collections.abc import Sequence

from aiogram.types import InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from database.models import Person, PrinterSettings, Work
from handlers.printer.callbacks import (
    ExpenseMethodCallback,
    ExpensesAction,
    ExpensesCallback,
    PayMethodCallback,
    PersonAction,
    PersonCallback,
    PrinterAction,
    PrinterCallback,
    SettingsAction,
    SettingsCallback,
    WorkAction,
    WorkCallback,
)
from utils.payment import METHOD_LABELS, SELECTABLE_METHODS

# Клавиатуры только рисуют кнопки из переданных данных.
# В базу они не ходят: это делают хендлеры.


def _back_button(builder: InlineKeyboardBuilder) -> None:
    """Кнопка «Назад» -> меню принтера."""
    builder.button(
        text="🔙 Назад",
        callback_data=PrinterCallback(action=PrinterAction.MENU).pack(),
    )


def printer_menu() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()

    buttons = (
        ("📄 Добавить работу", PrinterAction.ADD_WORK),
        ("📋 Все работы", PrinterAction.ALL_WORKS),
        ("👤 Все пользователи", PrinterAction.ALL_PEOPLE),
        ("💰 Расходы", PrinterAction.EXPENSES),
        ("📊 Статистика", PrinterAction.STATISTICS),
        ("⚙️ Настройки", PrinterAction.SETTINGS),
        ("🔙 Назад", PrinterAction.CLOSE),
    )
    for text, action in buttons:
        builder.button(text=text, callback_data=PrinterCallback(action=action).pack())

    builder.adjust(1)
    return builder.as_markup()


def back_to_printer_menu() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    _back_button(builder)
    return builder.as_markup()


def _people_buttons(
    builder: InlineKeyboardBuilder, people: Sequence[Person], action: PersonAction
) -> None:
    for person in people:
        builder.button(
            text=f"👤 {person.name}",
            callback_data=PersonCallback(action=action, person_id=person.id).pack(),
        )


def owner_picker(people: Sequence[Person]) -> InlineKeyboardMarkup:
    """Список пользователей для выбора владельца новой работы."""
    builder = InlineKeyboardBuilder()
    _people_buttons(builder, people, PersonAction.PICK)
    builder.button(
        text="➕ Другой",
        callback_data=PersonCallback(action=PersonAction.NEW).pack(),
    )
    _back_button(builder)
    builder.adjust(2)
    return builder.as_markup()


def people_list(people: Sequence[Person]) -> InlineKeyboardMarkup:
    """Список всех пользователей (для просмотра и удаления)."""
    builder = InlineKeyboardBuilder()
    _people_buttons(builder, people, PersonAction.OPEN)
    _back_button(builder)
    builder.adjust(2)
    return builder.as_markup()


def person_card(person: Person) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(
        text="🛑 Удалить",
        callback_data=PersonCallback(
            action=PersonAction.REMOVE, person_id=person.id
        ).pack(),
    )
    # «Назад» из карточки возвращает в список пользователей.
    builder.button(
        text="🔙 Назад",
        callback_data=PrinterCallback(action=PrinterAction.ALL_PEOPLE).pack(),
    )
    builder.adjust(1)
    return builder.as_markup()


def works_list(works: Sequence[Work]) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for work in works:
        builder.button(
            text=f"📝 {work.display_name}",
            callback_data=WorkCallback(action=WorkAction.OPEN, work_id=work.id).pack(),
        )
    _back_button(builder)
    builder.adjust(1)
    return builder.as_markup()


def work_card(work: Work) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()

    def add(text: str, action: WorkAction) -> None:
        builder.button(
            text=text,
            callback_data=WorkCallback(action=action, work_id=work.id).pack(),
        )

    if work.is_paid:
        add("↩️ Отменить оплату", WorkAction.UNPAY)
    else:
        add("💲 Оплачена", WorkAction.PAID)
    if not work.is_printed:
        add("🧾 Распечатана", WorkAction.PRINTED)
    add("📩 Получить работу", WorkAction.SEND)
    add("🛑 Удалить", WorkAction.REMOVE)
    # «Назад» из карточки возвращает в список работ.
    builder.button(
        text="🔙 Назад",
        callback_data=PrinterCallback(action=PrinterAction.ALL_WORKS).pack(),
    )

    builder.adjust(2)
    return builder.as_markup()


def pay_choice(work: Work) -> InlineKeyboardMarkup:
    """После «Оплачена»: ввести, сколько клиент заплатил, или продолжить."""
    builder = InlineKeyboardBuilder()
    builder.button(
        text="✍️ Ввести оплаченную сумму",
        callback_data=WorkCallback(action=WorkAction.PAY_ENTER, work_id=work.id).pack(),
    )
    builder.button(
        text="▶️ Продолжить",
        callback_data=WorkCallback(action=WorkAction.PAY_CONTINUE, work_id=work.id).pack(),
    )
    builder.button(
        text="🔙 Назад",
        callback_data=WorkCallback(action=WorkAction.OPEN, work_id=work.id).pack(),
    )
    builder.adjust(2, 1)
    return builder.as_markup()


def back_to_work(work_id: int) -> InlineKeyboardMarkup:
    """Одна кнопка «Назад» -> карточка работы."""
    builder = InlineKeyboardBuilder()
    builder.button(
        text="🔙 Назад",
        callback_data=WorkCallback(action=WorkAction.OPEN, work_id=work_id).pack(),
    )
    return builder.as_markup()


def pay_method_picker(work: Work, amount: int) -> InlineKeyboardMarkup:
    """Как заплатили (наличные или безнал). amount - сколько денег принимается."""
    builder = InlineKeyboardBuilder()
    for method in SELECTABLE_METHODS:
        builder.button(
            text=METHOD_LABELS[method],
            callback_data=PayMethodCallback(
                work_id=work.id, method=method, amount=amount
            ).pack(),
        )
    # «Назад» возвращает на выбор «Ввести сумму» / «Продолжить».
    builder.button(
        text="🔙 Назад",
        callback_data=WorkCallback(action=WorkAction.PAID, work_id=work.id).pack(),
    )
    builder.adjust(2)
    return builder.as_markup()


def confirm_remove_work(work: Work) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(
        text="🗑 Да, удалить",
        callback_data=WorkCallback(action=WorkAction.REMOVE_YES, work_id=work.id).pack(),
    )
    builder.button(
        text="🔙 Отмена",
        callback_data=WorkCallback(action=WorkAction.OPEN, work_id=work.id).pack(),
    )
    builder.adjust(1)
    return builder.as_markup()


def confirm_remove_person(person: Person) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(
        text="🗑 Да, удалить",
        callback_data=PersonCallback(
            action=PersonAction.REMOVE_YES, person_id=person.id
        ).pack(),
    )
    builder.button(
        text="🔙 Отмена",
        callback_data=PersonCallback(
            action=PersonAction.OPEN, person_id=person.id
        ).pack(),
    )
    builder.adjust(1)
    return builder.as_markup()


def expense_method_picker() -> InlineKeyboardMarkup:
    """Как заплатили за расход принтера: наличные или безнал."""
    builder = InlineKeyboardBuilder()
    for method in SELECTABLE_METHODS:
        builder.button(
            text=METHOD_LABELS[method],
            callback_data=ExpenseMethodCallback(method=method).pack(),
        )
    _back_button(builder)
    builder.adjust(2)
    return builder.as_markup()


def settings_menu(settings: PrinterSettings) -> InlineKeyboardMarkup:
    def mark(enabled: bool) -> str:
        return "🟢 вкл" if enabled else "⚪ выкл"

    builder = InlineKeyboardBuilder()
    builder.button(
        text=f"💵 Цена работы вручную: {mark(settings.manual_work_price)}",
        callback_data=SettingsCallback(action=SettingsAction.TOGGLE_WORK_PRICE).pack(),
    )
    builder.button(
        text=f"📄 Цена листа вручную: {mark(settings.manual_sheet_price)}",
        callback_data=SettingsCallback(action=SettingsAction.TOGGLE_SHEET_PRICE).pack(),
    )
    builder.button(
        text="✏️ Изменить цену за лист",
        callback_data=SettingsCallback(action=SettingsAction.CHANGE_PRICE).pack(),
    )
    _back_button(builder)
    builder.adjust(1)
    return builder.as_markup()


def back_to_settings() -> InlineKeyboardMarkup:
    """Одна кнопка «Назад» -> настройки принтера."""
    builder = InlineKeyboardBuilder()
    builder.button(
        text="🔙 Назад",
        callback_data=PrinterCallback(action=PrinterAction.SETTINGS).pack(),
    )
    return builder.as_markup()


def expenses_menu() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(
        text="➕ Добавить расход",
        callback_data=ExpensesCallback(action=ExpensesAction.ADD).pack(),
    )
    _back_button(builder)
    builder.adjust(1)
    return builder.as_markup()
