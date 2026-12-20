"""Тексты сообщений раздела «Список покупок»."""

from datetime import date
from decimal import Decimal

from database.models import ShoppingCard, ShoppingItem, ShoppingPrice, ShoppingProduct
from services.numbers import format_number
from services.pagination import Page
from services.shopping import (
    MAX_CARD_NAME_LENGTH,
    MAX_CARDS,
    MAX_NAME_LENGTH,
    Receipt,
)
from utils.text import esc

SHOPPING_MENU = "🛒 Раздел 'Список покупок'\n\nВыберите что хотите сделать."

MONTHS = (
    "Январь", "Февраль", "Март", "Апрель", "Май", "Июнь",
    "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь",
)

# Лимит Telegram - 4096 символов; берём с запасом для заголовка и подсказок.
_LIST_LIMIT = 3300


def menu(notice: str | None = None) -> str:
    return f"{notice}\n\n{SHOPPING_MENU}" if notice else SHOPPING_MENU


def _page_line(page: Page) -> str:
    return f"\n\nСтраница {page.page + 1} из {page.pages}" if page.pages > 1 else ""


def price_range(low: Decimal | None, high: Decimal | None) -> str:
    """Минимальная и максимальная цена: «80–95»; одна цена - «80»; нет цен - ''."""
    if low is None or high is None:
        return ""
    if low == high:
        return format_number(low)
    return f"{format_number(low)}–{format_number(high)}"


def item_line(number: int, item: ShoppingItem) -> str:
    """«3. Молоко — 80–95»; купленный товар зачёркнут и помечен ✅."""
    name = esc(item.name)
    text = f"{number}. <s>{name}</s> ✅" if item.is_bought else f"{number}. {name}"
    prices = price_range(item.min_price, item.max_price)
    if item.note:
        text += f" — {esc(item.note)}"
        return f"{text} ({prices})" if prices else text
    return f"{text} — {prices}" if prices else text


def _limited(lines: list[str]) -> str:
    """Склеивает строки; если не помещаются в сообщение, хвост заменяется «…и ещё N»."""
    out: list[str] = []
    length = 0
    for index, line in enumerate(lines):
        if length + len(line) + 1 > _LIST_LIMIT:
            out.append(f"…и ещё {len(lines) - index}")
            break
        out.append(line)
        length += len(line) + 1
    return "\n".join(out)


def _items_block(items: list[ShoppingItem]) -> str:
    return _limited([item_line(n, item) for n, item in enumerate(items, 1)])


# ---- Показать список ------------------------------------------------------------


def show_list(items: list[ShoppingItem]) -> str:
    if not items:
        return "📋 Список покупок\n\nСписок пока пуст."
    text = f"📋 Список покупок\n\n{_items_block(items)}\n\nВсего товаров: {len(items)}"
    return text


# ---- Добавление -----------------------------------------------------------------

ADD_PROMPT = (
    "➕ Добавление товара\n\n"
    "Отправьте название товара. Количество можно указать через тире: «Молоко — 2 шт»."
)

NAMES_EMPTY = (
    "❌ Не нашёл названий товаров.\n\n"
    "Отправьте текстом название товара. Несколько товаров — каждый с новой строки "
    "(или через «;» или запятую).\n\n"
    "Например:\n"
    "<blockquote>Молоко 2,5%\nХлеб — 2 шт\nСыр</blockquote>"
)


def add_result(added: list[str], existing: list[str], too_long: list[str]) -> str:
    lines: list[str] = []
    if added:
        lines.append("✅ Добавлено: " + ", ".join(esc(n) for n in added))
    if existing:
        lines.append("ℹ️ Уже в списке: " + ", ".join(esc(n) for n in existing))
    if too_long:
        lines.append(
            f"❌ Слишком длинное название (максимум {MAX_NAME_LENGTH} символов): "
            + ", ".join(esc(n) for n in too_long)
        )
    return "\n".join(lines)


def with_notice(notice: str | None, text: str) -> str:
    return f"{notice}\n\n{text}" if notice else text


def pick_from_catalog(
    page: Page[ShoppingProduct], notice: str | None = None
) -> str:
    if page.total == 0:
        body = (
            "📋 Выбор из базы\n\n"
            "В базе нет товаров, которых ещё нет в списке."
        )
        return with_notice(notice, body)

    lines = []
    for number, product in enumerate(page.items, page.first_number):
        line = f"{number}. {esc(product.name)}"
        prices = price_range(product.min_price, product.max_price)
        lines.append(f"{line} — {prices}" if prices else line)
    body = (
        "📋 Выбор из базы\n\n"
        + "\n".join(lines)
        + _page_line(page)
    )
    return with_notice(notice, body)


def ask_pick_quantity(product: ShoppingProduct) -> str:
    lines = ["📋 Выбор из базы", "", f"<b>{esc(product.name)}</b>"]
    prices = price_range(product.min_price, product.max_price)
    if prices:
        lines.append(f"Цены в базе (за единицу): {prices}")
    lines += [
        "",
        "Сколько нужно? Введите количество: 3, 1,5 кг или 2 уп "
        "(без единицы — штуки). Или нажмите «Добавить один».",
    ]
    return "\n".join(lines)


QUANTITY_ERROR = (
    "❌ Не удалось распознать количество. Введите положительное число, до трёх знаков "
    "после запятой, при желании с единицей: 3, 1,5 кг или 2 уп.\n\n"
)


def added_with_quantity(name: str, note: str | None) -> str:
    return f"{name} ({note})" if note else name


# ---- Изменение количества ----------------------------------------------------------


def edit_list(page: Page[ShoppingItem], notice: str | None = None) -> str:
    if page.total == 0:
        return with_notice(notice, "✏️ Изменение списка\n\nСписок пуст, менять нечего.")
    lines = [item_line(n, i) for n, i in enumerate(page.items, page.first_number)]
    body = (
        "✏️ Изменение списка\n\n"
        + "\n".join(lines)
        + "\n\nНажмите номер товара, чтобы изменить его количество."
        + _page_line(page)
    )
    return with_notice(notice, body)


def _quantity_text(item: ShoppingItem) -> str:
    return item.note or format_number(item.quantity)


def ask_quantity(item: ShoppingItem) -> str:
    return (
        "✏️ Изменение количества\n\n"
        f"<b>{esc(item.name)}</b>\n"
        f"Сейчас: {esc(_quantity_text(item))}\n\n"
        "Введите новое количество: 3, 1,5 кг или 2 уп (без единицы — штуки или "
        "та же единица, что была)."
    )


def quantity_changed(item_name: str, note: str | None, quantity: Decimal) -> str:
    return (
        f"✅ Количество изменено: {esc(item_name)} — "
        f"{esc(note) if note else format_number(quantity)}"
    )


ITEM_GONE = "Такого товара уже нет в списке."


# ---- Удаление -------------------------------------------------------------------


def delete_list(page: Page[ShoppingItem], notice: str | None = None) -> str:
    if page.total == 0:
        return with_notice(notice, "🗑 Удаление товара\n\nСписок пуст, удалять нечего.")
    lines = [item_line(n, i) for n, i in enumerate(page.items, page.first_number)]
    body = (
        "🗑 Удаление товара\n\n"
        + "\n".join(lines)
        + _page_line(page)
    )
    return with_notice(notice, body)


def confirm_delete(item: ShoppingItem) -> str:
    return (
        "🗑 Удаление товара\n\n"
        f"Удалить «{esc(item.name)}» из списка?"
    )


def item_deleted(name: str) -> str:
    return f"✅ Товар «{esc(name)}» удалён из списка."


# ---- Отметка купленного -----------------------------------------------------------


def bought_screen(
    items: list[ShoppingItem], pending: Page[ShoppingItem], notice: str | None = None
) -> str:
    if not items:
        return "✅ Отметка купленного\n\nСписок пуст, отмечать нечего."
    text = f"✅ Отметка купленного\n\n{_items_block(items)}\n\n"
    if notice:
        text = f"{notice}\n\n{text}"
    if not pending.total:
        text += "Все товары отмечены."
    return text.rstrip() + _page_line(pending)


def unbought_screen(page: Page[ShoppingItem]) -> str:
    if page.total == 0:
        return "↩️ Снять отметку\n\nКупленных товаров нет."
    lines = [item_line(n, i) for n, i in enumerate(page.items, page.first_number)]
    return (
        "↩️ Снять отметку «куплено»\n\n"
        + "\n".join(lines)
        + _page_line(page)
    )


def bought_undone(name: str) -> str:
    return f"↩️ «{esc(name)}» снова не куплен."


def finish_screen(bought: int, total: int) -> str:
    return (
        "🏁 Покупка завершена\n\n"
        f"Куплено: {bought} из {total}.\n\n"
        "Указать цены купленных товаров?"
    )


NOTHING_BOUGHT = "Вы ещё ничего не отметили купленным."


def price_prompt(
    item: ShoppingItem, position: int, total: int, auto_price: Decimal | None
) -> str:
    several = item.quantity != 1
    lines = [f"💰 Цена товара ({position} из {total})", "", f"<b>{esc(item.label)}</b>"]
    prices = price_range(item.min_price, item.max_price)
    if prices:
        lines.append(f"Цены в базе{' (за единицу)' if several else ''}: {prices}")
    if several:
        lines += [
            "",
            f"Введите цену сразу за всё количество ({format_number(item.quantity)}): "
            "в чек пойдёт эта сумма, а в историю цен — цена за одну единицу.",
        ]
    else:
        lines += ["", "Введите цену."]
    return "\n".join(lines)


PRICE_ERROR = (
    "❌ Не удалось распознать цену. Введите положительное число, "
    "до двух знаков после запятой (например, 89 или 89,90).\n\n"
)


def purchase_done(archived: int, left: int) -> str:
    text = f"✅ Покупка оформлена. Убрано из списка: {archived}."
    text += f"\nОсталось в списке: {left}." if left else "\nСписок пуст."
    return text


# ---- История цен -----------------------------------------------------------------

HISTORY_RECORDS_LIMIT = 8


def history(
    page: Page[ShoppingProduct], history_by_product: dict[int, list[ShoppingPrice]]
) -> str:
    if page.total == 0:
        return "💲 История цен\n\nВ базе пока нет товаров."
    blocks = []
    for product in page.items:
        records = history_by_product.get(product.id, [])
        title = f"<b>{esc(product.name)}</b>"
        if not records:
            blocks.append(f"{title} — цен пока нет")
            continue
        shown = records[-HISTORY_RECORDS_LIMIT:]
        lines = [title]
        if len(records) > len(shown):
            lines.append(f"… ещё записей: {len(records) - len(shown)}")
        lines += [
            f"• {rec.created_at:%d.%m.%Y} — {format_number(rec.price)}" for rec in shown
        ]
        blocks.append("\n".join(lines))
    return "💲 История цен\n\n" + "\n\n".join(blocks) + _page_line(page)


# ---- Чеки ---------------------------------------------------------------------------

NO_RECEIPTS = "🧾 Чеки\n\nЧеков пока нет."


def choose_year() -> str:
    return "🧾 Чеки\n\nВыберите год."


def choose_month(year: int) -> str:
    return f"🧾 Чеки за {year} год\n\nВыберите месяц."


def choose_day(year: int, month: int) -> str:
    return f"🧾 Чеки: {MONTHS[month - 1]} {year}\n\nВыберите дату чека."


def _receipt_price(item: ShoppingItem) -> str:
    return format_number(item.price) if item.price is not None else "цена не указана"


def receipt(
    data: Receipt, page: Page[ShoppingItem], notice: str | None = None
) -> str:
    item_lines = [
        f"{number}. {esc(item.label)} — {_receipt_price(item)}"
        for number, item in enumerate(page.items, page.first_number)
    ]
    lines = [f"🧾 Чек за {data.day:%d.%m.%Y}", "", _limited(item_lines)]
    lines += ["", f"💰 Итого: {format_number(data.total)}"]
    return with_notice(notice, "\n".join(lines) + _page_line(page))


def receipt_item(item: ShoppingItem) -> str:
    prices = price_range(item.min_price, item.max_price)
    lines = [
        f"🧾 Строка чека за {item.bought_at:%d.%m.%Y}",
        "",
        f"<b>{esc(item.label)}</b>",
        f"Цена в чеке: {_receipt_price(item)}",
    ]
    if item.quantity != 1 and item.unit_price is not None:
        lines.append(f"Цена за единицу (в истории цен): {format_number(item.unit_price)}")
    if prices:
        lines.append(f"Цены товара в базе (за единицу): {prices}")
    return "\n".join(lines)


def ask_receipt_price(item: ShoppingItem) -> str:
    return (
        f"✏️ Новая цена: <b>{esc(item.label)}</b>\n"
        f"Сейчас: {_receipt_price(item)}\n\n"
        + (
            "Введите новую цену за всё количество."
            if item.quantity != 1
            else "Введите новую цену."
        )
    )


def confirm_receipt_delete(item: ShoppingItem) -> str:
    return (
        "🗑 Удаление строки чека\n\n"
        f"Удалить «{esc(item.label)}» ({_receipt_price(item)}) из чека за "
        f"{item.bought_at:%d.%m.%Y}?"
    )


RECEIPT_ITEM_GONE = "Эта строка чека уже удалена."


def format_day(day: date) -> str:
    return f"{day:%d.%m.%Y}"


# ---- Карты магазина -------------------------------------------------------------------


def cards_menu(cards: list[ShoppingCard], notice: str | None = None) -> str:
    if cards:
        body = "💳 Карты магазина\n\nНажмите на карту, чтобы получить её штрихкод."
    else:
        body = "💳 Карты магазина\n\nКарт пока нет. Нажмите «Добавить карту»."
    return with_notice(notice, body)


CARD_IMAGE_PROMPT = (
    "💳 Добавление карты\n\n"
    "Отправьте изображение со штрихкодом карты. Название можно сразу написать "
    "в подписи к изображению."
)

CARD_IMAGE_ERROR = "❌ Это не изображение. Отправьте фото или картинку со штрихкодом.\n\n"


def card_name_prompt(error: str = "") -> str:
    return (
        f"{error}💳 Добавление карты\n\n"
        "Изображение получено. Теперь отправьте название карты "
        f"(до {MAX_CARD_NAME_LENGTH} символов)."
    )


CARD_NAME_ERROR = (
    f"❌ Название должно быть непустым и не длиннее {MAX_CARD_NAME_LENGTH} символов.\n\n"
)

CARDS_LIMIT = f"Достигнут предел: не больше {MAX_CARDS} карт."
CARD_GONE = "Эта карта уже удалена."


def card_added(name: str) -> str:
    return f"✅ Карта «{esc(name)}» добавлена."


def card_deleted(name: str) -> str:
    return f"🗑 Карта «{esc(name)}» удалена."


def card_caption(card: ShoppingCard) -> str:
    return f"💳 {esc(card.name)}"


def confirm_card_delete(card: ShoppingCard) -> str:
    return f"🗑 Удалить карту «{esc(card.name)}»?"
