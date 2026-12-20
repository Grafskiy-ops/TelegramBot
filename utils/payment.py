"""Подписи способов оплаты (общие для «Принтера» и «Финансов»)."""

from database.models import PaymentMethod

METHOD_LABELS: dict[PaymentMethod, str] = {
    PaymentMethod.CASH: "💵 Наличные",
    PaymentMethod.CASHLESS: "💳 Безнал",
    PaymentMethod.UNSPECIFIED: "❔ Не указан",
}

# Способы, которые пользователь может выбрать сам. «Не указан» - лишь пометка в
# кнопках («способ не нужен»), в БД такого способа нет.
SELECTABLE_METHODS: tuple[PaymentMethod, ...] = (
    PaymentMethod.CASH,
    PaymentMethod.CASHLESS,
)

METHOD_EMOJI: dict[PaymentMethod, str] = {
    method: label.split()[0] for method, label in METHOD_LABELS.items()
}
