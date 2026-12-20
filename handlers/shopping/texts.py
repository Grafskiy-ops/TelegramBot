"""Тексты сообщений раздела «Список покупок»."""

from datetime import date
from decimal import Decimal

from database.models import ShoppingItem, ShoppingPrice, ShoppingProduct
from services.numbers import format_number
from services.pagination import Page
from services.shopping import MAX_NAME_LENGTH, Receipt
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


def _has_prices(items: list[ShoppingItem]) -> bool:
    return any(i.min_price is not None for i in items)


PRICES_LEGEND = "<i>Рядом с товаром: цена из базы (минимальная–максимальная).</i>"


def _items_block(items: list[ShoppingItem]) -> str:
    return _limited([item_line(n, item) for n, item in enumerate(items, 1)])


# ---- Показать список ------------------------------------------------------------


def show_list(items: list[ShoppingItem]) -> str:
    if not items:
        return "📋 Список покупок\n\nСписок пока пуст."
    text = f"📋 Список покупок\n\n{_items_block(items)}\n\nВсего товаров: {len(items)}"
    if _has_prices(items):
        text += f"\n\n{PRICES_LEGEND}"
    return text


# ---- Добавление -----------------------------------------------------------------

ADD_PROMPT = (
    "➕ Добавление товара\n\n"
    "Отправьте название товара сообщением.\n"
    "Чтобы добавить несколько товаров сразу, пишите каждый с новой строки "
    "(или через «;» или запятую).\n\n"
    "Например:\n"
    "<blockquote>Молоко 2,5%\nХлеб\nСыр</blockquote>\n"
    "Количество или пометку добавьте через тире: «Молоко — 2 шт», «Картошка — 3 кг» "
    "(«Картошка 3 кг» тоже сработает). Название товара в базе остаётся чистым, "
    "пометка относится только к этой покупке.\n"
    f"Название — до {MAX_NAME_LENGTH} символов. Если товар уже есть в базе, "
    "вместе с ним подставятся и его цены.\n\n"
    "Или нажмите «Выбрать из базы», чтобы добавить товар, который вы уже покупали."
)

NAMES_EMPTY = "❌ Не нашёл названий товаров. Отправьте текст."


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
            "В базе нет товаров, которых ещё нет в списке. "
            "Добавьте товар названием, и он появится здесь."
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
        + "\n\nНажмите номер товара, чтобы добавить его в список."
        + _page_line(page)
    )
    return with_notice(notice, body)


# ---- Удаление -------------------------------------------------------------------


def delete_list(page: Page[ShoppingItem], notice: str | None = None) -> str:
    if page.total == 0:
        return with_notice(notice, "🗑 Удаление товара\n\nСписок пуст, удалять нечего.")
    lines = [item_line(n, i) for n, i in enumerate(page.items, page.first_number)]
    body = (
        "🗑 Удаление товара\n\n"
        + "\n".join(lines)
        + "\n\nНажмите номер товара, который нужно удалить."
        + _page_line(page)
    )
    return with_notice(notice, body)


def confirm_delete(item: ShoppingItem) -> str:
    return (
        "🗑 Удаление товара\n\n"
        f"Удалить «{esc(item.name)}» из списка?\n"
        "<i>В базе товар и его цены останутся.</i>"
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
    if pending.total:
        text += "Нажимайте на товары, которые купили."
    else:
        text += "Все товары отмечены."
    text += (
        "\n«🏁 Завершить» закроет покупку, «🔙 Назад» вернёт в меню "
        "(отметки сохранятся). Нажали не на тот товар — «↩️ Снять отметку»."
    )
    if _has_prices(items):
        text += f"\n\n{PRICES_LEGEND}"
    return text + _page_line(pending)


def unbought_screen(page: Page[ShoppingItem]) -> str:
    if page.total == 0:
        return "↩️ Снять отметку\n\nКупленных товаров нет."
    lines = [item_line(n, i) for n, i in enumerate(page.items, page.first_number)]
    return (
        "↩️ Снять отметку «куплено»\n\n"
        + "\n".join(lines)
        + "\n\nНажмите номер товара, который нужно вернуть в «не купленные»."
        + _page_line(page)
    )


def bought_undone(name: str) -> str:
    return f"↩️ «{esc(name)}» снова не куплен."


def finish_screen(bought: int, total: int) -> str:
    return (
        "🏁 Покупка завершена\n\n"
        f"Куплено: {bought} из {total}.\n"
        "Купленное уберётся из списка, остальные товары останутся.\n\n"
        "Указать цены купленных товаров?"
    )


NOTHING_BOUGHT = "Вы ещё ничего не отметили купленным."


def price_prompt(
    item: ShoppingItem, position: int, total: int, auto_price: Decimal | None
) -> str:
    lines = [f"💰 Цена товара ({position} из {total})", "", f"<b>{esc(item.label)}</b>"]
    prices = price_range(item.min_price, item.max_price)
    if prices:
        lines.append(f"Цены в базе: {prices}")
    lines += ["", "Введите цену сообщением (например, 89 или 89,90)."]
    if auto_price is not None:
        lines.append(
            f"«Пропустить» — будет указана цена из базы: {format_number(auto_price)}."
        )
    else:
        lines.append("«Пропустить» — цена останется не указанной.")
    return "\n".join(lines)


PRICE_ERROR = (
    "❌ Не удалось распознать цену. Введите положительное число, "
    "до двух знаков после запятой.\n\n"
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

NO_RECEIPTS = "🧾 Чеки\n\nЧеков пока нет. Они появятся после завершённых покупок."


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
    if data.has_missing_prices:
        lines.append("<i>Без учёта товаров, у которых цена не указана.</i>")
    lines.append("<i>Ошиблись в цене? Нажмите номер строки, чтобы поправить.</i>")
    return with_notice(notice, "\n".join(lines) + _page_line(page))


def receipt_item(item: ShoppingItem) -> str:
    prices = price_range(item.min_price, item.max_price)
    lines = [
        f"🧾 Строка чека за {item.bought_at:%d.%m.%Y}",
        "",
        f"<b>{esc(item.label)}</b>",
        f"Цена в чеке: {_receipt_price(item)}",
    ]
    if prices:
        lines.append(f"Цены товара в базе: {prices}")
    return "\n".join(lines)


def ask_receipt_price(item: ShoppingItem) -> str:
    return (
        f"✏️ Новая цена: <b>{esc(item.label)}</b>\n"
        f"Сейчас: {_receipt_price(item)}\n\n"
        "Введите цену сообщением (например, 89 или 89,90). Минимальная и "
        "максимальная цены товара пересчитаются."
    )


def confirm_receipt_delete(item: ShoppingItem) -> str:
    return (
        "🗑 Удаление строки чека\n\n"
        f"Удалить «{esc(item.label)}» ({_receipt_price(item)}) из чека за "
        f"{item.bought_at:%d.%m.%Y}?\n"
        "<i>Цена этой покупки пропадёт и из истории цен.</i>"
    )


RECEIPT_ITEM_GONE = "Эта строка чека уже удалена."


def format_day(day: date) -> str:
    return f"{day:%d.%m.%Y}"
