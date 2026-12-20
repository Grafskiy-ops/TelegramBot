"""Состояния диалога раздела «Принтер».

Имена классов должны быть уникальными во всём боте (см. handlers/finance/states.py).
"""

from aiogram.fsm.state import State, StatesGroup


class AddPerson(StatesGroup):
    waiting_for_name = State()


class AddWork(StatesGroup):
    waiting_for_file = State()
    waiting_for_price = State()  # цена работы или листа (если включён ручной ввод)


class AddExpense(StatesGroup):
    waiting_for_text = State()
    waiting_for_method = State()  # наличные или безнал (выбирается кнопкой)


class ChangePricePerPage(StatesGroup):
    waiting_for_price = State()


class PayWork(StatesGroup):
    waiting_for_amount = State()  # сколько клиент заплатил за работу


class RenamePerson(StatesGroup):
    waiting_for_name = State()


class PayDebt(StatesGroup):
    waiting_for_amount = State()  # сколько клиент заплатил в счёт долга (или авансом)


class EditExpense(StatesGroup):
    waiting_for_text = State()  # новое «описание сумма» для расхода
