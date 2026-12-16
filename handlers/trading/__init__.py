from aiogram import Router

from handlers.trading import add, analytics, edit, menu, records, statistics

router = Router(name="trading")
router.include_routers(
    menu.router,
    add.router,
    statistics.router,
    analytics.router,
    records.router,
    edit.router,
)
