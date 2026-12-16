"""Постраничный вывод списков записей."""

from dataclasses import dataclass

PAGE_SIZE = 10


@dataclass(frozen=True, slots=True)
class Page[T]:
    items: list[T]
    page: int  # номер страницы с нуля (уже приведён к допустимому)
    pages: int  # всего страниц (минимум 1)
    total: int  # всего записей

    @property
    def first_number(self) -> int:
        """Порядковый номер первой записи страницы (нумерация с 1 сквозная)."""
        return self.page * PAGE_SIZE + 1


def page_count(total: int) -> int:
    return max(1, -(-total // PAGE_SIZE))


def clamp_page(page: int, total: int) -> int:
    return min(max(page, 0), page_count(total) - 1)


def paginate[T](items: list[T], page: int) -> Page[T]:
    """Страница списка, уже загруженного целиком (page приводится к допустимому)."""
    total = len(items)
    page = clamp_page(page, total)
    start = page * PAGE_SIZE
    return Page(
        items=items[start : start + PAGE_SIZE],
        page=page,
        pages=page_count(total),
        total=total,
    )
