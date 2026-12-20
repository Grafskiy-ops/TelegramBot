from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from database import Database
from database import people as people_repo
from handlers.printer import keyboards, texts, views
from handlers.printer.callbacks import (
    OwnersCallback,
    PeopleListCallback,
    PersonAction,
    PersonCallback,
    PrinterAction,
    PrinterCallback,
)
from handlers.printer.states import AddPerson
from handlers.printer.works import ask_for_work_file
from utils.telegram import edit_callback_message, edit_prompt, safe_delete
from utils.text import esc

router = Router(name="printer.people")


# ---- Списки -----------------------------------------------------------------


@router.callback_query(PrinterCallback.filter(F.action == PrinterAction.ADD_WORK))
async def choose_work_owner(callback: CallbackQuery, db: Database) -> None:
    await views.render_owner_picker(callback, db)
    await callback.answer()


@router.callback_query(OwnersCallback.filter())
async def choose_work_owner_page(
    callback: CallbackQuery, callback_data: OwnersCallback, db: Database
) -> None:
    await views.render_owner_picker(callback, db, callback_data.page)
    await callback.answer()


@router.callback_query(PrinterCallback.filter(F.action == PrinterAction.ALL_PEOPLE))
async def show_people(callback: CallbackQuery, db: Database) -> None:
    await views.render_people_list(callback, db)
    await callback.answer()


@router.callback_query(PeopleListCallback.filter())
async def show_people_page(
    callback: CallbackQuery, callback_data: PeopleListCallback, db: Database
) -> None:
    await views.render_people_list(
        callback, db, callback_data.flt, callback_data.page
    )
    await callback.answer()


# ---- Выбор владельца для новой работы ----------------------------------------


@router.callback_query(PersonCallback.filter(F.action == PersonAction.PICK))
async def pick_owner(
    callback: CallbackQuery,
    callback_data: PersonCallback,
    state: FSMContext,
    bot: Bot,
    db: Database,
) -> None:
    person = await people_repo.get(db.conn, callback_data.person_id)
    if person is None:
        await callback.answer("❌ Пользователь не найден.", show_alert=True)
        return

    if isinstance(callback.message, Message):
        await ask_for_work_file(
            bot=bot,
            chat_id=callback.message.chat.id,
            message_id=callback.message.message_id,
            person=person,
            state=state,
        )
    await callback.answer()


@router.callback_query(PersonCallback.filter(F.action == PersonAction.NEW))
async def ask_new_person_name(callback: CallbackQuery, state: FSMContext) -> None:
    message = await edit_callback_message(
        callback, texts.NEW_PERSON_PROMPT, keyboards.back_to_printer_menu()
    )
    if message is not None:
        await state.set_state(AddPerson.waiting_for_name)
        await state.update_data(prompt_message_id=message.message_id)
    await callback.answer()


@router.message(AddPerson.waiting_for_name, F.text)
async def process_new_person_name(
    message: Message, state: FSMContext, bot: Bot, db: Database
) -> None:
    await safe_delete(message)

    data = await state.get_data()
    prompt_message_id: int = data["prompt_message_id"]
    name = message.text.strip()

    if not name:
        await edit_prompt(
            bot, message.chat.id, prompt_message_id,
            "❌ Имя не может быть пустым.\n\n" + texts.NEW_PERSON_PROMPT,
            keyboards.back_to_printer_menu(),
        )
        return

    async with db.transaction() as conn:
        person_id = await people_repo.add(conn, name)
    person = await people_repo.get(db.conn, person_id)

    await ask_for_work_file(
        bot=bot,
        chat_id=message.chat.id,
        message_id=prompt_message_id,
        person=person,
        state=state,
    )


# ---- Управление пользователями -----------------------------------------------


@router.callback_query(PersonCallback.filter(F.action == PersonAction.OPEN))
async def open_person(
    callback: CallbackQuery,
    callback_data: PersonCallback,
    state: FSMContext,
    db: Database,
) -> None:
    # Сюда ведёт «Назад» из запросов имени и суммы: сбрасываем незаконченный ввод.
    await state.clear()
    if await views.render_person_card(
        callback, db, callback_data.person_id, callback_data.page
    ):
        await callback.answer()


@router.callback_query(PersonCallback.filter(F.action == PersonAction.REMOVE))
async def confirm_remove_person(
    callback: CallbackQuery, callback_data: PersonCallback, db: Database
) -> None:
    """Вместе с пользователем теряются учтённые суммы, поэтому сначала спрашиваем."""
    person = await people_repo.get(db.conn, callback_data.person_id)
    if person is None:
        await callback.answer("❌ Пользователь не найден.", show_alert=True)
        return

    await edit_callback_message(
        callback,
        texts.confirm_remove_person(person),
        keyboards.confirm_remove_person(person),
    )
    await callback.answer()


@router.callback_query(PersonCallback.filter(F.action == PersonAction.REMOVE_YES))
async def remove_person(
    callback: CallbackQuery, callback_data: PersonCallback, db: Database
) -> None:
    person = await people_repo.get(db.conn, callback_data.person_id)

    if person is None:
        result = "❌ Пользователь не найден."
    else:
        try:
            async with db.transaction() as conn:
                await people_repo.delete(conn, person.id)
        except people_repo.PersonHasWorksError:
            result = (
                f"❌ Нельзя удалить «{esc(person.name)}»: у него есть работы. "
                "Сначала удалите их (в карточке есть «Удалить все работы»)."
            )
        else:
            result = f"✅ Пользователь «{esc(person.name)}» удалён."

    await views.render_people_list(callback, db, notice=result)
    await callback.answer()
