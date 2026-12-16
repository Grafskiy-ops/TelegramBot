"""Справочник: подписи и список категорий для каждого вида операций.

Чтобы добавить категорию: допишите её в Category (database/models.py),
затем сюда: в CATEGORY_LABELS и в CATEGORIES_BY_KIND.
"""

from database.models import Category, TransactionKind
from utils.payment import METHOD_EMOJI, METHOD_LABELS, SELECTABLE_METHODS

# Подписи способов оплаты общие с «Принтером» (utils/payment.py); здесь они
# переэкспортируются, чтобы остальные модули раздела брали всё из одного места.
__all__ = [
    "CATEGORIES_BY_KIND",
    "CATEGORY_LABELS",
    "MAX_TITLE_LENGTH",
    "METHOD_EMOJI",
    "METHOD_LABELS",
    "SELECTABLE_METHODS",
]

CATEGORY_LABELS: dict[Category, str] = {
    Category.STORE: "Магазин",
    Category.PRINTER: "Принтер",
    Category.FLAT: "Квартира",
    Category.SUBSCRIPTIONS: "Подписки",
    Category.SCHOLARSHIP: "Стипендия",
    Category.PENSION: "Пенсия",
    Category.OZON_DAD: "OZON папа",
    Category.OZON_MOM: "OZON мама",
    Category.OTHER: "Другое",
}

# Категории, которые можно выбрать вручную (порядок = порядок кнопок).
# «Принтер» здесь нет намеренно: записи с этой категорией создаются
# автоматически при работе в разделе «Принтер».
CATEGORIES_BY_KIND: dict[TransactionKind, tuple[Category, ...]] = {
    TransactionKind.EXPENSE: (
        Category.STORE,
        Category.FLAT,
        Category.SUBSCRIPTIONS,
        Category.OZON_DAD,
        Category.OZON_MOM,
        Category.OTHER,
    ),
    TransactionKind.INCOME: (
        Category.SCHOLARSHIP,
        Category.PENSION,
        Category.OZON_DAD,
        Category.OZON_MOM,
        Category.OTHER,
    ),
}

# Максимальная длина названия для категории «Другое».
MAX_TITLE_LENGTH = 40
