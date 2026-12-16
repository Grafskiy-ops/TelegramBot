from aiogram.types import KeyboardButton, ReplyKeyboardMarkup

# Тексты кнопок вынесены в константы: по ним же хендлеры ловят нажатия,
# поэтому текст в клавиатуре и в фильтре не может разойтись.
PRINTER_BUTTON = "🖨 Принтер"
FINANCE_BUTTON = "💼 Финансы"
TRADING_BUTTON = "📈 Трейдинг"


def get_main_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [
                KeyboardButton(text=PRINTER_BUTTON),
                KeyboardButton(text=FINANCE_BUTTON),
                KeyboardButton(text=TRADING_BUTTON),
            ]
        ],
        resize_keyboard=True,
        input_field_placeholder="Выберите действие...",
    )
