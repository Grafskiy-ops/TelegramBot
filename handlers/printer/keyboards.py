from collections.abc import Callable, Sequence
from decimal import Decimal

from aiogram.types import InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from database.models import Expense, Person, PrinterSettings, Work
from database.money import to_cents
from handlers.printer.callbacks import (
    ExpenseMethodCallback,
    ExpensesAction,
    ExpensesCallback,
    OwnersCallback,
    PayMethodCallback,
    PeopleFilter,
    PeopleListCallback,
    PersonAction,
    PersonCallback,
    PersonPayCallback,
    PersonPayKind,
    PrinterAction,
    PrinterCallback,
    SettingsAction,
    SettingsCallback,
    WorkAction,
    WorkCallback,
    WorkFilter,
    WorksListCallback,
)
from handlers.printer.texts import PEOPLE_FILTER_TITLES, WORK_FILTER_TITLES
from services.pagination import Page
from services.people import PersonOverview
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


NUMBERS_PER_ROW = 5


def _nav(page: Page, make_callback: Callable[[int], str]) -> tuple[str | None, str | None]:
    """Колбэки стрелок «◀️ / ▶️» (None, если в эту сторону листать некуда)."""
    prev_cb = make_callback(page.page - 1) if page.page > 0 else None
    next_cb = make_callback(page.page + 1) if page.page < page.pages - 1 else None
    return prev_cb, next_cb


def _paged_keyboard(
    *,
    first_number: int,
    record_callbacks: Sequence[str],
    prev_callback: str | None,
    next_callback: str | None,
    filters: Sequence[tuple[str, str]] = (),
    actions: Sequence[tuple[str, str]] = (),
    back_text: str = "🔙 Назад",
    back_callback: str,
) -> InlineKeyboardMarkup:
    """Нумерованные кнопки записей (по 5 в ряд), стрелки листания, ряд фильтров,
    затем кнопки действий (по две в ряд) и «Назад».

    Номер на кнопке нужен только пользователю: в callback зашит настоящий id.
    """
    builder = InlineKeyboardBuilder()
    sizes: list[int] = []

    for offset, callback_data in enumerate(record_callbacks):
        builder.button(text=str(first_number + offset), callback_data=callback_data)
    count = len(record_callbacks)
    sizes += [NUMBERS_PER_ROW] * (count // NUMBERS_PER_ROW)
    if count % NUMBERS_PER_ROW:
        sizes.append(count % NUMBERS_PER_ROW)

    nav = 0
    if prev_callback is not None:
        builder.button(text="◀️", callback_data=prev_callback)
        nav += 1
    if next_callback is not None:
        builder.button(text="▶️", callback_data=next_callback)
        nav += 1
    if nav:
        sizes.append(nav)

    for text, callback_data in filters:
        builder.button(text=text, callback_data=callback_data)
    if filters:
        sizes.append(len(filters))

    for text, callback_data in actions:
        builder.button(text=text, callback_data=callback_data)
    sizes += [2] * (len(actions) // 2)
    if len(actions) % 2:
        sizes.append(1)

    builder.button(text=back_text, callback_data=back_callback)
    sizes.append(1)
    builder.adjust(*sizes)
    return builder.as_markup()


def owner_picker(page: Page[Person]) -> InlineKeyboardMarkup:
    """Список пользователей для выбора владельца новой работы (по 10 на странице)."""
    builder = InlineKeyboardBuilder()
    for person in page.items:
        builder.button(
            text=f"👤 {person.name}",
            callback_data=PersonCallback(
                action=PersonAction.PICK, person_id=person.id
            ).pack(),
        )
    sizes = [2] * (len(page.items) // 2) + [len(page.items) % 2]

    prev_cb, next_cb = _nav(page, lambda p: OwnersCallback(page=p).pack())
    nav = 0
    if prev_cb is not None:
        builder.button(text="◀️", callback_data=prev_cb)
        nav += 1
    if next_cb is not None:
        builder.button(text="▶️", callback_data=next_cb)
        nav += 1
    sizes.append(nav)

    builder.button(
        text="➕ Другой",
        callback_data=PersonCallback(action=PersonAction.NEW).pack(),
    )
    _back_button(builder)
    sizes.append(2)
    builder.adjust(*[size for size in sizes if size])
    return builder.as_markup()


def people_list(page: Page[Person], flt: PeopleFilter) -> InlineKeyboardMarkup:
    """Нумерованный список пользователей с фильтрами «Все» / «С долгом»."""
    prev_cb, next_cb = _nav(
        page, lambda p: PeopleListCallback(flt=flt, page=p).pack()
    )
    filters = [
        (
            ("• " if flt is option else "") + title,
            PeopleListCallback(flt=option, page=0).pack(),
        )
        for option, title in PEOPLE_FILTER_TITLES.items()
    ]
    return _paged_keyboard(
        first_number=page.first_number,
        record_callbacks=[
            PersonCallback(action=PersonAction.OPEN, person_id=person.id).pack()
            for person in page.items
        ],
        prev_callback=prev_cb,
        next_callback=next_cb,
        filters=filters,
        back_callback=PrinterCallback(action=PrinterAction.MENU).pack(),
    )


def person_card(overview: PersonOverview, page: Page[Work]) -> InlineKeyboardMarkup:
    """Карточка пользователя: номера его работ и действия."""
    person = overview.person

    def person_cb(action: PersonAction, page_number: int = 0) -> str:
        return PersonCallback(
            action=action, person_id=person.id, page=page_number
        ).pack()

    prev_cb, next_cb = _nav(
        page, lambda p: person_cb(PersonAction.OPEN, p)
    )
    actions = [
        ("📄 Добавить работу", person_cb(PersonAction.PICK)),
        ("✏️ Переименовать", person_cb(PersonAction.RENAME)),
        (
            "💵 Оплачен долг" if person.debt > 0 else "💵 Принять аванс",
            person_cb(PersonAction.PAY_DEBT),
        ),
        ("✅ Оплачены все работы", person_cb(PersonAction.PAY_WORKS)),
        ("🗑 Удалить все работы", person_cb(PersonAction.DELETE_WORKS)),
        ("🛑 Удалить", person_cb(PersonAction.REMOVE)),
    ]
    return _paged_keyboard(
        first_number=page.first_number,
        record_callbacks=[
            WorkCallback(
                action=WorkAction.OPEN, work_id=work.id,
                flt=WorkFilter.PERSON, page=page.page,
            ).pack()
            for work in page.items
        ],
        prev_callback=prev_cb,
        next_callback=next_cb,
        actions=actions,
        back_callback=PeopleListCallback().pack(),
    )


def works_list(page: Page[Work], flt: WorkFilter) -> InlineKeyboardMarkup:
    """Нумерованный список работ с фильтрами «Все» / «Не распечатаны» / «Не оплачены»."""
    prev_cb, next_cb = _nav(
        page, lambda p: WorksListCallback(flt=flt, page=p).pack()
    )
    filters = [
        (
            ("• " if flt is option else "") + title,
            WorksListCallback(flt=option, page=0).pack(),
        )
        for option, title in WORK_FILTER_TITLES.items()
    ]
    return _paged_keyboard(
        first_number=page.first_number,
        record_callbacks=[
            WorkCallback(
                action=WorkAction.OPEN, work_id=work.id, flt=flt, page=page.page
            ).pack()
            for work in page.items
        ],
        prev_callback=prev_cb,
        next_callback=next_cb,
        filters=filters,
        back_callback=PrinterCallback(action=PrinterAction.MENU).pack(),
    )


def _work_cb(
    action: WorkAction, work_id: int, flt: WorkFilter, page: int
) -> str:
    return WorkCallback(action=action, work_id=work_id, flt=flt, page=page).pack()


def back_from_work(work: Work, flt: WorkFilter, page: int) -> str:
    """Куда ведёт «Назад» из карточки: в список, откуда открыли, или в карточку клиента."""
    if flt is WorkFilter.PERSON:
        return PersonCallback(
            action=PersonAction.OPEN, person_id=work.person_id, page=page
        ).pack()
    return WorksListCallback(flt=flt, page=page).pack()


def work_card(
    work: Work, flt: WorkFilter = WorkFilter.ALL, page: int = 0
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()

    def add(text: str, action: WorkAction) -> None:
        builder.button(text=text, callback_data=_work_cb(action, work.id, flt, page))

    if work.is_paid:
        add("↩️ Отменить оплату", WorkAction.UNPAY)
    else:
        add("💲 Оплачена", WorkAction.PAID)
    if work.is_printed:
        add("↩️ Снять «Распечатана»", WorkAction.UNPRINT)
    else:
        add("🧾 Распечатана", WorkAction.PRINTED)
    add("📩 Получить работу", WorkAction.SEND)
    add("🛑 Удалить", WorkAction.REMOVE)
    builder.button(text="🔙 Назад", callback_data=back_from_work(work, flt, page))

    builder.adjust(2)
    return builder.as_markup()


def pay_choice(
    work: Work, flt: WorkFilter = WorkFilter.ALL, page: int = 0
) -> InlineKeyboardMarkup:
    """После «Оплачена»: ввести, сколько клиент заплатил, или продолжить."""
    builder = InlineKeyboardBuilder()
    builder.button(
        text="✍️ Ввести оплаченную сумму",
        callback_data=_work_cb(WorkAction.PAY_ENTER, work.id, flt, page),
    )
    builder.button(
        text="▶️ Продолжить",
        callback_data=_work_cb(WorkAction.PAY_CONTINUE, work.id, flt, page),
    )
    builder.button(
        text="🔙 Назад",
        callback_data=_work_cb(WorkAction.OPEN, work.id, flt, page),
    )
    builder.adjust(2, 1)
    return builder.as_markup()


def back_to_work(
    work_id: int, flt: WorkFilter = WorkFilter.ALL, page: int = 0
) -> InlineKeyboardMarkup:
    """Одна кнопка «Назад» -> карточка работы."""
    builder = InlineKeyboardBuilder()
    builder.button(
        text="🔙 Назад",
        callback_data=_work_cb(WorkAction.OPEN, work_id, flt, page),
    )
    return builder.as_markup()


def pay_method_picker(
    work: Work, amount: Decimal, flt: WorkFilter = WorkFilter.ALL, page: int = 0
) -> InlineKeyboardMarkup:
    """Как заплатили (наличные или безнал). amount - сколько денег принимается."""
    builder = InlineKeyboardBuilder()
    for method in SELECTABLE_METHODS:
        builder.button(
            text=METHOD_LABELS[method],
            callback_data=PayMethodCallback(
                work_id=work.id,
                method=method,
                amount=to_cents(amount),
                flt=flt,
                page=page,
            ).pack(),
        )
    # «Назад» возвращает на выбор «Ввести сумму» / «Продолжить».
    builder.button(
        text="🔙 Назад",
        callback_data=_work_cb(WorkAction.PAID, work.id, flt, page),
    )
    builder.adjust(2)
    return builder.as_markup()


def confirm_remove_work(
    work: Work, flt: WorkFilter = WorkFilter.ALL, page: int = 0
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(
        text="🗑 Да, удалить",
        callback_data=_work_cb(WorkAction.REMOVE_YES, work.id, flt, page),
    )
    builder.button(
        text="🔙 Отмена",
        callback_data=_work_cb(WorkAction.OPEN, work.id, flt, page),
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


# ---- Групповые действия в карточке пользователя -------------------------------


def _back_to_person(person_id: int) -> tuple[str, str]:
    return (
        "🔙 Назад",
        PersonCallback(action=PersonAction.OPEN, person_id=person_id).pack(),
    )


def back_to_person(person_id: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    text, callback_data = _back_to_person(person_id)
    builder.button(text=text, callback_data=callback_data)
    return builder.as_markup()


def pay_works_methods(person_id: int, *, need_money: bool) -> InlineKeyboardMarkup:
    """«Оплачены все работы»: способ оплаты (или подтверждение, если всё закрыто предоплатой)."""
    builder = InlineKeyboardBuilder()
    if need_money:
        for method in SELECTABLE_METHODS:
            builder.button(
                text=METHOD_LABELS[method],
                callback_data=PersonPayCallback(
                    kind=PersonPayKind.WORKS, person_id=person_id, method=method
                ).pack(),
            )
    else:
        builder.button(
            text="✅ Подтвердить",
            callback_data=PersonPayCallback(
                kind=PersonPayKind.WORKS, person_id=person_id
            ).pack(),
        )
    text, callback_data = _back_to_person(person_id)
    builder.button(text=text, callback_data=callback_data)
    builder.adjust(2 if need_money else 1, 1)
    return builder.as_markup()


def confirm_delete_all_works(person_id: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(
        text="🗑 Да, удалить все",
        callback_data=PersonCallback(
            action=PersonAction.DELETE_WORKS_YES, person_id=person_id
        ).pack(),
    )
    text, callback_data = _back_to_person(person_id)
    builder.button(text="🔙 Отмена", callback_data=callback_data)
    builder.adjust(1)
    return builder.as_markup()


def pay_debt_choice(person: Person) -> InlineKeyboardMarkup:
    """«Оплачен долг»: ввести сумму или закрыть весь долг («Продолжить»)."""
    builder = InlineKeyboardBuilder()
    builder.button(
        text="✍️ Ввести сумму",
        callback_data=PersonCallback(
            action=PersonAction.DEBT_ENTER, person_id=person.id
        ).pack(),
    )
    sizes = [1]
    if person.debt > 0:
        builder.button(
            text="▶️ Продолжить",
            callback_data=PersonCallback(
                action=PersonAction.DEBT_CONTINUE, person_id=person.id
            ).pack(),
        )
        sizes = [2]
    text, callback_data = _back_to_person(person.id)
    builder.button(text=text, callback_data=callback_data)
    builder.adjust(*sizes, 1)
    return builder.as_markup()


def debt_method_picker(person_id: int, amount: Decimal) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for method in SELECTABLE_METHODS:
        builder.button(
            text=METHOD_LABELS[method],
            callback_data=PersonPayCallback(
                kind=PersonPayKind.DEBT,
                person_id=person_id,
                method=method,
                amount=to_cents(amount),
            ).pack(),
        )
    # «Назад» возвращает на выбор «Ввести сумму» / «Продолжить».
    builder.button(
        text="🔙 Назад",
        callback_data=PersonCallback(
            action=PersonAction.PAY_DEBT, person_id=person_id
        ).pack(),
    )
    builder.adjust(2, 1)
    return builder.as_markup()


def back_to_debt_choice(person_id: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(
        text="🔙 Назад",
        callback_data=PersonCallback(
            action=PersonAction.PAY_DEBT, person_id=person_id
        ).pack(),
    )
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


def expenses_list(page: Page[Expense]) -> InlineKeyboardMarkup:
    """Нумерованный список расходов (по 10 на странице) и «Добавить расход»."""
    prev_cb, next_cb = _nav(
        page,
        lambda p: ExpensesCallback(action=ExpensesAction.LIST, page=p).pack(),
    )
    return _paged_keyboard(
        first_number=page.first_number,
        record_callbacks=[
            ExpensesCallback(
                action=ExpensesAction.OPEN, expense_id=expense.id, page=page.page
            ).pack()
            for expense in page.items
        ],
        prev_callback=prev_cb,
        next_callback=next_cb,
        actions=[
            (
                "➕ Добавить расход",
                ExpensesCallback(action=ExpensesAction.ADD).pack(),
            )
        ],
        back_callback=PrinterCallback(action=PrinterAction.MENU).pack(),
    )


def _expense_cb(action: ExpensesAction, expense_id: int, page: int) -> str:
    return ExpensesCallback(action=action, expense_id=expense_id, page=page).pack()


def expense_card(expense: Expense, page: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(
        text="✏️ Изменить",
        callback_data=_expense_cb(ExpensesAction.EDIT, expense.id, page),
    )
    builder.button(
        text="🛑 Удалить",
        callback_data=_expense_cb(ExpensesAction.REMOVE, expense.id, page),
    )
    builder.button(
        text="🔙 Назад",
        callback_data=ExpensesCallback(action=ExpensesAction.LIST, page=page).pack(),
    )
    builder.adjust(2, 1)
    return builder.as_markup()


def back_to_expense(expense_id: int, page: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(
        text="🔙 Назад",
        callback_data=_expense_cb(ExpensesAction.OPEN, expense_id, page),
    )
    return builder.as_markup()


def confirm_remove_expense(expense_id: int, page: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(
        text="🗑 Да, удалить",
        callback_data=_expense_cb(ExpensesAction.REMOVE_YES, expense_id, page),
    )
    builder.button(
        text="🔙 Отмена",
        callback_data=_expense_cb(ExpensesAction.OPEN, expense_id, page),
    )
    builder.adjust(1)
    return builder.as_markup()
