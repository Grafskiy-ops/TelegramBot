from aiogram.types import KeyboardButton, ReplyKeyboardMarkup

# Тексты кнопок вынесены в константы: по ним же хендлеры ловят нажатия,
# поэтому текст в клавиатуре и в фильтре не может разойтись.
PRINTER_BUTTON = "🖨 Принтер"
FINANCE_BUTTON = "💼 Финансы"
RECIPES_BUTTON = "🍳 Рецепты"
GUITAR_BUTTON = "🎸 Гитара"
SHOPPING_BUTTON = "🛒 Список покупок"


def get_main_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [
                KeyboardButton(text=PRINTER_BUTTON),
                KeyboardButton(text=FINANCE_BUTTON),
            ],
            [
                KeyboardButton(text=RECIPES_BUTTON),
                KeyboardButton(text=GUITAR_BUTTON),
            ],
            [KeyboardButton(text=SHOPPING_BUTTON)],
        ],
        resize_keyboard=True,
        input_field_placeholder="Выберите действие...",
    )
