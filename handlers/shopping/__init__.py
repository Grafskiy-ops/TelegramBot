from aiogram import Router

from handlers.shopping import add, bought, cards, delete, edit, menu, receipts

router = Router(name="shopping")
router.include_routers(
    menu.router,
    add.router,
    edit.router,
    delete.router,
    bought.router,
    receipts.router,
    cards.router,
)
