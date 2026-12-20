"""Состояния диалога раздела «Список покупок».

Имена групп должны быть уникальными во всём боте (см. handlers/__init__.py).
"""

from aiogram.fsm.state import State, StatesGroup


class ShoppingAddItems(StatesGroup):
    waiting_for_names = State()  # ждём названия товаров


class ShoppingSetPrice(StatesGroup):
    waiting_for_price = State()  # ждём цену очередного купленного товара


class ShoppingEditReceiptPrice(StatesGroup):
    waiting_for_price = State()  # ждём новую цену строки чека
