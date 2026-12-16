import asyncio
import logging
from pathlib import Path

from utils.memory import release_memory

logger = logging.getLogger(__name__)


class InvalidPdfError(Exception):
    """PDF нельзя использовать. Текст ошибки показывается пользователю."""


def _count_pages(path: Path) -> int:
    # pypdf тяжёлый (~7 МБ ОЗУ), а нужен только при загрузке PDF: импортируем здесь,
    # а не при старте бота.
    from pypdf import PdfReader

    try:
        reader = PdfReader(path)
        if reader.is_encrypted:
            raise InvalidPdfError("PDF защищён паролем.")
        pages = len(reader.pages)
    except InvalidPdfError:
        raise
    except Exception as error:
        # pypdf может упасть самыми разными исключениями на битом файле.
        logger.warning("Не удалось прочитать PDF %s: %r", path, error)
        raise InvalidPdfError("файл повреждён или не является PDF.") from error

    if pages == 0:
        raise InvalidPdfError("PDF не содержит страниц.")
    return pages


async def count_pages(path: Path) -> int:
    """Считает страницы в отдельном потоке, чтобы большой файл не вешал бота."""
    try:
        return await asyncio.to_thread(_count_pages, path)
    finally:
        release_memory()
