from collections.abc import Callable, Sequence
from datetime import date

from aiogram.types import InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from database.models import ShoppingCard, ShoppingItem, ShoppingProduct
from handlers.shopping.callbacks import (
    CardAction,
    CardCallback,
    ItemAction,
    ReceiptCallback,
    ReceiptItemAction,
    ReceiptItemCallback,
    ReceiptLevel,
    ShopAction,
    ShopCallback,
    ShopItemCallback,
)
from handlers.shopping.texts import MONTHS
from services.pagination import Page
from utils.keyboards import numbered_list_keyboard

BACK_TEXT = "🔙 Назад"
BUTTON_NAME_LENGTH = 28


def _go(action: ShopAction, page: int = 0) -> str:
    return ShopCallback(action=action, page=page).pack()


def _short(name: str) -> str:
    return name if len(name) <= BUTTON_NAME_LENGTH else name[: BUTTON_NAME_LENGTH - 1] + "…"


def _grid(counts: Sequence[int]) -> list[int]:
    return [c for c in counts if c > 0]


def _nav(page: Page, make_callback: Callable[[int], str]) -> tuple[str | None, str | None]:
    """Колбэки стрелок «◀️ / ▶️» (None, если в эту сторону листать некуда)."""
    prev_cb = make_callback(page.page - 1) if page.page > 0 else None
    next_cb = make_callback(page.page + 1) if page.page < page.pages - 1 else None
    return prev_cb, next_cb


def shopping_menu() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    buttons = (
        ("➕ Добавить товар", ShopAction.ADD),
        ("✏️ Изменить список", ShopAction.EDIT),
        ("🗑 Удалить товар", ShopAction.DELETE),
        ("✅ Отметить купленное", ShopAction.BOUGHT),
        ("📋 Показать список", ShopAction.SHOW),
        ("💲 История цен", ShopAction.HISTORY),
        ("🧾 Чеки", ShopAction.RECEIPTS),
        ("💳 Карты магазина", ShopAction.CARDS),
        (BACK_TEXT, ShopAction.CLOSE),
    )
    for text, action in buttons:
        builder.button(text=text, callback_data=_go(action))
    builder.adjust(1)
    return builder.as_markup()


def back_to_menu() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text=BACK_TEXT, callback_data=_go(ShopAction.MENU))
    return builder.as_markup()


def add_prompt() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text="📋 Выбрать из базы", callback_data=_go(ShopAction.PICK))
    builder.button(text=BACK_TEXT, callback_data=_go(ShopAction.MENU))
    builder.adjust(1)
    return builder.as_markup()


def pick_from_catalog(page: Page[ShoppingProduct]) -> InlineKeyboardMarkup:
    prev_cb, next_cb = _nav(page, lambda p: _go(ShopAction.PICK, p))
    return numbered_list_keyboard(
        first_number=page.first_number,
        record_callbacks=[
            ShopItemCallback(
                action=ItemAction.PICK, item_id=product.id, page=page.page
            ).pack()
            for product in page.items
        ],
        prev_callback=prev_cb,
        next_callback=next_cb,
        back_callback=_go(ShopAction.ADD),
    )


def pick_quantity(product_id: int, page: int) -> InlineKeyboardMarkup:
    """Запрос количества товара из базы: «Добавить один» или «Назад» к списку базы."""
    builder = InlineKeyboardBuilder()
    builder.button(
        text="1️⃣ Добавить один",
        callback_data=ShopItemCallback(
            action=ItemAction.PICK_ONE, item_id=product_id, page=page
        ).pack(),
    )
    builder.button(text=BACK_TEXT, callback_data=_go(ShopAction.PICK, page))
    builder.adjust(1)
    return builder.as_markup()


def edit_list(page: Page[ShoppingItem]) -> InlineKeyboardMarkup:
    prev_cb, next_cb = _nav(page, lambda p: _go(ShopAction.EDIT, p))
    return numbered_list_keyboard(
        first_number=page.first_number,
        record_callbacks=[
            ShopItemCallback(
                action=ItemAction.EDIT, item_id=item.id, page=page.page
            ).pack()
            for item in page.items
        ],
        prev_callback=prev_cb,
        next_callback=next_cb,
        back_callback=_go(ShopAction.MENU),
    )


def back_to_edit_list(page: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text=BACK_TEXT, callback_data=_go(ShopAction.EDIT, page))
    return builder.as_markup()


def delete_list(page: Page[ShoppingItem]) -> InlineKeyboardMarkup:
    prev_cb, next_cb = _nav(page, lambda p: _go(ShopAction.DELETE, p))
    return numbered_list_keyboard(
        first_number=page.first_number,
        record_callbacks=[
            ShopItemCallback(
                action=ItemAction.ASK_DELETE, item_id=item.id, page=page.page
            ).pack()
            for item in page.items
        ],
        prev_callback=prev_cb,
        next_callback=next_cb,
        back_callback=_go(ShopAction.MENU),
    )


def confirm_delete(item_id: int, page: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(
        text="✅ Да, удалить",
        callback_data=ShopItemCallback(
            action=ItemAction.DELETE, item_id=item_id, page=page
        ).pack(),
    )
    builder.button(text="❌ Отмена", callback_data=_go(ShopAction.DELETE, page))
    builder.adjust(2)
    return builder.as_markup()


def bought_list(
    pending: Page[ShoppingItem],
    *,
    last_bought: ShoppingItem | None = None,
    has_bought: bool = False,
) -> InlineKeyboardMarkup:
    """Кнопки с названиями ещё не купленных товаров, ниже «Завершить» и «Назад».

    last_bought - только что отмеченный товар: под списком появляется кнопка
    быстрой отмены. has_bought - есть купленные: можно снять отметку у любого.
    """
    builder = InlineKeyboardBuilder()
    for item in pending.items:
        builder.button(
            text=_short(item.label),
            callback_data=ShopItemCallback(
                action=ItemAction.BUY, item_id=item.id, page=pending.page
            ).pack(),
        )

    prev_cb, next_cb = _nav(pending, lambda p: _go(ShopAction.BOUGHT, p))
    if prev_cb is not None:
        builder.button(text="◀️", callback_data=prev_cb)
    if next_cb is not None:
        builder.button(text="▶️", callback_data=next_cb)

    extras = 0
    if last_bought is not None:
        builder.button(
            text=f"↩️ Вернуть: {_short(last_bought.name)}",
            callback_data=ShopItemCallback(
                action=ItemAction.UNBUY, item_id=last_bought.id, page=pending.page
            ).pack(),
        )
        extras += 1
    if has_bought:
        builder.button(text="↩️ Снять отметку…", callback_data=_go(ShopAction.UNBOUGHT))
        extras += 1
    builder.button(text="🏁 Завершить", callback_data=_go(ShopAction.FINISH))
    builder.button(text=BACK_TEXT, callback_data=_go(ShopAction.MENU))

    count = len(pending.items)
    nav = (prev_cb is not None) + (next_cb is not None)
    builder.adjust(*_grid([2] * (count // 2) + [count % 2] + [nav] + [1] * extras + [2]))
    return builder.as_markup()


def unbought_list(page: Page[ShoppingItem]) -> InlineKeyboardMarkup:
    """Купленные товары с номерами: нажатие возвращает товар в «не купленные»."""
    prev_cb, next_cb = _nav(page, lambda p: _go(ShopAction.UNBOUGHT, p))
    return numbered_list_keyboard(
        first_number=page.first_number,
        record_callbacks=[
            ShopItemCallback(
                action=ItemAction.UNBUY, item_id=item.id, page=page.page
            ).pack()
            for item in page.items
        ],
        prev_callback=prev_cb,
        next_callback=next_cb,
        back_callback=_go(ShopAction.BOUGHT),
    )


def finish_choice() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text="💰 Указать цены", callback_data=_go(ShopAction.PRICES))
    builder.button(text="➡️ Продолжить", callback_data=_go(ShopAction.CONTINUE))
    builder.adjust(1)
    return builder.as_markup()


def skip_price() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text="⏭ Пропустить", callback_data=_go(ShopAction.SKIP))
    return builder.as_markup()


def history(page: Page[ShoppingProduct]) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    prev_cb, next_cb = _nav(page, lambda p: _go(ShopAction.HISTORY, p))
    if prev_cb is not None:
        builder.button(text="◀️", callback_data=prev_cb)
    if next_cb is not None:
        builder.button(text="▶️", callback_data=next_cb)
    builder.button(text=BACK_TEXT, callback_data=_go(ShopAction.MENU))
    nav = (prev_cb is not None) + (next_cb is not None)
    builder.adjust(*_grid([nav, 1]))
    return builder.as_markup()


# ---- Чеки -----------------------------------------------------------------------


def _receipt_callback(level: ReceiptLevel, day: date | None = None, *, year: int = 0, month: int = 0) -> str:
    if day is not None:
        return ReceiptCallback(
            level=level, year=day.year, month=day.month, day=day.day
        ).pack()
    return ReceiptCallback(level=level, year=year, month=month).pack()


def receipt_years(years: Sequence[int]) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for year in years:
        builder.button(
            text=str(year), callback_data=_receipt_callback(ReceiptLevel.MONTHS, year=year)
        )
    builder.button(text=BACK_TEXT, callback_data=_go(ShopAction.MENU))
    builder.adjust(*_grid([3] * (len(years) // 3) + [len(years) % 3] + [1]))
    return builder.as_markup()


def receipt_months(
    year: int, months: Sequence[int], *, back_callback: str
) -> InlineKeyboardMarkup:
    """Кнопки только тех месяцев, в которых есть чеки (по 3 в ряд)."""
    builder = InlineKeyboardBuilder()
    for month in months:
        builder.button(
            text=MONTHS[month - 1],
            callback_data=_receipt_callback(ReceiptLevel.DAYS, year=year, month=month),
        )
    builder.button(text=BACK_TEXT, callback_data=back_callback)
    builder.adjust(*_grid([3] * (len(months) // 3) + [len(months) % 3] + [1]))
    return builder.as_markup()


def receipt_days(days: Sequence[date], *, back_callback: str) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for day in days:
        builder.button(
            text=f"{day:%d.%m.%Y}",
            callback_data=_receipt_callback(ReceiptLevel.VIEW, day),
        )
    builder.button(text=BACK_TEXT, callback_data=back_callback)
    builder.adjust(*_grid([3] * (len(days) // 3) + [len(days) % 3] + [1]))
    return builder.as_markup()


def receipt_back_callback(level: ReceiptLevel, year: int = 0, month: int = 0) -> str:
    """Колбэк «Назад» на выбранный уровень чеков (для хендлеров)."""
    return _receipt_callback(level, year=year, month=month)


def menu_back_callback() -> str:
    return _go(ShopAction.MENU)


def receipt_view(
    day: date, page: Page[ShoppingItem], *, back_callback: str
) -> InlineKeyboardMarkup:
    """Номера строк чека (правка цены), стрелки листания и «Назад» к датам."""

    def view(page_number: int) -> str:
        return ReceiptCallback(
            level=ReceiptLevel.VIEW,
            year=day.year, month=day.month, day=day.day, page=page_number,
        ).pack()

    prev_cb, next_cb = _nav(page, view)
    return numbered_list_keyboard(
        first_number=page.first_number,
        record_callbacks=[
            ReceiptItemCallback(
                action=ReceiptItemAction.OPEN, item_id=item.id, page=page.page
            ).pack()
            for item in page.items
        ],
        prev_callback=prev_cb,
        next_callback=next_cb,
        back_callback=back_callback,
    )


def _receipt_item_cb(action: ReceiptItemAction, item_id: int, page: int) -> str:
    return ReceiptItemCallback(action=action, item_id=item_id, page=page).pack()


def receipt_item_card(item: ShoppingItem, page: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(
        text="✏️ Изменить цену",
        callback_data=_receipt_item_cb(ReceiptItemAction.EDIT, item.id, page),
    )
    if item.price is not None:
        builder.button(
            text="🚫 Убрать цену",
            callback_data=_receipt_item_cb(ReceiptItemAction.CLEAR, item.id, page),
        )
    builder.button(
        text="🗑 Удалить строку",
        callback_data=_receipt_item_cb(ReceiptItemAction.ASK_DELETE, item.id, page),
    )
    builder.button(text=BACK_TEXT, callback_data=back_to_receipt_cb(item, page))
    builder.adjust(1)
    return builder.as_markup()


def back_to_receipt_cb(item: ShoppingItem, page: int) -> str:
    day = item.bought_at.date() if item.bought_at else item.added_at.date()
    return ReceiptCallback(
        level=ReceiptLevel.VIEW,
        year=day.year, month=day.month, day=day.day, page=page,
    ).pack()


def back_to_receipt_item(item_id: int, page: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(
        text=BACK_TEXT,
        callback_data=_receipt_item_cb(ReceiptItemAction.OPEN, item_id, page),
    )
    return builder.as_markup()


def confirm_receipt_delete(item_id: int, page: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(
        text="✅ Да, удалить",
        callback_data=_receipt_item_cb(ReceiptItemAction.DELETE, item_id, page),
    )
    builder.button(
        text="❌ Отмена",
        callback_data=_receipt_item_cb(ReceiptItemAction.OPEN, item_id, page),
    )
    builder.adjust(2)
    return builder.as_markup()


# ---- Карты магазина ---------------------------------------------------------------


def cards_menu(cards: Sequence[ShoppingCard]) -> InlineKeyboardMarkup:
    """Кнопки с названиями карт (по две в ряд), ниже «Добавить карту» и «Назад»."""
    builder = InlineKeyboardBuilder()
    for card in cards:
        builder.button(
            text=_short(card.name),
            callback_data=CardCallback(action=CardAction.OPEN, card_id=card.id).pack(),
        )
    builder.button(text="➕ Добавить карту", callback_data=_go(ShopAction.ADD_CARD))
    builder.button(text=BACK_TEXT, callback_data=_go(ShopAction.MENU))
    count = len(cards)
    builder.adjust(*_grid([2] * (count // 2) + [count % 2] + [1, 1]))
    return builder.as_markup()


def back_to_cards() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text=BACK_TEXT, callback_data=_go(ShopAction.CARDS))
    return builder.as_markup()


def card_actions(card_id: int) -> InlineKeyboardMarkup:
    """Кнопки под присланной картинкой карты."""
    builder = InlineKeyboardBuilder()
    builder.button(
        text="🗑 Удалить карту",
        callback_data=CardCallback(action=CardAction.ASK_DELETE, card_id=card_id).pack(),
    )
    builder.button(
        text="✖️ Закрыть",
        callback_data=CardCallback(action=CardAction.CLOSE, card_id=card_id).pack(),
    )
    builder.adjust(2)
    return builder.as_markup()


def confirm_card_delete(card_id: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(
        text="✅ Да, удалить",
        callback_data=CardCallback(action=CardAction.DELETE, card_id=card_id).pack(),
    )
    builder.button(
        text="❌ Отмена",
        callback_data=CardCallback(action=CardAction.CANCEL, card_id=card_id).pack(),
    )
    builder.adjust(2)
    return builder.as_markup()
