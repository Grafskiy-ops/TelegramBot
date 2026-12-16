"""Состояния диалога раздела «Финансы».

ВАЖНО: aiogram строит имя состояния из ИМЕНИ КЛАССА (без модуля), например
"FinanceStatsPeriod:waiting_for_range". Если в двух разделах будут классы с
одинаковым именем, их состояния станут «одним и тем же» и сообщение уйдёт не в
тот раздел. Поэтому имена групп уникальны (при запуске это проверяется).
"""

from aiogram.fsm.state import State, StatesGroup


class AddTransaction(StatesGroup):
    waiting_for_title = State()  # название для категории «Другое»
    waiting_for_amount = State()


class FinanceStatsPeriod(StatesGroup):
    waiting_for_range = State()


class EditTransaction(StatesGroup):
    waiting_for_title = State()  # новое название для категории «Другое»
    waiting_for_amount = State()
    waiting_for_date = State()
