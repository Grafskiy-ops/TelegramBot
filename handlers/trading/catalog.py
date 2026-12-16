"""Подписи четырёх чисел результата: в сообщениях и на кнопках."""

from database.models import TradingField

# Полные названия (в сообщениях).
FIELD_LABELS: dict[TradingField, str] = {
    TradingField.MORNING: "🌅 Утренняя ТС",
    TradingField.AFTERNOON: "☀️ Дневная ТС",
    TradingField.EVENING: "🌆 Вечерняя ТС",
    TradingField.OWN: "🎯 Самостоятельная торговля",
}

# Короткие названия (на кнопках редактирования; порядок = порядок кнопок).
FIELD_BUTTONS: dict[TradingField, str] = {
    TradingField.MORNING: "🌅 Утренняя ТС",
    TradingField.AFTERNOON: "☀️ Дневная ТС",
    TradingField.EVENING: "🌆 Вечерняя ТС",
    TradingField.OWN: "🎯 Самостоятельная",
}

SESSIONS_LABEL = "🧮 Сумма ТС"
