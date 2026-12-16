from aiogram import Router

from handlers.finance import edit, menu, records, statistics, transactions

router = Router(name="finance")
router.include_routers(
    menu.router,
    transactions.router,
    statistics.router,
    records.router,
    edit.router,
)
