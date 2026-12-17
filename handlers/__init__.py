from aiogram import Router
from aiogram.fsm.state import State, StatesGroup

from handlers import common, finance, main_menu, printer, shopping


def ensure_unique_states() -> None:
    """Падает при запуске, если у двух групп состояний совпало имя.

    aiogram строит имя состояния из имени класса без модуля. Если в разных
    разделах окажутся классы с одинаковым именем (например, StatsPeriod), их
    состояния сольются, и сообщение пользователя обработает чужой раздел.
    Лучше узнать об этом сразу, чем искать «призрачный» баг.
    """
    owners: dict[str, type] = {}
    pending = list(StatesGroup.__subclasses__())
    while pending:
        group = pending.pop()
        pending.extend(group.__subclasses__())
        for value in vars(group).values():
            name = getattr(value, "state", None) if isinstance(value, State) else None
            if not name:
                continue
            if name in owners and owners[name] is not group:
                first, second = owners[name], group
                raise RuntimeError(
                    f"Состояние {name!r} объявлено дважды: в "
                    f"{first.__module__}.{first.__qualname__} и в "
                    f"{second.__module__}.{second.__qualname__}. "
                    "Переименуйте один из классов (имена групп состояний должны быть "
                    "уникальными во всём боте)."
                )
            owners[name] = group


def get_root_router() -> Router:
    """Собирает все роутеры в один. Новый раздел меню = новый пакет в
    handlers/ и одна строка здесь."""
    ensure_unique_states()
    root = Router(name="root")
    root.include_routers(
        common.router,
        main_menu.router,
        printer.router,
        finance.router,
        shopping.router,
    )
    return root
