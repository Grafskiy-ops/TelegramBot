"""Данные, которые «зашиты» в inline-кнопки раздела «Принтер».

Для действий используем Enum: опечатку в строке "remvoe" Python не заметит,
а в WorkAction.REMVOE редактор сразу подчеркнёт.
"""

from enum import StrEnum

from aiogram.filters.callback_data import CallbackData

from database.models import PaymentMethod


class PrinterAction(StrEnum):
    MENU = "menu"  # вернуться в меню принтера
    CLOSE = "close"  # закрыть (удалить) меню
    ADD_WORK = "add_work"
    ALL_WORKS = "works"
    ALL_PEOPLE = "people"
    EXPENSES = "expenses"
    STATISTICS = "stats"
    SETTINGS = "settings"


class PrinterCallback(CallbackData, prefix="printer"):
    action: PrinterAction


class WorkFilter(StrEnum):
    """Какие работы показывает список (PERSON - работы одного клиента в его карточке)."""

    ALL = "all"
    UNPRINTED = "unp"  # не распечатаны
    UNPAID = "unpd"  # не оплачены
    PERSON = "per"


class PeopleFilter(StrEnum):
    ALL = "all"
    DEBT = "debt"  # только с долгом


class WorksListCallback(CallbackData, prefix="wl"):
    """Страница списка работ с фильтром (page - с нуля)."""

    flt: WorkFilter = WorkFilter.ALL
    page: int = 0


class PeopleListCallback(CallbackData, prefix="pl"):
    """Страница списка пользователей с фильтром."""

    flt: PeopleFilter = PeopleFilter.ALL
    page: int = 0


class OwnersCallback(CallbackData, prefix="po"):
    """Страница выбора владельца для новой работы."""

    page: int = 0


class PersonAction(StrEnum):
    NEW = "new"  # создать нового пользователя
    PICK = "pick"  # выбрать владельца для новой работы
    OPEN = "open"  # открыть карточку пользователя
    REMOVE = "remove"  # спросить подтверждение удаления
    REMOVE_YES = "remove_yes"  # подтверждение получено, удалить
    RENAME = "rename"  # ввести новое имя
    PAY_WORKS = "pay_works"  # «Оплачены все работы»
    DELETE_WORKS = "del_works"  # «Удалить все работы»: спросить подтверждение
    DELETE_WORKS_YES = "del_works_yes"  # подтверждение получено, удалить
    PAY_DEBT = "pay_debt"  # «Оплачен долг»: выбор «Ввести сумму» / «Продолжить»
    DEBT_ENTER = "debt_enter"  # ввести, сколько клиент заплатил
    DEBT_CONTINUE = "debt_cont"  # продолжить: закрыть весь долг


class PersonCallback(CallbackData, prefix="person"):
    """page - страница списка работ в карточке пользователя."""

    action: PersonAction
    person_id: int = 0
    page: int = 0


class PersonPayKind(StrEnum):
    WORKS = "w"  # оплата всех работ
    DEBT = "d"  # оплата долга (или аванс)


class PersonPayCallback(CallbackData, prefix="pperson_pay"):
    """Выбран способ оплаты (или подтверждение, если деньги принимать не нужно).

    amount: сколько принимается, в копейках (-1: весь долг; для оплаты работ не используется).
    method UNSPECIFIED - способ не нужен (всё закрывается предоплатой).
    """

    kind: PersonPayKind
    person_id: int
    method: PaymentMethod = PaymentMethod.UNSPECIFIED
    amount: int = -1


class WorkAction(StrEnum):
    OPEN = "open"
    PAID = "paid"  # «Оплачена»: выбор «Ввести сумму» или «Продолжить»
    PAY_ENTER = "pay_enter"  # ввести, сколько клиент заплатил
    PAY_CONTINUE = "pay_continue"  # продолжить: оплатить столько, сколько нужно
    UNPAY = "unpay"  # отменить оплату
    PRINTED = "printed"
    UNPRINT = "unprint"  # снять статус «Распечатана»
    SEND = "send"
    REMOVE = "remove"  # спросить подтверждение удаления
    REMOVE_YES = "remove_yes"  # подтверждение получено, удалить


class WorkCallback(CallbackData, prefix="work"):
    """flt и page помнят, из какого списка открыли работу (кнопка «Назад»)."""

    action: WorkAction
    work_id: int
    flt: WorkFilter = WorkFilter.ALL
    page: int = 0


class PayMethodCallback(CallbackData, prefix="work_pay"):
    """Выбран способ оплаты работы: теперь можно отметить её оплаченной.

    amount: сколько денег принимается сейчас, в копейках (-1: сколько нужно для закрытия работы).
    """

    work_id: int
    method: PaymentMethod
    amount: int = -1
    flt: WorkFilter = WorkFilter.ALL
    page: int = 0


class ExpensesAction(StrEnum):
    ADD = "add"
    LIST = "list"  # страница списка расходов
    OPEN = "open"  # карточка расхода
    EDIT = "edit"  # изменить описание и сумму
    REMOVE = "remove"  # спросить подтверждение удаления
    REMOVE_YES = "remove_yes"  # подтверждение получено, удалить


class ExpensesCallback(CallbackData, prefix="expenses"):
    """page - страница списка расходов, с которой пришли."""

    action: ExpensesAction
    expense_id: int = 0
    page: int = 0


class ExpenseMethodCallback(CallbackData, prefix="exp_method"):
    """Выбран способ оплаты расхода принтера."""

    method: PaymentMethod


class SettingsAction(StrEnum):
    TOGGLE_WORK_PRICE = "work"  # переключатель «цена работы вручную»
    TOGGLE_SHEET_PRICE = "sheet"  # переключатель «цена листа вручную»
    CHANGE_PRICE = "price"  # изменить цену за лист


class SettingsCallback(CallbackData, prefix="pset"):
    action: SettingsAction
