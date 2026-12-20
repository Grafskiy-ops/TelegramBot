"""Действия в карточке пользователя: переименование, групповая оплата и удаление
работ, оплата долга (или аванс)."""

import contextlib

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from config import Settings
from database import Database
from database import people as people_repo
from database.money import from_cents
from handlers.printer import keyboards, texts, views
from handlers.printer.callbacks import (
    PersonAction,
    PersonCallback,
    PersonPayCallback,
    PersonPayKind,
)
from handlers.printer.states import PayDebt, RenamePerson
from services import people as people_service
from services import printer_settings as settings_service
from database.models import PaymentMethod
from utils.telegram import edit_callback_message, edit_prompt, safe_delete
from utils.text import esc

router = Router(name="printer.person")

MAX_NAME_LENGTH = 64
PERSON_NOT_FOUND = "❌ Пользователь не найден."


# ---- Переименование -------------------------------------------------------------


@router.callback_query(PersonCallback.filter(F.action == PersonAction.RENAME))
async def ask_new_name(
    callback: CallbackQuery,
    callback_data: PersonCallback,
    state: FSMContext,
    db: Database,
) -> None:
    person = await people_repo.get(db.conn, callback_data.person_id)
    if person is None:
        await callback.answer(PERSON_NOT_FOUND, show_alert=True)
        return
    message = await edit_callback_message(
        callback, texts.rename_prompt(person.name), keyboards.back_to_person(person.id)
    )
    if message is not None:
        await state.set_state(RenamePerson.waiting_for_name)
        await state.set_data(
            {"person_id": person.id, "prompt_message_id": message.message_id}
        )
    await callback.answer()


@router.message(RenamePerson.waiting_for_name, F.text)
async def process_new_name(
    message: Message, state: FSMContext, bot: Bot, db: Database
) -> None:
    await safe_delete(message)
    data = await state.get_data()
    person_id: int = data["person_id"]
    prompt_id: int = data["prompt_message_id"]
    chat_id = message.chat.id
    name = " ".join(message.text.split())

    person = await people_repo.get(db.conn, person_id)
    if person is None:
        await state.clear()
        await edit_prompt(
            bot, chat_id, prompt_id, PERSON_NOT_FOUND, keyboards.back_to_printer_menu()
        )
        return
    if not name or len(name) > MAX_NAME_LENGTH:
        error = (
            texts.NAME_EMPTY_ERROR
            if not name
            else f"❌ Имя слишком длинное (максимум {MAX_NAME_LENGTH} символов).\n\n"
        )
        await edit_prompt(
            bot, chat_id, prompt_id, error + texts.rename_prompt(person.name),
            keyboards.back_to_person(person_id),
        )
        return

    await people_service.rename(db, person_id, name)
    await state.clear()
    content = await views.person_card_content(
        db, person_id, notice=f"✅ Пользователь переименован: «{esc(name)}»."
    )
    await edit_prompt(bot, chat_id, prompt_id, *content)


# ---- «Оплачены все работы» -------------------------------------------------------------


@router.callback_query(PersonCallback.filter(F.action == PersonAction.PAY_WORKS))
async def choose_works_payment(
    callback: CallbackQuery, callback_data: PersonCallback, db: Database
) -> None:
    overview = await people_service.get_overview(db, callback_data.person_id)
    if overview is None:
        await callback.answer(PERSON_NOT_FOUND, show_alert=True)
        return
    if not overview.unpaid:
        await callback.answer(
            texts.NO_UNPAID_WORKS if overview.works else texts.NO_WORKS, show_alert=True
        )
        return
    if overview.unprinted:
        await callback.answer(
            texts.not_all_printed(len(overview.unprinted)), show_alert=True
        )
        return

    await edit_callback_message(
        callback,
        texts.pay_works_screen(overview),
        keyboards.pay_works_methods(
            overview.person.id, need_money=overview.works_due > 0
        ),
    )
    await callback.answer()


@router.callback_query(PersonPayCallback.filter(F.kind == PersonPayKind.WORKS))
async def pay_all_works(
    callback: CallbackQuery, callback_data: PersonPayCallback, db: Database
) -> None:
    method = (
        None
        if callback_data.method is PaymentMethod.UNSPECIFIED
        else callback_data.method
    )
    try:
        result = await people_service.mark_all_paid(
            db, callback_data.person_id, method
        )
    except people_service.PersonNotFoundError:
        await callback.answer(PERSON_NOT_FOUND, show_alert=True)
        return
    except people_service.WorksNotPrintedError as error:
        await callback.answer(texts.not_all_printed(error.count), show_alert=True)
        return
    except people_service.NothingToPayError:
        await callback.answer(texts.NO_UNPAID_WORKS, show_alert=True)
        return
    except ValueError:
        # Нужны деньги, а способ оплаты не выбран: данные успели измениться.
        await callback.answer(
            "Данные изменились. Нажмите «Оплачены все работы» заново.",
            show_alert=True,
        )
        return

    person = await people_repo.get(db.conn, callback_data.person_id)
    await views.render_person_card(
        callback, db, callback_data.person_id, 0, texts.all_paid(person, result)
    )
    await callback.answer()


# ---- «Удалить все работы» --------------------------------------------------------------


@router.callback_query(PersonCallback.filter(F.action == PersonAction.DELETE_WORKS))
async def confirm_delete_all_works(
    callback: CallbackQuery, callback_data: PersonCallback, db: Database
) -> None:
    overview = await people_service.get_overview(db, callback_data.person_id)
    if overview is None:
        await callback.answer(PERSON_NOT_FOUND, show_alert=True)
        return
    if not overview.works:
        await callback.answer(texts.NO_WORKS, show_alert=True)
        return
    if overview.unpaid or overview.unprinted:
        await callback.answer(
            texts.not_all_finished(len(overview.unpaid), len(overview.unprinted)),
            show_alert=True,
        )
        return

    await edit_callback_message(
        callback,
        texts.confirm_delete_all_works(overview),
        keyboards.confirm_delete_all_works(overview.person.id),
    )
    await callback.answer()


@router.callback_query(PersonCallback.filter(F.action == PersonAction.DELETE_WORKS_YES))
async def delete_all_works(
    callback: CallbackQuery,
    callback_data: PersonCallback,
    db: Database,
    settings: Settings,
) -> None:
    try:
        deleted = await people_service.delete_all_works(db, callback_data.person_id)
    except people_service.PersonNotFoundError:
        await callback.answer(PERSON_NOT_FOUND, show_alert=True)
        return
    except people_service.WorksNotFinishedError as error:
        await callback.answer(
            texts.not_all_finished(error.unpaid, error.unprinted), show_alert=True
        )
        return

    # Файлы удаляем только после того, как записи в БД успешно удалены.
    for work in deleted:
        with contextlib.suppress(OSError):
            settings.resolve_path(work.file_path).unlink(missing_ok=True)

    person = await people_repo.get(db.conn, callback_data.person_id)
    await views.render_person_card(
        callback, db, callback_data.person_id, 0,
        texts.all_works_deleted(person, len(deleted)),
    )
    await callback.answer()


# ---- «Оплачен долг» / аванс -----------------------------------------------------------
#
# Как и при оплате работы: «Ввести сумму» или «Продолжить» (закрыть весь долг),
# затем способ оплаты. Деньги попадают в «Финансы» доходом.


@router.callback_query(PersonCallback.filter(F.action == PersonAction.PAY_DEBT))
async def choose_debt_action(
    callback: CallbackQuery,
    callback_data: PersonCallback,
    state: FSMContext,
    db: Database,
) -> None:
    await state.clear()  # сюда же ведёт «Назад» из выбора способа и из запроса суммы
    person = await people_repo.get(db.conn, callback_data.person_id)
    if person is None:
        await callback.answer(PERSON_NOT_FOUND, show_alert=True)
        return
    await edit_callback_message(
        callback, texts.pay_debt_choice(person), keyboards.pay_debt_choice(person)
    )
    await callback.answer()


@router.callback_query(PersonCallback.filter(F.action == PersonAction.DEBT_CONTINUE))
async def pay_whole_debt(
    callback: CallbackQuery, callback_data: PersonCallback, db: Database
) -> None:
    person = await people_repo.get(db.conn, callback_data.person_id)
    if person is None:
        await callback.answer(PERSON_NOT_FOUND, show_alert=True)
        return
    if person.debt <= 0:
        await callback.answer(texts.NO_DEBT, show_alert=True)
        return
    await edit_callback_message(
        callback,
        texts.choose_debt_method(person, person.debt),
        keyboards.debt_method_picker(person.id, person.debt),
    )
    await callback.answer()


@router.callback_query(PersonCallback.filter(F.action == PersonAction.DEBT_ENTER))
async def ask_debt_amount(
    callback: CallbackQuery,
    callback_data: PersonCallback,
    state: FSMContext,
    db: Database,
) -> None:
    person = await people_repo.get(db.conn, callback_data.person_id)
    if person is None:
        await callback.answer(PERSON_NOT_FOUND, show_alert=True)
        return
    message = await edit_callback_message(
        callback, texts.ask_debt_amount(person), keyboards.back_to_debt_choice(person.id)
    )
    if message is not None:
        await state.set_state(PayDebt.waiting_for_amount)
        await state.set_data(
            {"person_id": person.id, "prompt_message_id": message.message_id}
        )
    await callback.answer()


@router.message(PayDebt.waiting_for_amount, F.text)
async def process_debt_amount(
    message: Message, state: FSMContext, bot: Bot, db: Database
) -> None:
    await safe_delete(message)
    data = await state.get_data()
    person_id: int = data["person_id"]
    prompt_id: int = data["prompt_message_id"]
    chat_id = message.chat.id

    person = await people_repo.get(db.conn, person_id)
    if person is None:
        await state.clear()
        await edit_prompt(
            bot, chat_id, prompt_id, PERSON_NOT_FOUND, keyboards.back_to_printer_menu()
        )
        return

    try:
        amount = settings_service.parse_price(message.text, allow_zero=False)
    except ValueError:
        await edit_prompt(
            bot, chat_id, prompt_id,
            texts.DEBT_AMOUNT_ERROR + texts.ask_debt_amount(person),
            keyboards.back_to_debt_choice(person_id),
        )
        return

    await state.clear()
    await edit_prompt(
        bot, chat_id, prompt_id,
        texts.choose_debt_method(person, amount),
        keyboards.debt_method_picker(person_id, amount),
    )


@router.callback_query(PersonPayCallback.filter(F.kind == PersonPayKind.DEBT))
async def pay_debt(
    callback: CallbackQuery, callback_data: PersonPayCallback, db: Database
) -> None:
    if callback_data.method is PaymentMethod.UNSPECIFIED:
        await callback.answer("Выберите способ оплаты.", show_alert=True)
        return
    amount = None if callback_data.amount < 0 else from_cents(callback_data.amount)
    try:
        result = await people_service.pay_debt(
            db, callback_data.person_id, callback_data.method, amount
        )
    except people_service.PersonNotFoundError:
        await callback.answer(PERSON_NOT_FOUND, show_alert=True)
        return
    except people_service.NoDebtError:
        await callback.answer(texts.NO_DEBT, show_alert=True)
        return

    await views.render_person_card(
        callback, db, callback_data.person_id, 0, texts.debt_paid(result)
    )
    await callback.answer()
