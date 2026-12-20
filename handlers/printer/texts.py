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
from handlers.printer.callbacks import PeopleFilter, WorkFilter
from services.pagination import Page
from services.people import (
    AllPaidResult,
    DebtPaymentResult,
    PersonOverview,
)
from services.statistics import Statistics
from services.works import PaymentInfo, PaymentResult, UnpayResult
from utils.payment import METHOD_LABELS
from utils.text import esc

PRINTER_MENU = "🖨 Раздел 'Принтер'\n\nВыберите что хотите сделать."
PICK_OWNER = "📄 Добавление работы\n\nВыберите владельца файла."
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


def _with_notice(notice: str | None, text: str) -> str:
    return f"{notice}\n\n{text}" if notice else text


def _page_line(page: Page) -> str:
    return f"\n\nСтраница {page.page + 1} из {page.pages}" if page.pages > 1 else ""


def _short_title(text: str, limit: int = 28) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


# ---- Списки с пагинацией и фильтрами ----------------------------------------

WORK_FILTER_TITLES: dict[WorkFilter, str] = {
    WorkFilter.ALL: "Все",
    WorkFilter.UNPRINTED: "Не распечатаны",
    WorkFilter.UNPAID: "Не оплачены",
}
PEOPLE_FILTER_TITLES: dict[PeopleFilter, str] = {
    PeopleFilter.ALL: "Все",
    PeopleFilter.DEBT: "С долгом",
}

WORK_LEGEND = "<i>🖨 печать · 💲 оплата · ✅ готово · ⏳ ждёт печати · ❗ не оплачена</i>"


def work_status(work: Work) -> str:
    printed = "🖨✅" if work.is_printed else "🖨⏳"
    paid = "💲✅" if work.is_paid else "💲❗"
    return f"{printed} {paid}"


def work_line(number: int, work: Work, *, with_person: bool = True) -> str:
    owner = f"#{esc(work.person_name)} " if with_person else ""
    return (
        f"{number}. {owner}{esc(_short_title(work.title))} — {work.price} · "
        f"{work.pages} стр. · {work_status(work)}"
    )


def works_list(
    page: Page[Work], flt: WorkFilter, notice: str | None = None
) -> str:
    title = f"📋 Работы · {WORK_FILTER_TITLES[flt]} ({page.total})"
    if page.total == 0:
        empty = {
            WorkFilter.ALL: "Работ пока нет.",
            WorkFilter.UNPRINTED: "Все работы распечатаны. 🎉",
            WorkFilter.UNPAID: "Все работы оплачены. 🎉",
        }[flt]
        return _with_notice(notice, f"{title}\n\n{empty}")
    lines = [work_line(n, w) for n, w in enumerate(page.items, page.first_number)]
    body = (
        f"{title}\n\n" + "\n".join(lines)
        + "\n\nНажмите номер работы, чтобы открыть её.\n" + WORK_LEGEND
        + _page_line(page)
    )
    return _with_notice(notice, body)


def balance_lines(person: Person) -> list[str]:
    lines = [f"💰 Оплатил всего: {person.received}"]
    if person.debt > 0:
        lines.append(f"📉 Долг: {person.debt}")
    elif person.debt < 0:
        lines.append(f"🪙 Предоплата: {-person.debt}")
    else:
        lines.append("✅ Долга нет")
    return lines


def people_list(
    page: Page[Person], flt: PeopleFilter, notice: str | None = None
) -> str:
    title = f"👤 Пользователи · {PEOPLE_FILTER_TITLES[flt]} ({page.total})"
    if page.total == 0:
        empty = "Пользователей пока нет." if flt is PeopleFilter.ALL else "Должников нет. 🎉"
        return _with_notice(notice, f"{title}\n\n{empty}")
    lines = []
    for number, person in enumerate(page.items, page.first_number):
        if person.debt > 0:
            balance = f"долг {person.debt}"
        elif person.debt < 0:
            balance = f"предоплата {-person.debt}"
        else:
            balance = "без долга"
        lines.append(f"{number}. {esc(person.name)} — {balance}")
    body = (
        f"{title}\n\n" + "\n".join(lines)
        + "\n\nНажмите номер, чтобы открыть карточку пользователя."
        + _page_line(page)
    )
    return _with_notice(notice, body)


# ---- Карточки -----------------------------------------------------------------


def work_card(work: Work, notice: str | None = None) -> str:
    """Карточка работы: клиент, страницы, стоимость, дата, статусы.

    notice - строка вроде «✅ Статус изменён» (показывается над карточкой).
    """
    if work.is_paid:
        received = work.price if work.paid_amount is None else work.paid_amount
        payment = "✅ оплачена"
        if received != work.price:
            payment += f" (принято {received})"
    else:
        payment = "❗ не оплачена"
    source = "📎 Файл: в Telegram" if work.telegram_file_id else "📎 Файл: на диске бота"
    lines = [
        f"📄 Работа: {esc(work.title)}",
        "",
        f"👤 Клиент: {esc(work.person_name)}",
        f"📑 Страниц: {work.pages}",
        f"💰 Стоимость: {work.price}",
        f"📅 Добавлена: {work.created_at:%d.%m.%Y %H:%M}",
        "",
        "🖨 Печать: " + ("✅ распечатана" if work.is_printed else "⏳ не распечатана"),
        f"💲 Оплата: {payment}",
        source,
        "",
        "Выберите действие с работой.",
    ]
    return _with_notice(notice, "\n".join(lines))


def person_card(
    overview: PersonOverview, page: Page[Work], notice: str | None = None
) -> str:
    person = overview.person
    lines = [f"👤 Пользователь: {esc(person.name)}", "", *balance_lines(person)]

    all_works = overview.works
    summary = f"📄 Работ: {len(all_works)}"
    if all_works:
        summary += (
            f" (не оплачено: {len(overview.unpaid)} на {overview.unpaid_total}, "
            f"не распечатано: {len(overview.unprinted)})"
        )
    lines.append(summary)
    # Долг, который не покрывается существующими работами, остался от удалённых.
    leftover = person.debt - overview.unpaid_total
    if leftover > 0:
        lines.append(f"📌 Из долга за удалённые работы: {leftover}")

    if page.total:
        lines.append("")
        lines += [
            work_line(n, w, with_person=False)
            for n, w in enumerate(page.items, page.first_number)
        ]
        lines += ["", "Нажмите номер, чтобы открыть работу.", WORK_LEGEND]
    return _with_notice(notice, "\n".join(lines) + _page_line(page))


def rename_prompt(name: str) -> str:
    return f"✏️ Переименование пользователя «{esc(name)}»\n\nВведите новое имя."


NAME_EMPTY_ERROR = "❌ Имя не может быть пустым.\n\n"


# ---- Групповые действия с работами пользователя ---------------------------------


def pay_works_screen(overview: PersonOverview) -> str:
    person = overview.person
    lines = [
        f"✅ Оплачены все работы · {esc(person.name)}",
        "",
        f"📄 Неоплаченных работ: {len(overview.unpaid)} на сумму {overview.unpaid_total}",
    ]
    if overview.credit:
        lines.append(f"🪙 Предоплата клиента: {overview.credit} (будет учтена)")
    lines.append(f"📥 К оплате сейчас: {overview.works_due}")
    if overview.works_due:
        lines += ["", "Как заплатили?"]
    else:
        lines += ["", "Всё закрывается предоплатой клиента: деньги принимать не нужно."]
    return "\n".join(lines)


def all_paid(person: Person, result: AllPaidResult) -> str:
    text = f"✅ У пользователя «{esc(person.name)}» оплачены все работы ({result.paid_works})."
    if result.received:
        text += f"\n💰 Принято: {result.received}"
    else:
        text += "\n(за счёт предоплаты клиента)"
    if result.credit_after > 0:
        text += f"\n🪙 Предоплата клиента: {result.credit_after}"
    return text


def not_all_printed(count: int) -> str:
    return f"Есть нераспечатанные работы: {count}. Сначала отметьте их распечатанными."


NO_UNPAID_WORKS = "Неоплаченных работ нет."
NO_WORKS = "У пользователя нет работ."


def not_all_finished(unpaid: int, unprinted: int) -> str:
    parts = []
    if unpaid:
        parts.append(f"не оплачено: {unpaid}")
    if unprinted:
        parts.append(f"не распечатано: {unprinted}")
    return "Удалить все работы можно, только когда все они оплачены и распечатаны (" + ", ".join(parts) + ")."


def confirm_delete_all_works(overview: PersonOverview) -> str:
    return (
        f"🗑 Удалить все работы пользователя «{esc(overview.person.name)}»? "
        f"({len(overview.works)})\n\n"
        "Все они оплачены и распечатаны. Файлы PDF будут удалены безвозвратно. "
        "Сам пользователь и его баланс останутся."
    )


def all_works_deleted(person: Person, count: int) -> str:
    return f"🗑 Удалено работ пользователя «{esc(person.name)}»: {count}."


# ---- Оплата долга / аванс --------------------------------------------------------


def pay_debt_choice(person: Person) -> str:
    if person.debt > 0:
        head = f"📉 Долг: {person.debt}"
        hint = (
            "▶️ Продолжить — клиент закрывает весь долг.\n"
            "✍️ Ввести сумму — если заплатил часть (или больше: остаток станет предоплатой)."
        )
    else:
        head = "✅ Долга нет."
        if person.debt < 0:
            head += f" Уже есть предоплата: {-person.debt}."
        hint = "✍️ Ввести сумму — принять аванс: он зачтётся при оплате будущих работ."
    return f"💵 Оплата долга · {esc(person.name)}\n\n{head}\n\n{hint}"


def ask_debt_amount(person: Person) -> str:
    text = "✍️ Введите, сколько клиент заплатил сейчас (целое число больше нуля).\n\n"
    if person.debt > 0:
        text += f"📉 Долг: {person.debt}\nЕсли сумма больше долга, остаток станет предоплатой."
    else:
        text += "Долга нет: вся сумма станет предоплатой клиента."
    return text


DEBT_AMOUNT_ERROR = "❌ Введите целое число больше нуля.\n\n"


def choose_debt_method(person: Person, amount: int) -> str:
    after = person.debt - amount
    lines = [
        f"💵 {esc(person.name)}",
        f"📉 Долг сейчас: {person.debt}" if person.debt > 0 else "✅ Долга нет",
        f"📥 Принимается: {amount}",
    ]
    if after > 0:
        lines.append(f"📉 Останется долга: {after}")
    elif after < 0:
        lines.append(f"🪙 Станет предоплатой: {-after}")
    else:
        lines.append("✅ Долг будет закрыт полностью")
    lines.append("\nКак заплатили?")
    return "\n".join(lines)


def debt_paid(result: DebtPaymentResult) -> str:
    person = result.person
    text = (
        f"✅ Принято от «{esc(person.name)}»: {result.received} "
        "(доход добавлен в «Финансы»)."
    )
    if result.debt_after > 0:
        text += f"\n📉 Остаток долга: {result.debt_after}"
    elif result.debt_after < 0:
        text += f"\n🪙 Предоплата клиента: {-result.debt_after}"
    else:
        text += "\n✅ Долг закрыт."
    return text


NO_DEBT = "У клиента нет долга, закрывать нечего. Можно принять аванс («Ввести сумму»)."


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
        text += (
            f"\nРабота не оплачена: её стоимость ({work.price}) останется долгом "
            f"клиента «{esc(work.person_name)}». Закрыть его можно кнопкой "
            "«Оплачен долг» в карточке пользователя."
        )
    return text


def work_unprinted(work: Work) -> str:
    return f"↩️ Работе «{esc(work.title)}» возвращён статус «не распечатана»."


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


def expenses_list(
    page: Page[Expense], total_amount: int, notice: str | None = None
) -> str:
    if page.total == 0:
        return _with_notice(notice, "💰 Расходы принтера\n\nРасходов пока нет.")
    lines = [f"{'№':<4}{'Описание':<17}{'Цена':<8}{'Дата':<10}", "-" * 39]
    for number, expense in enumerate(page.items, page.first_number):
        date = expense.created_at.strftime("%d.%m.%y")
        lines.append(
            f"{number:<4}{expense.description[:16]:<17}{expense.amount:<8}{date:<10}"
        )
    text = (
        f"💰 Расходы принтера ({page.total}), всего: {total_amount}\n\n"
        f"<pre>{esc(chr(10).join(lines))}</pre>\n"
        "Нажмите номер, чтобы изменить или удалить расход."
        + _page_line(page)
    )
    return _with_notice(notice, text)


def expense_card(expense: Expense) -> str:
    return (
        f"💰 Расход\n\n"
        f"📝 Описание: {esc(expense.description)}\n"
        f"💵 Сумма: {expense.amount}\n"
        f"📅 Дата: {expense.created_at:%d.%m.%Y %H:%M}\n\n"
        "Правка и удаление действуют и на запись в «Финансах»."
    )


def ask_expense_edit(expense: Expense) -> str:
    return (
        f"✏️ Изменение расхода: {esc(expense.description)} — {expense.amount}\n\n"
        "Введите новые данные в формате:\n{Описание} {сумма}\n\n"
        "Например: Бумага 500 лист. 450"
    )


def confirm_remove_expense(expense: Expense) -> str:
    return (
        f"🛑 Удалить расход «{esc(expense.description)}» ({expense.amount})?\n\n"
        "Запись в «Финансах» тоже будет удалена."
    )


def expense_updated(expense: Expense) -> str:
    return f"✅ Расход обновлён: {esc(expense.description)} — {expense.amount}."


EXPENSE_GONE = "❌ Расход не найден (возможно, его уже удалили)."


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
