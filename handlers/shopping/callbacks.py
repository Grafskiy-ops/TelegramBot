"""Данные, которые «зашиты» в inline-кнопки раздела «Список покупок»."""

from enum import StrEnum

from aiogram.filters.callback_data import CallbackData


class ShopAction(StrEnum):
    MENU = "menu"  # вернуться в меню раздела
    CLOSE = "close"  # закрыть (удалить) меню
    ADD = "add"  # «Добавить товар»: подсказка о вводе
    PICK = "pick"  # выбор товара из базы
    DELETE = "del"  # список для удаления
    BOUGHT = "bought"  # отметка купленного
    UNBOUGHT = "unb"  # список купленных: снять отметку «куплено»
    FINISH = "fin"  # «Завершить» покупку
    PRICES = "prices"  # начать ввод цен
    CONTINUE = "cont"  # закончить без ввода цен
    SKIP = "skip"  # пропустить цену товара
    SHOW = "show"  # показать список
    HISTORY = "hist"  # история цен
    RECEIPTS = "rcpt"  # чеки


class ShopCallback(CallbackData, prefix="shop"):
    """Переход на экран раздела (page - страница с нуля, если экран листается)."""

    action: ShopAction
    page: int = 0


class ItemAction(StrEnum):
    PICK = "pick"  # добавить в список товар из базы (item_id = id товара)
    BUY = "buy"  # отметить купленным
    UNBUY = "unbuy"  # снять отметку «куплено»
    ASK_DELETE = "ask"  # спросить подтверждение удаления
    DELETE = "del"  # удалить после подтверждения


class ShopItemCallback(CallbackData, prefix="shop_i"):
    """Действие над товаром; page - страница списка, с которой пришли."""

    action: ItemAction
    item_id: int
    page: int = 0


class ReceiptLevel(StrEnum):
    YEARS = "y"
    MONTHS = "m"
    DAYS = "d"
    VIEW = "v"


class ReceiptCallback(CallbackData, prefix="shop_r"):
    """Навигация по чекам: год -> месяц -> дата -> чек."""

    level: ReceiptLevel
    year: int = 0
    month: int = 0
    day: int = 0
    page: int = 0  # страница чека (только для level=VIEW)


class ReceiptItemAction(StrEnum):
    OPEN = "o"  # карточка строки чека
    EDIT = "e"  # изменить цену
    CLEAR = "c"  # убрать цену (товар остаётся в чеке)
    ASK_DELETE = "a"  # спросить подтверждение удаления строки
    DELETE = "d"  # удалить строку из чека


class ReceiptItemCallback(CallbackData, prefix="shop_ri"):
    """Действие над строкой чека; page - страница чека, с которой пришли."""

    action: ReceiptItemAction
    item_id: int
    page: int = 0
