import contextlib
import logging
import uuid
from decimal import Decimal
from pathlib import Path

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, FSInputFile, Message

from config import Settings
from database import Database
from database import people as people_repo
from database import works as works_repo
from database.money import from_cents
from database.models import PriceMode, Person, Work
from handlers.printer import keyboards, texts, views
from handlers.printer.callbacks import (
    PayMethodCallback,
    PrinterAction,
    PrinterCallback,
    WorkAction,
    WorkCallback,
    WorkFilter,
    WorksListCallback,
)
from handlers.printer.states import AddWork, PayWork
from services import printer_settings as settings_service
from services import works as works_service
from services.numbers import format_number
from services.pdf import InvalidPdfError, count_pages
from utils.pending import discard_pending_upload
from utils.telegram import edit_callback_message, edit_prompt, safe_delete
from utils.text import esc

logger = logging.getLogger(__name__)

router = Router(name="printer.works")


# ---- Список и карточка работы ------------------------------------------------


@router.callback_query(PrinterCallback.filter(F.action == PrinterAction.ALL_WORKS))
async def show_works(callback: CallbackQuery, db: Database) -> None:
    await views.render_works_list(callback, db)
    await callback.answer()


@router.callback_query(WorksListCallback.filter())
async def show_works_page(
    callback: CallbackQuery, callback_data: WorksListCallback, db: Database
) -> None:
    await views.render_works_list(callback, db, callback_data.flt, callback_data.page)
    await callback.answer()


async def _show_work_card(
    callback: CallbackQuery,
    work: Work,
    notice: str | None,
    callback_data: WorkCallback | PayMethodCallback,
) -> None:
    """Показывает карточку; flt и page запоминают, откуда открыли работу."""
    await views.render_work_card(
        callback, work, notice, callback_data.flt, callback_data.page
    )


@router.callback_query(WorkCallback.filter(F.action == WorkAction.OPEN))
async def open_work(
    callback: CallbackQuery,
    callback_data: WorkCallback,
    state: FSMContext,
    db: Database,
) -> None:
    # Сюда же ведёт «Назад» из запроса суммы оплаты: сбрасываем незаконченный ввод.
    await state.clear()
    work = await works_repo.get(db.conn, callback_data.work_id)
    if work is None:
        await callback.answer("❌ Работа не найдена.", show_alert=True)
        return

    await _show_work_card(callback, work, None, callback_data)
    await callback.answer()


# ---- Оплата работы -----------------------------------------------------------
#
# «Оплачена» -> два варианта:
#   «Продолжить»              -> клиент платит ровно «к оплате» -> способ оплаты
#   «Ввести оплаченную сумму» -> вводится сумма (можно больше) -> способ оплаты
# Если работа полностью закрыта предоплатой клиента, деньги принимать не нужно,
# и способ оплаты не спрашивается.


async def _show_paid_already(
    callback: CallbackQuery, work: Work, callback_data: WorkCallback | PayMethodCallback
) -> None:
    await _show_work_card(
        callback, work, f"ℹ️ Работа «{esc(work.title)}» уже оплачена.", callback_data
    )


@router.callback_query(WorkCallback.filter(F.action == WorkAction.PAID))
async def choose_pay_action(
    callback: CallbackQuery,
    callback_data: WorkCallback,
    state: FSMContext,
    db: Database,
) -> None:
    """«Оплачена»: показываем, сколько к оплате, и два варианта действий."""
    await state.clear()  # сюда же ведёт «Назад» из выбора способа
    info = await works_service.get_payment_info(db, callback_data.work_id)
    if info is None:
        await callback.answer("❌ Работа не найдена.", show_alert=True)
        return
    if info.work.is_paid:
        await _show_paid_already(callback, info.work, callback_data)
        await callback.answer()
        return

    await edit_callback_message(
        callback,
        texts.pay_choice(info),
        keyboards.pay_choice(info.work, callback_data.flt, callback_data.page),
    )
    await callback.answer()


@router.callback_query(WorkCallback.filter(F.action == WorkAction.PAY_CONTINUE))
async def pay_continue(
    callback: CallbackQuery, callback_data: WorkCallback, db: Database
) -> None:
    info = await works_service.get_payment_info(db, callback_data.work_id)
    if info is None:
        await callback.answer("❌ Работа не найдена.", show_alert=True)
        return
    if info.work.is_paid:
        await _show_paid_already(callback, info.work, callback_data)
        await callback.answer()
        return

    if info.due == 0:
        # Предоплаты хватает на всю работу: деньги принимать не нужно.
        result = await works_service.mark_paid(db, info.work.id, None, Decimal(0))
        await _show_work_card(
            callback, result.work, texts.work_paid(result, None), callback_data
        )
    else:
        await edit_callback_message(
            callback,
            texts.choose_pay_method(info, info.due),
            keyboards.pay_method_picker(
                info.work, info.due, callback_data.flt, callback_data.page
            ),
        )
    await callback.answer()


@router.callback_query(WorkCallback.filter(F.action == WorkAction.PAY_ENTER))
async def ask_pay_amount(
    callback: CallbackQuery,
    callback_data: WorkCallback,
    state: FSMContext,
    db: Database,
) -> None:
    info = await works_service.get_payment_info(db, callback_data.work_id)
    if info is None:
        await callback.answer("❌ Работа не найдена.", show_alert=True)
        return
    if info.work.is_paid:
        await _show_paid_already(callback, info.work, callback_data)
        await callback.answer()
        return

    message = await edit_callback_message(
        callback,
        texts.ask_pay_amount(info),
        keyboards.back_to_work(info.work.id, callback_data.flt, callback_data.page),
    )
    if message is not None:
        await state.set_state(PayWork.waiting_for_amount)
        await state.set_data(
            {
                "work_id": info.work.id,
                "prompt_message_id": message.message_id,
                "flt": callback_data.flt.value,
                "page": callback_data.page,
            }
        )
    await callback.answer()


@router.message(PayWork.waiting_for_amount, F.text)
async def process_pay_amount(
    message: Message, state: FSMContext, bot: Bot, db: Database
) -> None:
    await safe_delete(message)

    data = await state.get_data()
    work_id: int = data["work_id"]
    prompt_id: int = data["prompt_message_id"]
    flt = WorkFilter(data.get("flt", WorkFilter.ALL.value))
    page: int = data.get("page", 0)
    chat_id = message.chat.id

    info = await works_service.get_payment_info(db, work_id)
    if info is None or info.work.is_paid:
        await state.clear()
        problem = "❌ Работа не найдена." if info is None else "ℹ️ Работа уже оплачена."
        await edit_prompt(bot, chat_id, prompt_id, problem, keyboards.back_to_printer_menu())
        return

    back = keyboards.back_to_work(work_id, flt, page)
    try:
        amount = settings_service.parse_price(message.text, allow_zero=True)
    except ValueError:
        await edit_prompt(
            bot, chat_id, prompt_id, texts.PRICE_ERROR + texts.ask_pay_amount(info), back
        )
        return
    if amount < info.due:
        await edit_prompt(
            bot, chat_id, prompt_id,
            texts.pay_amount_too_small(info.due) + texts.ask_pay_amount(info), back,
        )
        return

    await state.clear()
    if amount == 0:
        # Работа закрыта предоплатой и денег не принимается: способ оплаты не нужен.
        result = await works_service.mark_paid(db, work_id, None, Decimal(0))
        text, markup = views.work_card_content(
            result.work, texts.work_paid(result, None), flt, page
        )
        await edit_prompt(bot, chat_id, prompt_id, text, markup)
        return

    await edit_prompt(
        bot, chat_id, prompt_id,
        texts.choose_pay_method(info, amount),
        keyboards.pay_method_picker(info.work, amount, flt, page),
    )


@router.callback_query(PayMethodCallback.filter())
async def mark_paid(
    callback: CallbackQuery, callback_data: PayMethodCallback, db: Database
) -> None:
    amount = None if callback_data.amount < 0 else from_cents(callback_data.amount)
    try:
        result = await works_service.mark_paid(
            db, callback_data.work_id, callback_data.method, amount
        )
    except works_service.PaymentTooSmallError as error:
        await callback.answer(
            f"Данные изменились: нужно не меньше {format_number(error.minimum)}. "
            "Нажмите «Оплачена» заново.",
            show_alert=True,
        )
        return

    if result is None:
        await callback.answer("❌ Работа не найдена.", show_alert=True)
        return
    if result.already_paid:
        await _show_paid_already(callback, result.work, callback_data)
    else:
        await _show_work_card(
            callback, result.work, texts.work_paid(result, callback_data.method),
            callback_data,
        )
    await callback.answer()


@router.callback_query(WorkCallback.filter(F.action == WorkAction.UNPAY))
async def unmark_paid(
    callback: CallbackQuery, callback_data: WorkCallback, db: Database
) -> None:
    result = await works_service.unmark_paid(db, callback_data.work_id)
    if result is None:
        await callback.answer("❌ Работа не найдена.", show_alert=True)
        return

    await _show_work_card(callback, result.work, texts.work_unpaid(result), callback_data)
    await callback.answer()


# ---- Статус «Распечатана» ------------------------------------------------------


@router.callback_query(WorkCallback.filter(F.action == WorkAction.PRINTED))
async def mark_printed(
    callback: CallbackQuery, callback_data: WorkCallback, db: Database
) -> None:
    work = await works_service.mark_printed(db, callback_data.work_id)
    if work is None:
        await callback.answer("❌ Работа не найдена.", show_alert=True)
        return

    await _show_work_card(
        callback, work,
        f"✅ Работе - {esc(work.title)}, установлен статус 'распечатана'",
        callback_data,
    )
    await callback.answer()


@router.callback_query(WorkCallback.filter(F.action == WorkAction.UNPRINT))
async def mark_unprinted(
    callback: CallbackQuery, callback_data: WorkCallback, db: Database
) -> None:
    """Откат статуса «Распечатана», если нажали не на той работе."""
    work = await works_service.mark_unprinted(db, callback_data.work_id)
    if work is None:
        await callback.answer("❌ Работа не найдена.", show_alert=True)
        return

    await _show_work_card(callback, work, texts.work_unprinted(work), callback_data)
    await callback.answer()


# ---- Отправка файла -------------------------------------------------------------


@router.callback_query(WorkCallback.filter(F.action == WorkAction.SEND))
async def send_work_file(
    callback: CallbackQuery,
    callback_data: WorkCallback,
    db: Database,
    settings: Settings,
) -> None:
    """Присылает PDF. Сначала по file_id из Telegram (файл на диске не нужен),
    если не вышло - с диска; отправленный с диска файл запоминается по file_id."""
    work = await works_repo.get(db.conn, callback_data.work_id)
    if work is None:
        await callback.answer("❌ Работа не найдена.", show_alert=True)
        return
    if not isinstance(callback.message, Message):
        await callback.answer()
        return

    if work.telegram_file_id:
        try:
            await callback.message.answer_document(work.telegram_file_id)
        except TelegramBadRequest as error:
            logger.warning("file_id работы %s не сработал: %s", work.id, error)
        else:
            await callback.answer()
            return

    path = settings.resolve_path(work.file_path)
    if not path.is_file():
        await callback.answer(
            "❌ Файл работы не найден ни в Telegram, ни на диске.", show_alert=True
        )
        return

    sent = await callback.message.answer_document(
        FSInputFile(path, filename=f"{work.title}.pdf")
    )
    if sent.document is not None and sent.document.file_id != work.telegram_file_id:
        await works_service.remember_file_id(db, work.id, sent.document.file_id)
    await callback.answer()


# ---- Удаление -----------------------------------------------------------------------


@router.callback_query(WorkCallback.filter(F.action == WorkAction.REMOVE))
async def confirm_remove_work(
    callback: CallbackQuery, callback_data: WorkCallback, db: Database
) -> None:
    """Удаление необратимо (вместе с PDF), поэтому сначала спрашиваем."""
    work = await works_repo.get(db.conn, callback_data.work_id)
    if work is None:
        await callback.answer("❌ Работа не найдена.", show_alert=True)
        return

    await edit_callback_message(
        callback,
        texts.confirm_remove_work(work),
        keyboards.confirm_remove_work(work, callback_data.flt, callback_data.page),
    )
    await callback.answer()


@router.callback_query(WorkCallback.filter(F.action == WorkAction.REMOVE_YES))
async def remove_work(
    callback: CallbackQuery,
    callback_data: WorkCallback,
    db: Database,
    settings: Settings,
) -> None:
    work = await works_service.delete_work(db, callback_data.work_id)

    if work is None:
        result = "❌ Не удалось удалить работу."
    else:
        # Файл удаляем только после того, как запись в БД успешно удалена.
        with contextlib.suppress(OSError):
            settings.resolve_path(work.file_path).unlink(missing_ok=True)
        result = f"✅ Работа «{esc(work.title)}» удалена."
        if not work.is_paid:
            result += (
                f"\n📌 Долг за неё ({format_number(work.price)}) остался у клиента."
            )

    if work is not None and callback_data.flt is WorkFilter.PERSON:
        if await views.render_person_card(callback, db, work.person_id, 0, result):
            await callback.answer()
        return
    flt = callback_data.flt if callback_data.flt is not WorkFilter.PERSON else WorkFilter.ALL
    await views.render_works_list(callback, db, flt, callback_data.page, result)
    await callback.answer()


# ---- Добавление работы: приём PDF --------------------------------------------


async def ask_for_work_file(
    *,
    bot: Bot,
    chat_id: int,
    message_id: int,
    person: Person,
    state: FSMContext,
) -> None:
    """Переводит диалог в ожидание PDF. Вызывается из people.py после выбора
    (или создания) владельца."""
    await state.set_state(AddWork.waiting_for_file)
    await state.update_data(person_id=person.id, prompt_message_id=message_id)
    await edit_prompt(
        bot, chat_id, message_id, texts.ask_for_pdf(person.name),
        keyboards.back_to_printer_menu(),
    )


@router.message(AddWork.waiting_for_file, ~F.document)
async def reject_not_a_document(
    message: Message, state: FSMContext, bot: Bot
) -> None:
    await safe_delete(message)
    data = await state.get_data()
    await edit_prompt(
        bot, message.chat.id, data["prompt_message_id"],
        "❌ Пожалуйста, отправьте PDF-файл.",
        keyboards.back_to_printer_menu(),
    )


@router.message(AddWork.waiting_for_file, F.document)
async def process_work_file(
    message: Message,
    state: FSMContext,
    bot: Bot,
    db: Database,
    settings: Settings,
) -> None:
    await safe_delete(message)

    document = message.document
    data = await state.get_data()
    chat_id = message.chat.id
    prompt_message_id: int = data["prompt_message_id"]

    if not document.file_name or Path(document.file_name).suffix.lower() != ".pdf":
        await edit_prompt(
            bot, chat_id, prompt_message_id,
            "❌ Необходимо отправить файл с расширением .pdf.",
            keyboards.back_to_printer_menu(),
        )
        return

    person = await people_repo.get(db.conn, data["person_id"])
    if person is None:
        await state.clear()
        await edit_prompt(
            bot, chat_id, prompt_message_id,
            "❌ Пользователь не найден. Начните добавление заново.",
            keyboards.back_to_printer_menu(),
        )
        return

    file_path = settings.storage_dir / f"{uuid.uuid4().hex}.pdf"

    try:
        await bot.download(document, destination=file_path)
        pages = await count_pages(file_path)
    except InvalidPdfError as error:
        file_path.unlink(missing_ok=True)
        await edit_prompt(
            bot, chat_id, prompt_message_id,
            f"❌ Не удалось прочитать PDF: {esc(str(error))}\n\nОтправьте другой файл.",
            keyboards.back_to_printer_menu(),
        )
        return
    except TelegramAPIError as error:
        logger.warning("Не удалось скачать файл: %s", error)
        file_path.unlink(missing_ok=True)
        await edit_prompt(
            bot, chat_id, prompt_message_id,
            "❌ Не удалось скачать файл (боты могут скачивать файлы до 20 МБ).\n\n"
            "Отправьте другой файл.",
            keyboards.back_to_printer_menu(),
        )
        return

    file_id = document.file_id
    title = Path(document.file_name).stem
    # В БД путь хранится относительно папки проекта, с «/» на любой ОС.
    relative_path = file_path.relative_to(settings.base_dir).as_posix()

    printer_settings = await settings_service.get_settings(db)
    mode = printer_settings.mode

    if mode is PriceMode.AUTO:
        price = settings_service.calculate_price(
            mode, pages, printer_settings.price_per_page
        )
        await _create_work(
            bot=bot, chat_id=chat_id, prompt_message_id=prompt_message_id,
            db=db, settings=settings, state=state,
            person=person, title=title, relative_path=relative_path,
            pages=pages, price=price, file_id=file_id,
        )
        return

    # Включён ручной ввод цены: файл уже сохранён, но работу создадим только
    # когда узнаем цену. Пока всё нужное лежит в состоянии диалога.
    await state.set_state(AddWork.waiting_for_price)
    await state.update_data(
        pending_file=relative_path,
        pending_title=title,
        pending_pages=pages,
        pending_file_id=file_id,
        price_mode=mode.value,
    )
    await edit_prompt(
        bot, chat_id, prompt_message_id,
        texts.ask_price(mode, title, pages),
        keyboards.back_to_printer_menu(),
    )


@router.message(AddWork.waiting_for_price, F.text)
async def process_work_price(
    message: Message,
    state: FSMContext,
    bot: Bot,
    db: Database,
    settings: Settings,
) -> None:
    await safe_delete(message)

    data = await state.get_data()
    chat_id = message.chat.id
    prompt_message_id: int = data["prompt_message_id"]
    mode = PriceMode(data["price_mode"])
    title: str = data["pending_title"]
    pages: int = data["pending_pages"]
    relative_path: str = data["pending_file"]

    try:
        entered = settings_service.parse_price(message.text, allow_zero=True)
    except ValueError:
        await edit_prompt(
            bot, chat_id, prompt_message_id,
            texts.PRICE_ERROR + texts.ask_price(mode, title, pages),
            keyboards.back_to_printer_menu(),
        )
        return

    person = await people_repo.get(db.conn, data["person_id"])
    if person is None:
        await discard_pending_upload(state, settings)
        await state.clear()
        await edit_prompt(
            bot, chat_id, prompt_message_id,
            "❌ Пользователь не найден. Начните добавление заново.",
            keyboards.back_to_printer_menu(),
        )
        return

    await _create_work(
        bot=bot, chat_id=chat_id, prompt_message_id=prompt_message_id,
        db=db, settings=settings, state=state,
        person=person, title=title, relative_path=relative_path,
        pages=pages, price=settings_service.calculate_price(mode, pages, entered),
        file_id=data.get("pending_file_id"),
    )


async def _create_work(
    *,
    bot: Bot,
    chat_id: int,
    prompt_message_id: int,
    db: Database,
    settings: Settings,
    state: FSMContext,
    person: Person,
    title: str,
    relative_path: str,
    pages: int,
    price: Decimal,
    file_id: str | None = None,
) -> None:
    """Создаёт работу и показывает итог. Если запись в БД не удалась, сохранённый
    PDF удаляется: он никому не нужен."""
    try:
        await works_service.add_work(
            db,
            person_id=person.id,
            title=title,
            file_path=relative_path,
            pages=pages,
            price=price,
            telegram_file_id=file_id,
        )
    except Exception:
        with contextlib.suppress(OSError):
            settings.resolve_path(relative_path).unlink(missing_ok=True)
        raise

    await state.clear()
    credit = await works_service.get_person_credit(db, person.id)
    await edit_prompt(
        bot, chat_id, prompt_message_id,
        texts.work_added(title, person.name, pages, price, credit),
        keyboards.back_to_printer_menu(),
    )
