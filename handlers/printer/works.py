import contextlib
import logging
import uuid
from pathlib import Path

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, FSInputFile, Message

from config import Settings
from database import Database
from database import people as people_repo
from database import works as works_repo
from database.models import PriceMode, Person, Work
from handlers.printer import keyboards, texts
from handlers.printer.callbacks import (
    PayMethodCallback,
    PrinterAction,
    PrinterCallback,
    WorkAction,
    WorkCallback,
)
from handlers.printer.states import AddWork, PayWork
from services import printer_settings as settings_service
from services import works as works_service
from services.pdf import InvalidPdfError, count_pages
from utils.pending import discard_pending_upload
from utils.telegram import edit_callback_message, edit_prompt, safe_delete
from utils.text import esc

logger = logging.getLogger(__name__)

router = Router(name="printer.works")


# ---- Список и карточка работы ------------------------------------------------


@router.callback_query(PrinterCallback.filter(F.action == PrinterAction.ALL_WORKS))
async def show_works(callback: CallbackQuery, db: Database) -> None:
    works = await works_repo.get_all(db.conn)
    await edit_callback_message(callback, texts.WORKS_LIST, keyboards.works_list(works))
    await callback.answer()


async def _show_work_card(callback: CallbackQuery, work: Work, notice: str) -> None:
    await edit_callback_message(
        callback, texts.work_card(notice), keyboards.work_card(work)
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

    await _show_work_card(callback, work, f"📄 Выбрана работа: {esc(work.title)}")
    await callback.answer()


# ---- Оплата работы -----------------------------------------------------------
#
# «Оплачена» -> два варианта:
#   «Продолжить»              -> клиент платит ровно «к оплате» -> способ оплаты
#   «Ввести оплаченную сумму» -> вводится сумма (можно больше) -> способ оплаты
# Если работа полностью закрыта предоплатой клиента, деньги принимать не нужно,
# и способ оплаты не спрашивается.


async def _show_paid_already(callback: CallbackQuery, work: Work) -> None:
    await _show_work_card(
        callback, work, f"ℹ️ Работа «{esc(work.title)}» уже оплачена."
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
        await _show_paid_already(callback, info.work)
        await callback.answer()
        return

    await edit_callback_message(
        callback, texts.pay_choice(info), keyboards.pay_choice(info.work)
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
        await _show_paid_already(callback, info.work)
        await callback.answer()
        return

    if info.due == 0:
        # Предоплаты хватает на всю работу: деньги принимать не нужно.
        result = await works_service.mark_paid(db, info.work.id, None, 0)
        await _show_work_card(callback, result.work, texts.work_paid(result, None))
    else:
        await edit_callback_message(
            callback,
            texts.choose_pay_method(info, info.due),
            keyboards.pay_method_picker(info.work, info.due),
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
        await _show_paid_already(callback, info.work)
        await callback.answer()
        return

    message = await edit_callback_message(
        callback, texts.ask_pay_amount(info), keyboards.back_to_work(info.work.id)
    )
    if message is not None:
        await state.set_state(PayWork.waiting_for_amount)
        await state.set_data(
            {"work_id": info.work.id, "prompt_message_id": message.message_id}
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
    chat_id = message.chat.id

    info = await works_service.get_payment_info(db, work_id)
    if info is None or info.work.is_paid:
        await state.clear()
        problem = "❌ Работа не найдена." if info is None else "ℹ️ Работа уже оплачена."
        await edit_prompt(bot, chat_id, prompt_id, problem, keyboards.back_to_printer_menu())
        return

    back = keyboards.back_to_work(work_id)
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
        result = await works_service.mark_paid(db, work_id, None, 0)
        await edit_prompt(
            bot, chat_id, prompt_id,
            texts.work_card(texts.work_paid(result, None)),
            keyboards.work_card(result.work),
        )
        return

    await edit_prompt(
        bot, chat_id, prompt_id,
        texts.choose_pay_method(info, amount),
        keyboards.pay_method_picker(info.work, amount),
    )


@router.callback_query(PayMethodCallback.filter())
async def mark_paid(
    callback: CallbackQuery, callback_data: PayMethodCallback, db: Database
) -> None:
    amount = None if callback_data.amount < 0 else callback_data.amount
    try:
        result = await works_service.mark_paid(
            db, callback_data.work_id, callback_data.method, amount
        )
    except works_service.PaymentTooSmallError as error:
        await callback.answer(
            f"Данные изменились: нужно не меньше {error.minimum}. "
            "Нажмите «Оплачена» заново.",
            show_alert=True,
        )
        return

    if result is None:
        await callback.answer("❌ Работа не найдена.", show_alert=True)
        return
    if result.already_paid:
        await _show_paid_already(callback, result.work)
    else:
        await _show_work_card(
            callback, result.work, texts.work_paid(result, callback_data.method)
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

    await _show_work_card(callback, result.work, texts.work_unpaid(result))
    await callback.answer()


@router.callback_query(WorkCallback.filter(F.action == WorkAction.PRINTED))
async def mark_printed(
    callback: CallbackQuery, callback_data: WorkCallback, db: Database
) -> None:
    work = await works_service.mark_printed(db, callback_data.work_id)
    if work is None:
        await callback.answer("❌ Работа не найдена.", show_alert=True)
        return

    await _show_work_card(
        callback, work, f"✅ Работе - {esc(work.title)}, установлен статус 'распечатана'"
    )
    await callback.answer()


@router.callback_query(WorkCallback.filter(F.action == WorkAction.SEND))
async def send_work_file(
    callback: CallbackQuery,
    callback_data: WorkCallback,
    db: Database,
    settings: Settings,
) -> None:
    work = await works_repo.get(db.conn, callback_data.work_id)
    if work is None:
        await callback.answer("❌ Работа не найдена.", show_alert=True)
        return

    path = settings.resolve_path(work.file_path)
    if not path.is_file() or not isinstance(callback.message, Message):
        await callback.answer("❌ Файл работы не найден на диске.", show_alert=True)
        return

    await callback.message.answer_document(
        FSInputFile(path, filename=f"{work.title}.pdf")
    )
    await callback.answer()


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
        callback, texts.confirm_remove_work(work), keyboards.confirm_remove_work(work)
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

    works = await works_repo.get_all(db.conn)
    await edit_callback_message(
        callback,
        f"{result}\n\n{texts.WORKS_LIST}",
        keyboards.works_list(works),
    )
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
            pages=pages, price=price,
        )
        return

    # Включён ручной ввод цены: файл уже сохранён, но работу создадим только
    # когда узнаем цену. Пока всё нужное лежит в состоянии диалога.
    await state.set_state(AddWork.waiting_for_price)
    await state.update_data(
        pending_file=relative_path,
        pending_title=title,
        pending_pages=pages,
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
    price: int,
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
