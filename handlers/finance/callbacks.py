"""Данные, которые «зашиты» в inline-кнопки раздела «Финансы»."""

from enum import StrEnum

from aiogram.filters.callback_data import CallbackData

from database.models import Category, PaymentMethod, TransactionKind


class FinanceAction(StrEnum):
    MENU = "menu"  # вернуться в меню раздела
    CLOSE = "close"  # закрыть (удалить) меню
    STATS = "stats"  # меню статистики
    DELETE = "delete"  # удаление записи: выбор вида
    EDIT = "edit"  # редактирование записи: выбор вида


class FinanceCallback(CallbackData, prefix="fin"):
    action: FinanceAction


class AddCallback(CallbackData, prefix="fin_add"):
    """Начать добавление расхода/дохода: показать выбор способа."""

    kind: TransactionKind


class MethodCallback(CallbackData, prefix="fin_method"):
    """Способ выбран: показать выбор категории."""

    kind: TransactionKind
    method: PaymentMethod


class CategoryCallback(CallbackData, prefix="fin_cat"):
    """Категория выбрана: перейти к вводу суммы (или названия для «Другое»)."""

    kind: TransactionKind
    method: PaymentMethod
    category: Category


class StatsAction(StrEnum):
    WEEK = "week"
    MONTH = "month"
    CUSTOM = "custom"
    SHOW = "show"  # снова показать статистику выбранного периода
    RESET = "reset"  # вернуть все исключённые категории


class StatsCallback(CallbackData, prefix="fin_stats"):
    action: StatsAction


class ExcludeListCallback(CallbackData, prefix="fin_xlist"):
    """Список категорий периода для исключения из статистики (page с нуля)."""

    page: int = 0


class ExcludeToggleCallback(CallbackData, prefix="fin_xtog"):
    """Исключить категорию с номером number (или вернуть её), остаться на странице page."""

    number: int
    page: int = 0


class RecordMode(StrEnum):
    """Для чего открыт список записей."""

    DELETE = "delete"
    EDIT = "edit"


class ListCallback(CallbackData, prefix="fin_list"):
    """Страница списка записей одного вида (page считается с нуля)."""

    mode: RecordMode
    kind: TransactionKind
    page: int = 0


class RecordCallback(CallbackData, prefix="fin_rec"):
    """В списке выбрана запись с номером record_id."""

    mode: RecordMode
    record_id: int


class DeleteCallback(CallbackData, prefix="fin_del"):
    """Подтверждение удаления записи."""

    record_id: int


class EditField(StrEnum):
    METHOD = "method"
    CATEGORY = "category"
    AMOUNT = "amount"
    DATE = "date"


class EditCallback(CallbackData, prefix="fin_edit"):
    """Выбрано, какое поле записи менять."""

    field: EditField
    record_id: int


class EditMethodCallback(CallbackData, prefix="fin_emethod"):
    record_id: int
    method: PaymentMethod


class EditCategoryCallback(CallbackData, prefix="fin_ecat"):
    record_id: int
    category: Category
