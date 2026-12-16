"""Тексты сообщений раздела «Трейдинг»."""

from decimal import Decimal

from database.models import TradingField, TradingResult
from handlers.trading.callbacks import RecordMode
from handlers.trading.catalog import FIELD_LABELS, SESSIONS_LABEL
from services.pagination import Page
from services.analytics import AnalyticsReport, AnalyticsSeries, SeriesAnalytics
from services.numbers import format_number
from services.trading import (
    INPUT_ORDER,
    DayResult,
    SaveOutcome,
    TradingStats,
    format_result,
)
from utils.text import esc

TRADING_MENU = "📈 Раздел 'Трейдинг'\n\nВыберите что хотите сделать."
STATS_MENU = "📊 Статистика\n\nВыберите период."
ANALYTICS_MENU = "🔬 Аналитика\n\nВыберите период."

_NUMBERS_HINT = "Числа могут быть отрицательными, с запятой или равными 0."
# Подсказка про знаки: одна и та же при добавлении и при редактировании.
_SIGNS_HELP = (
    "Перед числом можно поставить знак:\n"
    "• <b>15</b> — записать 15 (заменить текущее)\n"
    "• <b>+15</b> — прибавить 15 к текущему\n"
    "• <b>-15</b> — отнять 15 от текущего\n"
    "• <b>--15</b> — записать -15 (заменить на отрицательное)"
)


def add_prompt(current: TradingResult | None = None) -> str:
    """Подсказка при вводе результата. current: что уже записано за сегодня."""
    if current is None:
        today = "Сегодня пока ничего не записано (считается, что везде 0)."
    else:
        values = "\n".join(
            f"{FIELD_LABELS[field]}: {format_result(current.value(field))}"
            for field in INPUT_ORDER
        )
        today = f"Сегодня уже записано:\n{values}"

    return (
        "➕ Добавление результата\n\n"
        f"{today}\n\n"
        "Введите 4 числа через пробел (в этом порядке):\n"
        "утренняя ТС, дневная ТС, вечерняя ТС, самостоятельная торговля.\n\n"
        f"{_SIGNS_HELP}\n"
        "Чтобы оставить значение как есть, напишите +0.\n\n"
        f"{_NUMBERS_HINT}\n"
        "Например: <code>+10 0 --5 +0</code>"
    )


VALUE_ERROR = "❌ Это не похоже на число.\n\n"


def count_error(count: int) -> str:
    return f"❌ Нужно ровно 4 числа через пробел, а получено: {count}.\n\n"


def number_error(position: int, token: str) -> str:
    return f"❌ Не удалось разобрать «{esc(token)}» (число №{position}).\n\n"


PERIOD_PROMPT = (
    "📆 Введите период в формате:\n"
    "дд:мм:гг - дд:мм:гг\n\n"
    "Или одну дату (дд:мм:гг): тогда будет показан результат за этот день.\n\n"
    "Например: 01:12:26 - 08:12:26 или 05:12:26"
)
PERIOD_FORMAT_ERROR = (
    "❌ Неверный формат!\n\n"
    "Введите период в формате:\n"
    "дд:мм:гг - дд:мм:гг\n"
    "или одну дату: дд:мм:гг\n\n"
    "Например: 01:12:26 - 08:12:26 или 05:12:26"
)
PERIOD_INVALID_DATE = (
    "❌ Такой даты нет в календаре.\n\n"
    "Введите период в формате:\n"
    "дд:мм:гг - дд:мм:гг\n"
    "или одну дату: дд:мм:гг"
)
PERIOD_ORDER_ERROR = (
    "❌ Начало периода позже его конца.\n\n"
    "Введите период в формате:\n"
    "дд:мм:гг - дд:мм:гг"
)

DATE_PROMPT = "📅 Введите новую дату в формате:\nдд:мм:гг\n\nНапример: 08:12:26"
DATE_FORMAT_ERROR = "❌ Неверный формат!\n\nВведите дату в формате:\nдд:мм:гг\n\nНапример: 08:12:26"
DATE_INVALID_ERROR = "❌ Такой даты нет в календаре.\n\nВведите дату в формате:\nдд:мм:гг"
DATE_FUTURE_ERROR = "❌ Дата не может быть в будущем.\n\nВведите дату в формате:\nдд:мм:гг"

RECORD_NOT_FOUND = "❌ Запись не найдена."
RECORD_DELETED = "✅ Запись удалена."


def value_changed(old: Decimal, new: Decimal) -> str:
    if old == new:
        return f"ℹ️ Значение не изменилось: {format_result(new)}."
    return f"✅ Значение изменено: {format_result(old)} → {format_result(new)}"


NOTICE_DATE_CHANGED = "✅ Дата изменена."


def _values_block(record: TradingResult) -> str:
    lines = [
        f"{FIELD_LABELS[field]}: {format_result(record.value(field))}"
        for field in INPUT_ORDER
    ]
    lines.append(f"💰 Итого: {format_result(record.total)}")
    return "\n".join(lines)


def result_saved(outcome: SaveOutcome) -> str:
    """Итог сохранения: значения за сегодня и, если они изменились, прежние."""
    record, previous = outcome.record, outcome.previous
    title = (
        "✅ Результат добавлен!" if previous is None
        else "✅ Результат за сегодня обновлён!"
    )

    def line(label: str, new, old) -> str:
        text = f"{label}: {format_result(new)}"
        if previous is not None and old != new:
            text += f" (было {format_result(old)})"
        return text

    lines = [
        line(FIELD_LABELS[field], record.value(field), previous.value(field) if previous else None)
        for field in INPUT_ORDER
    ]
    lines.append(line("💰 Итого", record.total, previous.total if previous else None))

    text = f"{title}\n\n📅 Дата: {record.trade_date:%d.%m.%Y}\n" + "\n".join(lines)
    if outcome.merged:
        text += "\n\nℹ️ За сегодня было несколько записей: они объединены в одну."
    return text


# ---- Статистика -------------------------------------------------------------

# Предельная длина текста. У подписи к фото лимит Telegram 1024 символа, у
# обычного сообщения 4096. Длину считаем в единицах UTF-16 (в них Telegram
# считает эмодзи как 2 символа) и оставляем небольшой запас.
CAPTION_LIMIT = 1000
MESSAGE_LIMIT = 4000

_WEEKDAYS = ("пн", "вт", "ср", "чт", "пт", "сб", "вс")
_NOTE_RESERVE = 50  # место под строку «…показаны последние N из M»


def _ulen(text: str) -> int:
    """Длина строки в единицах UTF-16."""
    return len(text.encode("utf-16-le")) // 2


def _period_range(stats: TradingStats) -> str:
    start = f"{stats.start:%d.%m.%Y}"
    if stats.start == stats.end:
        return start
    return f"{start} — {stats.end:%d.%m.%Y}"


def _sessions_block(stats: TradingStats) -> str:
    """Три ТС по отдельности, их сумма и самостоятельная торговля."""
    lines = [
        f"{FIELD_LABELS[field]}: {format_result(getattr(stats, field.value))}"
        for field in (TradingField.MORNING, TradingField.AFTERNOON, TradingField.EVENING)
    ]
    lines.append(f"{SESSIONS_LABEL}: {format_result(stats.sessions)}")
    lines.append(f"{FIELD_LABELS[TradingField.OWN]}: {format_result(stats.own)}")
    return "\n".join(lines)


def _day_line(day: DayResult, same_year: bool) -> str:
    date_format = "%d.%m" if same_year else "%d.%m.%y"
    weekday = _WEEKDAYS[day.day.weekday()]
    return f"{day.day.strftime(date_format)} ({weekday}): {format_result(day.total)}"


def day_stats(stats: TradingStats) -> str:
    """Статистика за один день (график не нужен)."""
    header = f"📈 Трейдинг: статистика за день\n🗓 {stats.start:%d.%m.%Y}"
    if not stats.days:
        return f"{header}\n\nЗа этот день результатов пока нет."

    return (
        f"{header}\n\n"
        f"{_sessions_block(stats)}\n\n"
        f"💰 Общий результат за день: {format_result(stats.total)}"
    )


def all_time_stats(stats: TradingStats) -> str:
    """Статистика за всё время: только общие итоги, без разбивки по дням."""
    header = f"📈 Трейдинг: статистика за всё время\n🗓 {_period_range(stats)}"
    if not stats.days:
        return f"{header}\n\nРезультатов пока нет."

    return (
        f"{header}\n\n"
        f"{_sessions_block(stats)}\n\n"
        f"💰 Общий результат: {format_result(stats.total)}"
    )


def period_stats(title: str, stats: TradingStats, limit: int) -> str:
    """Статистика за период: итоги по ТС, результат по дням, общий итог.

    title: «за неделю», «за месяц», «за период». Если дней так много, что текст
    не помещается в limit, список дней сокращается (остаются самые свежие).
    Итоги при этом всегда считаются по всему периоду.
    """
    header = f"📈 Трейдинг: статистика {title}\n🗓 {_period_range(stats)}"
    if not stats.days:
        return f"{header}\n\nРезультатов за этот период нет."

    sessions_block = _sessions_block(stats)
    days_title = "📅 По дням:"
    total_block = (
        f"💰 Общий результат: {format_result(stats.total)}\n"
        f"📆 Дней с результатами: {len(stats.days)}"
    )

    same_year = stats.start.year == stats.end.year
    lines = [_day_line(day, same_year) for day in stats.days]

    # Всё, кроме списка дней: 4 блока, между ними три разделителя «\n\n»,
    # плюс перевод строки после заголовка списка.
    fixed = (
        _ulen(header) + _ulen(sessions_block) + _ulen(days_title)
        + _ulen(total_block) + 6 + 1
    )
    if fixed + sum(_ulen(line) + 1 for line in lines) <= limit:
        body = "\n".join(lines)
    else:
        budget = limit - fixed - _NOTE_RESERVE
        shown: list[str] = []
        used = 0
        for line in reversed(lines):  # берём с конца: самые свежие дни
            if used + _ulen(line) + 1 > budget:
                break
            shown.append(line)
            used += _ulen(line) + 1
        shown.reverse()
        body = "\n".join(shown) + f"\n…показаны последние {len(shown)} из {len(lines)} дн."

    return "\n\n".join([header, sessions_block, f"{days_title}\n{body}", total_block])


# ---- Удаление и редактирование ----------------------------------------------

_MODE_TITLES = {
    RecordMode.DELETE: "🗑 Удаление записи",
    RecordMode.EDIT: "✏️ Редактирование записи",
}


def _record_line(number: int, record: TradingResult) -> str:
    values = " / ".join(format_result(record.value(field)) for field in INPUT_ORDER)
    return (
        f"{number}. {record.trade_date:%d.%m.%y}: {values} "
        f"= {format_result(record.total)}"
    )


def records_list(
    mode: RecordMode, page: Page[TradingResult], notice: str | None = None
) -> str:
    parts = []
    if notice:
        parts.append(notice)

    header = f"{_MODE_TITLES[mode]}\n📈 Трейдинг"
    if page.total == 0:
        parts.append(f"{header}\n\nЗаписей пока нет.")
        return "\n\n".join(parts)

    header += f" · страница {page.page + 1} из {page.pages}"
    legend = "утро / день / вечер / сам. = итого"
    lines = "\n".join(
        _record_line(page.first_number + index, item)
        for index, item in enumerate(page.items)
    )
    parts.append(f"{header}\n({legend})\n\n{lines}\n\nВыберите номер записи:")
    return "\n\n".join(parts)


def record_details(record: TradingResult) -> str:
    return f"📅 Дата: {record.trade_date:%d.%m.%Y}\n{_values_block(record)}"


def delete_confirm(record: TradingResult) -> str:
    return f"🗑 Удалить эту запись?\n\n{record_details(record)}"


def edit_card(record: TradingResult, notice: str | None = None) -> str:
    text = f"✏️ Редактирование записи\n\n{record_details(record)}"
    return f"{notice}\n\n{text}" if notice else text


def edit_ask_value(record: TradingResult, field: TradingField) -> str:
    return (
        "✏️ Редактирование записи\n"
        f"{FIELD_LABELS[field]}\n"
        f"Сейчас: {format_result(record.value(field))}\n\n"
        "💰 Введите число.\n"
        f"{_SIGNS_HELP}\n\n"
        f"{_NUMBERS_HINT}"
    )


def edit_ask_date(record: TradingResult) -> str:
    return (
        "✏️ Редактирование записи\n"
        f"Сейчас: {record.trade_date:%d.%m.%Y}\n\n"
        f"{DATE_PROMPT}"
    )


# ---- Аналитика --------------------------------------------------------------

_SERIES_LABELS = {
    AnalyticsSeries.MORNING: FIELD_LABELS[TradingField.MORNING],
    AnalyticsSeries.AFTERNOON: FIELD_LABELS[TradingField.AFTERNOON],
    AnalyticsSeries.EVENING: FIELD_LABELS[TradingField.EVENING],
    AnalyticsSeries.SESSIONS: SESSIONS_LABEL.replace("Сумма ТС", "Все ТС вместе"),
    AnalyticsSeries.OWN: FIELD_LABELS[TradingField.OWN],
    AnalyticsSeries.TOTAL: "💰 Общий результат",
}
_ANALYTICS_NOTE = (
    "ℹ️ Учитываются только дни, в которые результат не равен 0 "
    "(в нулевые дни торговли не было или вышли в ноль)."
)


def _series_block(label: str, data: SeriesAnalytics, date_format: str) -> str:
    if not data.active_days:
        return f"{label}\nНет дней с результатом."

    best, worst = data.best, data.worst
    return (
        f"{label}\n"
        f"Прибыльных дней: {data.profitable_days} из {data.active_days} "
        f"({format_number(data.profitable_share)}%)\n"
        f"Средний результат: {format_result(data.average)}\n"
        f"Лучший день: {format_result(best.value)} ({best.day.strftime(date_format)})\n"
        f"Худший день: {format_result(worst.value)} ({worst.day.strftime(date_format)})"
    )


def analytics(title: str, report: AnalyticsReport) -> str:
    """title: «за неделю», «за месяц», «за весь период», «за период»."""
    start = f"{report.start:%d.%m.%Y}"
    period = start if report.start == report.end else f"{start} — {report.end:%d.%m.%Y}"
    header = f"🔬 Трейдинг: аналитика {title}\n🗓 {period}"
    if not report.days_with_records:
        return f"{header}\n\nРезультатов за этот период нет."

    # Год в датах лучших/худших дней нужен только если период переходит через год.
    date_format = "%d.%m" if report.start.year == report.end.year else "%d.%m.%y"
    blocks = [
        _series_block(_SERIES_LABELS[kind], report.series[kind], date_format)
        for kind in AnalyticsSeries
    ]
    return "\n\n".join([header, *blocks, _ANALYTICS_NOTE])
