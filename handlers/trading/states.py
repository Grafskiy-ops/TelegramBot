"""Состояния диалога раздела «Трейдинг».

Имена классов должны быть уникальными во всём боте (см. handlers/finance/states.py).
"""

from aiogram.fsm.state import State, StatesGroup


class AddResult(StatesGroup):
    waiting_for_value = State()


class TradingStatsPeriod(StatesGroup):
    waiting_for_range = State()


class TradingAnalyticsPeriod(StatesGroup):
    waiting_for_range = State()


class EditResult(StatesGroup):
    waiting_for_value = State()
    waiting_for_date = State()
