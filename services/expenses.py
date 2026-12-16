"""Расходы раздела «Принтер»."""

from datetime import datetime
from decimal import Decimal

from database import Database
from database import expenses, transactions
from database.models import Category, PaymentMethod, TransactionKind


async def add_printer_expense(
    db: Database, description: str, amount: int, method: PaymentMethod
) -> None:
    """Записывает расход принтера и дублирует его в «Финансы».

    В финансах он попадает в расходы с категорией «Принтер» с выбранным
    способом оплаты (наличные или безнал).
    Обе записи создаются одной транзакцией: либо обе, либо ни одной.
    """
    now = datetime.now()
    async with db.transaction() as conn:
        await expenses.add(conn, description, amount, now)
        await transactions.add(
            conn,
            kind=TransactionKind.EXPENSE,
            method=method,
            category=Category.PRINTER,
            custom_title=description,
            amount=Decimal(amount),
            created_at=now,
        )
