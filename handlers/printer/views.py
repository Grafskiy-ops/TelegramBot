"""Экраны «Принтера», которые показываются из нескольких хендлеров.

Каждая функция *_content собирает пару (текст, клавиатура) и ничего не отправляет:
так экран можно показать и по нажатию кнопки (edit_callback_message), и в ответ
на введённый текст (edit_prompt). Функции render_* показывают экран по кнопке.
"""

from aiogram.types import CallbackQuery, InlineKeyboardMarkup

from database import Database
from database import expenses as expenses_repo
from database import people as people_repo
from database import works as works_repo
from database.models import Work
from handlers.printer import keyboards, texts
from handlers.printer.callbacks import PeopleFilter, WorkFilter
from services import people as people_service
from services.pagination import PAGE_SIZE, Page, page_count, paginate
from utils.telegram import edit_callback_message

Content = tuple[str, InlineKeyboardMarkup]


# ---- Работы ------------------------------------------------------------------------


async def works_list_content(
    db: Database, flt: WorkFilter, page: int, notice: str | None = None
) -> Content:
    works = await works_repo.get_all(db.conn)
    if flt is WorkFilter.UNPRINTED:
        works = [work for work in works if not work.is_printed]
    elif flt is WorkFilter.UNPAID:
        works = [work for work in works if not work.is_paid]
    else:
        flt = WorkFilter.ALL  # PERSON к общему списку не относится
    shown = paginate(works, page)
    return texts.works_list(shown, flt, notice), keyboards.works_list(shown, flt)


async def render_works_list(
    callback: CallbackQuery,
    db: Database,
    flt: WorkFilter = WorkFilter.ALL,
    page: int = 0,
    notice: str | None = None,
) -> None:
    text, markup = await works_list_content(db, flt, page, notice)
    await edit_callback_message(callback, text, markup)


def work_card_content(
    work: Work, notice: str | None, flt: WorkFilter, page: int
) -> Content:
    return texts.work_card(work, notice), keyboards.work_card(work, flt, page)


async def render_work_card(
    callback: CallbackQuery,
    work: Work,
    notice: str | None,
    flt: WorkFilter,
    page: int,
) -> None:
    text, markup = work_card_content(work, notice, flt, page)
    await edit_callback_message(callback, text, markup)


# ---- Пользователи --------------------------------------------------------------------


async def people_list_content(
    db: Database, flt: PeopleFilter, page: int, notice: str | None = None
) -> Content:
    people = await people_repo.get_all(db.conn)
    if flt is PeopleFilter.DEBT:
        people = [person for person in people if person.debt > 0]
    shown = paginate(people, page)
    return texts.people_list(shown, flt, notice), keyboards.people_list(shown, flt)


async def render_people_list(
    callback: CallbackQuery,
    db: Database,
    flt: PeopleFilter = PeopleFilter.ALL,
    page: int = 0,
    notice: str | None = None,
) -> None:
    text, markup = await people_list_content(db, flt, page, notice)
    await edit_callback_message(callback, text, markup)


async def render_owner_picker(
    callback: CallbackQuery, db: Database, page: int = 0
) -> None:
    people = await people_repo.get_all(db.conn)
    shown = paginate(people, page)
    await edit_callback_message(
        callback, texts.PICK_OWNER, keyboards.owner_picker(shown)
    )


async def person_card_content(
    db: Database, person_id: int, page: int = 0, notice: str | None = None
) -> Content | None:
    """Карточка пользователя или None, если его нет."""
    overview = await people_service.get_overview(db, person_id)
    if overview is None:
        return None
    shown = paginate(overview.works, page)
    return (
        texts.person_card(overview, shown, notice),
        keyboards.person_card(overview, shown),
    )


async def render_person_card(
    callback: CallbackQuery,
    db: Database,
    person_id: int,
    page: int = 0,
    notice: str | None = None,
) -> bool:
    content = await person_card_content(db, person_id, page, notice)
    if content is None:
        await callback.answer("❌ Пользователь не найден.", show_alert=True)
        return False
    await edit_callback_message(callback, *content)
    return True


# ---- Расходы ---------------------------------------------------------------------------


async def expenses_list_content(
    db: Database, page: int, notice: str | None = None
) -> Content:
    total = await expenses_repo.count(db.conn)
    page = min(max(page, 0), page_count(total) - 1)
    items = await expenses_repo.get_page(db.conn, PAGE_SIZE, page * PAGE_SIZE)
    shown = Page(items=items, page=page, pages=page_count(total), total=total)
    return (
        texts.expenses_list(shown, await expenses_repo.total_amount(db.conn), notice),
        keyboards.expenses_list(shown),
    )


async def render_expenses_list(
    callback: CallbackQuery, db: Database, page: int = 0, notice: str | None = None
) -> None:
    text, markup = await expenses_list_content(db, page, notice)
    await edit_callback_message(callback, text, markup)
