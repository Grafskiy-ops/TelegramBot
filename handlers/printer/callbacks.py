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


class PersonAction(StrEnum):
    NEW = "new"  # создать нового пользователя
    PICK = "pick"  # выбрать владельца для новой работы
    OPEN = "open"  # открыть карточку пользователя
    REMOVE = "remove"  # спросить подтверждение удаления
    REMOVE_YES = "remove_yes"  # подтверждение получено, удалить


class PersonCallback(CallbackData, prefix="person"):
    action: PersonAction
    person_id: int = 0


class WorkAction(StrEnum):
    OPEN = "open"
    PAID = "paid"  # «Оплачена»: выбор «Ввести сумму» или «Продолжить»
    PAY_ENTER = "pay_enter"  # ввести, сколько клиент заплатил
    PAY_CONTINUE = "pay_continue"  # продолжить: оплатить столько, сколько нужно
    UNPAY = "unpay"  # отменить оплату
    PRINTED = "printed"
    SEND = "send"
    REMOVE = "remove"  # спросить подтверждение удаления
    REMOVE_YES = "remove_yes"  # подтверждение получено, удалить


class WorkCallback(CallbackData, prefix="work"):
    action: WorkAction
    work_id: int


class PayMethodCallback(CallbackData, prefix="work_pay"):
    """Выбран способ оплаты работы: теперь можно отметить её оплаченной.

    amount: сколько денег принимается сейчас (-1: сколько нужно для закрытия работы).
    """

    work_id: int
    method: PaymentMethod
    amount: int = -1


class ExpensesAction(StrEnum):
    ADD = "add"


class ExpensesCallback(CallbackData, prefix="expenses"):
    action: ExpensesAction


class ExpenseMethodCallback(CallbackData, prefix="exp_method"):
    """Выбран способ оплаты расхода принтера."""

    method: PaymentMethod


class SettingsAction(StrEnum):
    TOGGLE_WORK_PRICE = "work"  # переключатель «цена работы вручную»
    TOGGLE_SHEET_PRICE = "sheet"  # переключатель «цена листа вручную»
    CHANGE_PRICE = "price"  # изменить цену за лист


class SettingsCallback(CallbackData, prefix="pset"):
    action: SettingsAction
