from aiogram import Router

from handlers.printer import expenses, menu, people, settings, works

router = Router(name="printer")
router.include_routers(
    menu.router,
    people.router,
    works.router,
    expenses.router,
    settings.router,
)
