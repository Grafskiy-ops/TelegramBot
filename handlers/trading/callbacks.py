"""Данные, которые «зашиты» в inline-кнопки раздела «Трейдинг»."""

from enum import StrEnum

from aiogram.filters.callback_data import CallbackData


class TradingAction(StrEnum):
    MENU = "menu"  # вернуться в меню раздела
    CLOSE = "close"  # закрыть (удалить) меню
    ADD = "add"
    STATS = "stats"  # меню статистики
    ANALYTICS = "analytics"  # меню аналитики
    DELETE = "delete"  # список для удаления
    EDIT = "edit"  # список для редактирования


class TradingCallback(CallbackData, prefix="tr"):
    action: TradingAction


class StatsAction(StrEnum):
    DAY = "day"
    WEEK = "week"
    MONTH = "month"
    ALL = "all"  # за всё время
    CUSTOM = "custom"


class StatsCallback(CallbackData, prefix="tr_stats"):
    action: StatsAction


class RecordMode(StrEnum):
    """Для чего открыт список записей."""

    DELETE = "delete"
    EDIT = "edit"


class ListCallback(CallbackData, prefix="tr_list"):
    """Страница списка записей (page считается с нуля)."""

    mode: RecordMode
    page: int = 0


class RecordCallback(CallbackData, prefix="tr_rec"):
    """В списке выбрана запись (record_id - настоящий id в БД, не номер в списке)."""

    mode: RecordMode
    record_id: int


class DeleteCallback(CallbackData, prefix="tr_del"):
    """Подтверждение удаления."""

    record_id: int


class EditField(StrEnum):
    """Что менять в записи. Первые четыре значения совпадают с TradingField."""

    MORNING = "morning"
    AFTERNOON = "afternoon"
    EVENING = "evening"
    OWN = "own"
    DATE = "date"


class EditCallback(CallbackData, prefix="tr_edit"):
    field: EditField
    record_id: int


class AnalyticsAction(StrEnum):
    WEEK = "week"
    MONTH = "month"
    ALL = "all"  # за всё время
    CUSTOM = "custom"


class AnalyticsCallback(CallbackData, prefix="tr_an"):
    action: AnalyticsAction
