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


class ShoppingPickQuantity(StatesGroup):
    waiting_for_quantity = State()  # ждём количество товара, выбранного из базы


class ShoppingEditQuantity(StatesGroup):
    waiting_for_quantity = State()  # ждём новое количество позиции списка


class ShoppingAddCard(StatesGroup):
    waiting_for_image = State()  # ждём картинку со штрихкодом карты
    waiting_for_name = State()  # ждём название карты
