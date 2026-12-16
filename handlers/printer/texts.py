"""Тексты сообщений раздела «Принтер».

Повторяющиеся тексты лежат здесь, чтобы не копировать их по хендлерам
(раньше заголовок меню принтера был скопирован в 4 местах).
"""

from collections.abc import Sequence

from database.models import (
    Expense,
    PaymentMethod,
    Person,
    PriceMode,
    PrinterSettings,
    Work,
)
from services.statistics import Statistics
from services.works import PaymentInfo, PaymentResult, UnpayResult
from utils.payment import METHOD_LABELS
from utils.text import esc

PRINTER_MENU = "🖨 Раздел 'Принтер'\n\nВыберите что хотите сделать."
PICK_OWNER = "📄 Добавление работы\n\nВыберите владельца файла."
PEOPLE_LIST = "📋 Вот список всех пользователей."
WORKS_LIST = "📋 Вот список всех работ."
NEW_PERSON_PROMPT = "➕ Добавление пользователя\n\nВведите имя нового пользователя."
EXPENSE_PROMPT = (
    "➕ Введите расход в формате:\n{Описание} {сумма}\n\n"
    "Способ оплаты (наличные или безнал) выберете следующим шагом."
)
EXPENSE_FORMAT_ERROR = (
    "❌ Неверный формат!\n\n"
    "Введите расход в формате:\n"
    "{Описание} {сумма}\n\n"
    "Например: Бумага 500 лист. 500"
)
EXPENSE_AMOUNT_ERROR = "❌ Сумма должна быть положительным целым числом."


def person_card(name: str) -> str:
    return f"📄 Выбран пользователь: {esc(name)}\n\nВыберите действие с пользователем."


def work_card(notice: str) -> str:
    """notice - строка вида «📄 Выбрана работа: ...» или «✅ Статус изменён»."""
    return f"{notice}\n\nВыберите действие с работой."


def ask_for_pdf(person_name: str) -> str:
    return f"📄 Выбран пользователь: {esc(person_name)}\n\nПришлите .pdf файл с работой."


def work_added(
    title: str, person_name: str, pages: int, price: int, credit: int = 0
) -> str:
    text = (
        "✅ Работа успешно добавлена!\n\n"
        f"📄 Название: {esc(title)}\n"
        f"👤 Пользователь: {esc(person_name)}\n"
        f"📑 Страниц: {pages}\n"
        f"💰 Стоимость: {price}\n"
    )
    if credit > 0:
        text += (
            f"\n🪙 У клиента предоплата: {credit}. Она будет учтена "
            "при оплате работы («Оплачена» → «Продолжить»)."
        )
    return text


def expense_added(description: str, amount: int, method: PaymentMethod) -> str:
    return (
        "✅ Расход успешно добавлен!\n\n"
        f"📝 Описание: {esc(description)}\n"
        f"💰 Сумма: {amount}\n"
        f"💳 Способ: {METHOD_LABELS[method]}"
    )


def choose_expense_method(description: str, amount: int) -> str:
    return f"📝 {esc(description)} — {amount}\n\n💳 Как заплатили?"


# ---- Оплата, отмена оплаты, подтверждения -----------------------------------


def pay_choice(info: PaymentInfo) -> str:
    work = info.work
    lines = [
        f"💲 Оплата работы «{esc(work.title)}»",
        f"👤 Клиент: {esc(work.person_name)}",
        f"💰 Стоимость: {work.price}",
    ]
    if info.credit:
        lines.append(f"🪙 Предоплата клиента: {info.credit} (будет учтена)")
    lines.append(f"📥 К оплате сейчас: {info.due}")
    lines.append(
        "\n▶️ Продолжить — клиент платит ровно «к оплате».\n"
        "✍️ Ввести сумму — если клиент заплатил больше: остаток сохранится "
        "как его предоплата (в долге со знаком минус) и пойдёт в счёт следующих работ."
    )
    return "\n".join(lines)


def ask_pay_amount(info: PaymentInfo) -> str:
    return (
        f"✍️ Введите, сколько клиент заплатил сейчас "
        f"(целое число, не меньше {info.due}).\n\n"
        f"💰 Стоимость работы: {info.work.price}\n"
        "Если сумма больше, остаток станет предоплатой клиента."
    )


def pay_amount_too_small(minimum: int) -> str:
    return f"❌ Сумма меньше необходимой: нужно не меньше {minimum}.\n\n"


def choose_pay_method(info: PaymentInfo, amount: int) -> str:
    lines = [
        f"💲 Работа «{esc(info.work.title)}»",
        f"💰 Стоимость: {info.work.price}",
        f"📥 Принимается: {amount}",
    ]
    credit_after = info.credit_after(amount)
    if credit_after > 0:
        lines.append(f"🪙 Останется предоплатой: {credit_after}")
    lines.append("\nКак заплатили?")
    return "\n".join(lines)


def work_paid(result: PaymentResult, method: PaymentMethod | None) -> str:
    title = esc(result.work.title)
    if result.received == 0:
        text = (
            f"✅ Работе - {title}, установлен статус 'оплачена' "
            "(за счёт предоплаты клиента)"
        )
    else:
        text = (
            f"✅ Работе - {title}, установлен статус 'оплачена' "
            f"({METHOD_LABELS[method]})"
        )
        # Обычная оплата (ровно цена, без предоплаты) выглядит как раньше.
        if result.received != result.work.price:
            text += f"\n💰 Получено: {result.received}"
    if result.credit_after > 0:
        text += f"\n🪙 Предоплата клиента: {result.credit_after}"
    return text


def work_unpaid(result: UnpayResult) -> str:
    title = esc(result.work.title)
    if not result.changed:
        return f"ℹ️ Работа «{title}» и так не оплачена."

    text = f"↩️ Оплата работы «{title}» отменена."
    if result.income_removed:
        text += "\nДоход удалён из «Финансов»."
    elif result.income_expected:
        text += (
            "\n⚠️ Запись дохода в «Финансах» не найдена (её удалили или изменили): "
            "проверьте «Финансы» вручную."
        )
    return text


def confirm_remove_work(work: Work) -> str:
    text = f"🛑 Удалить работу «{esc(work.title)}»?\n\nФайл PDF будет удалён безвозвратно."
    if not work.is_paid:
        text += "\nРабота не оплачена: она будет снята с долга пользователя."
    return text


def confirm_remove_person(person: Person) -> str:
    return (
        f"🛑 Удалить пользователя «{esc(person.name)}»?\n\n"
        f"Учтённые суммы будут потеряны (оплачено: {person.received}, "
        f"долг: {person.debt})."
    )


# ---- Цена работы вручную и настройки ----------------------------------------

PRICE_ERROR = "❌ Введите целое неотрицательное число.\n\n"
PRICE_PER_PAGE_PROMPT = "✏️ Введите новую цену за лист (целое число больше нуля)."
PRICE_PER_PAGE_ERROR = "❌ Введите целое число больше нуля.\n\n"


def ask_price(mode: PriceMode, title: str, pages: int) -> str:
    accepted = f"📄 Файл принят: «{esc(title)}», страниц: {pages}.\n\n"
    if mode is PriceMode.MANUAL_WORK:
        return accepted + "💵 Введите цену всей работы (целое число, 0 — бесплатно):"
    return (
        accepted
        + "📄 Введите цену за лист (целое число, 0 — бесплатно).\n"
        + f"Стоимость работы = цена листа × {pages}."
    )


def settings_text(settings: PrinterSettings, notice: str | None = None) -> str:
    def mark(enabled: bool) -> str:
        return "включено" if enabled else "выключено"

    text = (
        "⚙️ Настройки принтера\n\n"
        f"💲 Цена за лист: {settings.price_per_page}\n\n"
        "Как задаётся цена новой работы:\n"
        f"• цена работы вручную: {mark(settings.manual_work_price)}\n"
        f"• цена листа вручную: {mark(settings.manual_sheet_price)}\n\n"
        "Включён может быть только один режим (или ни одного: тогда цена = "
        "страницы × цена за лист). При включённом режиме после загрузки PDF "
        "бот спросит цену."
    )
    return f"{notice}\n\n{text}" if notice else text


def expenses_table(expenses: Sequence[Expense], total_count: int) -> str:
    lines = [
        f"{'Описание':<18}{'Цена':<10}{'Дата':<12}",
        "-" * 39,
    ]
    for expense in expenses:
        date = expense.created_at.strftime("%Y-%m-%d")
        lines.append(
            f"{expense.description[:17]:<18}{expense.amount:<10}{date:<12}"
        )

    table = "\n".join(lines)
    text = f"📋 Вот список всех расходов.\n\n<pre>{esc(table)}</pre>"

    if total_count > len(expenses):
        # В одно сообщение Telegram помещает максимум 4096 символов,
        # поэтому на экране только последние расходы.
        text += f"\n\nПоказаны последние {len(expenses)} из {total_count}."
    return text


# ---- Статистика -------------------------------------------------------------

# Сколько работ показывать в каждом списке, чтобы сообщение не превысило
# лимит Telegram (4096 символов).
STATS_WORKS_LIMIT = 15


def _short(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _people_block(stats: Statistics) -> str:
    if not stats.people:
        return "👥 Пользователи\n\nПользователей пока нет."

    lines = [
        f"{'Имя':<13}{'Оплатил':<10}Долг",
        "-" * 31,
    ]
    for person in stats.people:
        lines.append(
            f"{_short(person.name, 12):<13}{person.received:<10}{person.debt}"
        )
    block = f"👥 Пользователи\n<pre>{esc("\n".join(lines))}</pre>"
    if any(person.debt < 0 for person in stats.people):
        block += "\nℹ️ Долг со знаком минус — предоплата клиента (заплатил вперёд)."
    return block


def _works_block(title: str, works: Sequence[Work]) -> str:
    lines = [
        f"• {esc(work.person_name)} — {esc(_short(work.title, 30))} "
        f"({work.pages} стр., {work.price})"
        for work in works[:STATS_WORKS_LIMIT]
    ]
    if len(works) > STATS_WORKS_LIMIT:
        lines.append(f"…и ещё {len(works) - STATS_WORKS_LIMIT}")
    return f"{title} ({len(works)})\n" + "\n".join(lines)


def statistics(stats: Statistics) -> str:
    blocks = ["📊 Статистика", _people_block(stats)]

    if stats.unprinted_works:
        blocks.append(_works_block("🧾 Не напечатанные работы", stats.unprinted_works))
    if stats.unpaid_works:
        blocks.append(_works_block("💲 Не оплаченные работы", stats.unpaid_works))

    # Предоплаты клиентов (отрицательный долг) уменьшают общий долг: так и «долг»,
    # и прибыль «с учётом долга» остаются согласованными. Говорим об этом явно.
    prepaid_note = (
        " (с учётом предоплат клиентов)"
        if any(person.debt < 0 for person in stats.people)
        else ""
    )
    blocks.append(
        "📈 Общая информация\n"
        f"Общий долг: {stats.total_debt}{prepaid_note}\n"
        f"Общая прибыль: {stats.total_received}\n"
        f"Сумма расходов: {stats.total_expenses}\n"
        f"Чистая прибыль (без учёта долга): {stats.net_profit}\n"
        f"Чистая прибыль (с учётом долга): {stats.net_profit_with_debt}"
    )
    return "\n\n".join(blocks)
