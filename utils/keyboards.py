from collections.abc import Sequence

from aiogram.types import InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

BACK_TEXT = "🔙 Назад"
NUMBERS_PER_ROW = 5


def numbered_list_keyboard(
    *,
    first_number: int,
    record_callbacks: Sequence[str],
    prev_callback: str | None,
    next_callback: str | None,
    back_callback: str,
    extra_buttons: Sequence[tuple[str, str]] = (),
) -> InlineKeyboardMarkup:
    """Кнопки с порядковыми номерами записей (first_number, first_number + 1, ...),
    ниже стрелки листания (если есть куда листать) и «Назад».

    extra_buttons: пары (текст, callback), каждая отдельной строкой между
    стрелками и «Назад».

    Номер на кнопке только для пользователя; в callback зашит настоящий id записи,
    поэтому нажатие всегда попадёт в нужную запись, даже если список успел измениться.
    """
    builder = InlineKeyboardBuilder()

    for offset, callback_data in enumerate(record_callbacks):
        builder.button(text=str(first_number + offset), callback_data=callback_data)

    nav_count = 0
    if prev_callback is not None:
        builder.button(text="◀️", callback_data=prev_callback)
        nav_count += 1
    if next_callback is not None:
        builder.button(text="▶️", callback_data=next_callback)
        nav_count += 1

    for text, callback_data in extra_buttons:
        builder.button(text=text, callback_data=callback_data)

    builder.button(text=BACK_TEXT, callback_data=back_callback)

    count = len(record_callbacks)
    sizes = [NUMBERS_PER_ROW] * (count // NUMBERS_PER_ROW)
    if count % NUMBERS_PER_ROW:
        sizes.append(count % NUMBERS_PER_ROW)
    if nav_count:
        sizes.append(nav_count)
    sizes.extend([1] * (len(extra_buttons) + 1))
    builder.adjust(*sizes)
    return builder.as_markup()
