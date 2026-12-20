from aiogram import Router

from handlers.printer import expenses, menu, people, person, settings, works

router = Router(name="printer")
router.include_routers(
    menu.router,
    people.router,
    person.router,
    works.router,
    expenses.router,
    settings.router,
)
