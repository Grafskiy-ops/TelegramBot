"""Экономия памяти: ленивая сборка pydantic-схем aiogram.

Проблема. При `import aiogram` в конце aiogram/types/__init__.py для каждого
из ~250 типов Telegram вызывается model_rebuild(), и pydantic сразу строит
валидаторы для всех типов. Это ~100 МБ ОЗУ, хотя боту нужна лишь малая часть
(Update, Message, CallbackQuery, клавиатуры и т. п.).

Решение. На время импорта aiogram model_rebuild() превращается в пустышку, а
потом в пространство имён каждого модуля типов добавляются нужные имена
(ровно то, что aiogram передаёт в model_rebuild). Теперь pydantic сам
достраивает схему типа при первом использовании, а неиспользуемые типы
память не занимают.

Модуль нужно импортировать ДО любого импорта aiogram (первой строкой main.py).
Если что-то пошло не так (например, после обновления aiogram/pydantic), сразу
при запуске срабатывает проверка, и бот откатывается к обычному поведению:
работает как раньше, просто с большим потреблением памяти.
"""

import sys
from typing import Literal, Optional, Union


def _import_aiogram_without_rebuild() -> None:
    import pydantic

    original = pydantic.BaseModel.__dict__["model_rebuild"]
    pydantic.BaseModel.model_rebuild = classmethod(lambda cls, *args, **kwargs: None)
    try:
        import aiogram  # noqa: F401
        import aiogram.methods  # noqa: F401
        import aiogram.types  # noqa: F401
    finally:
        pydantic.BaseModel.model_rebuild = original


def _types_namespace() -> dict:
    from aiogram import types
    from aiogram.client.default import Default

    return {
        "List": list,
        "Optional": Optional,
        "Union": Union,
        "Literal": Literal,
        "Default": Default,
        **{name: getattr(types, name) for name in types.__all__},
    }


def _share_namespace(namespace: dict) -> None:
    """Делает имена типов видимыми во всех модулях aiogram.types / aiogram.methods,
    чтобы pydantic мог разрешить отложенные (строковые) аннотации сам."""
    for name, module in list(sys.modules.items()):
        if module is None or not name.startswith(("aiogram.types.", "aiogram.methods.")):
            continue
        for key, value in namespace.items():
            module.__dict__.setdefault(key, value)


def _self_check() -> None:
    """Прогоняет через pydantic то, чем бот пользуется постоянно."""
    from aiogram.methods import DeleteMessage, SendDocument, SendMessage
    from aiogram.types import (
        InlineKeyboardButton,
        InlineKeyboardMarkup,
        KeyboardButton,
        ReplyKeyboardMarkup,
        Update,
    )

    message = {
        "message_id": 1,
        "date": 1700000000,
        "chat": {"id": 1, "type": "private"},
        "from": {"id": 1, "is_bot": False, "first_name": "x"},
        "text": "x",
    }
    Update.model_validate({"update_id": 1, "message": message})
    Update.model_validate(
        {
            "update_id": 2,
            "callback_query": {
                "id": "1",
                "chat_instance": "x",
                "from": message["from"],
                "data": "x",
                "message": message,
            },
        }
    )
    SendMessage(
        chat_id=1,
        text="x",
        reply_markup=ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text="x")]]),
    )
    SendMessage(
        chat_id=1,
        text="x",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text="x", callback_data="x")]]
        ),
    )
    DeleteMessage(chat_id=1, message_id=1)
    SendDocument(chat_id=1, document="x")


def _full_rebuild(namespace: dict) -> None:
    """Запасной вариант: как делает сам aiogram, но целиком."""
    from aiogram import types

    for name in types.__all__:
        entity = getattr(types, name)
        if hasattr(entity, "model_rebuild"):
            entity.model_rebuild(_types_namespace=namespace)


# Итог установки: main.py пишет его в лог (логирование к этому моменту ещё не настроено).
STATUS = "не запускалось"


def install() -> None:
    global STATUS
    if "aiogram" in sys.modules:
        STATUS = "aiogram уже был импортирован раньше: экономия памяти выключена"
        return
    try:
        _import_aiogram_without_rebuild()
        namespace = _types_namespace()
        _share_namespace(namespace)
        _self_check()
        STATUS = "включена"
    except Exception as error:
        STATUS = f"не сработала ({error!r}), включён обычный режим"
        import aiogram  # noqa: F401

        _full_rebuild(_types_namespace())


install()
