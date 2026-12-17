from aiogram import Router

from handlers.shopping import add, bought, delete, menu, receipts

router = Router(name="shopping")
router.include_routers(
    menu.router,
    add.router,
    delete.router,
    bought.router,
    receipts.router,
)
