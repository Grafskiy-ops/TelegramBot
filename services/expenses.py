"""Расходы раздела «Принтер».

Расход принтера - это запись «Финансов» (расход, категория «Принтер»); отдельной
копии нет (см. database/expenses.py). Поэтому правка и удаление с любой стороны
(из «Принтера» или из «Финансов») сразу видны в обоих разделах.
"""

from datetime import datetime
from decimal import Decimal

from database import Database
from database import expenses
from database.models import Expense, PaymentMethod


async def add_printer_expense(
    db: Database, description: str, amount: Decimal, method: PaymentMethod
) -> int:
    """Записывает расход принтера (в «Финансах» это расход категории «Принтер»
    с выбранным способом оплаты). Возвращает id расхода."""
    async with db.transaction() as conn:
        return await expenses.add(conn, description, amount, method, datetime.now())


async def update_printer_expense(
    db: Database, expense_id: int, description: str, amount: Decimal
) -> Expense | None:
    """Меняет описание и сумму расхода. None, если расхода уже нет."""
    async with db.transaction() as conn:
        if await expenses.get(conn, expense_id) is None:
            return None
        await expenses.update(conn, expense_id, description, amount)
        return await expenses.get(conn, expense_id)


async def delete_printer_expense(db: Database, expense_id: int) -> Expense | None:
    """Удаляет расход (и запись в «Финансах»). None, если расхода уже нет."""
    async with db.transaction() as conn:
        expense = await expenses.get(conn, expense_id)
        if expense is None:
            return None
        await expenses.delete(conn, expense_id)
        return expense
