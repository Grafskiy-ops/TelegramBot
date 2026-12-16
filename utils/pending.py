import contextlib

from aiogram.fsm.context import FSMContext

from config import Settings


async def discard_pending_upload(state: FSMContext, settings: Settings) -> None:
    """Удаляет с диска PDF, который был принят, но работа по нему ещё не
    создана (бот ждал от пользователя цену). Вызывается там, где диалог
    сбрасывается (state.clear()), чтобы в storage/ не оставались «осиротевшие» файлы.
    """
    data = await state.get_data()
    relative_path = data.get("pending_file")
    if relative_path:
        with contextlib.suppress(OSError):
            settings.resolve_path(relative_path).unlink(missing_ok=True)
