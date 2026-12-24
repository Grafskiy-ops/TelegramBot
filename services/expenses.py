"""Расходы раздела «Принтер».

Расход принтера - это запись «Финансов» (расход, категория «Принтер»); отдельной
копии нет (см. database/expenses.py). Поэтому правка и удаление с любой стороны
(из «Принтера» или из «Финансов») сразу видны в обоих разделах.
"""

from datetime import datetime
from decimal import Decimal

from database import Database, expenses
from database.models import Expense, PaymentMethod


async def add_printer_expense(
    db: Database,
    description: str,
    amount: Decimal,
    method: PaymentMethod,
    finance_key: bytes | None = None,
) -> int:
    """Записывает расход принтера (в «Финансах» это расход категории «Принтер»
    с выбранным способом оплаты). Возвращает id расхода."""
    async with db.transaction() as conn:
        return await expenses.add(
            conn, description, amount, method, datetime.now(), finance_key=finance_key
        )


async def update_printer_expense(
    db: Database,
    expense_id: int,
    description: str,
    amount: Decimal,
    finance_key: bytes | None = None,
) -> bool:
    """Меняет описание и сумму расхода. False, если расхода уже нет.

    Возвращает True/False, а не модель Expense: при включённой защите сумм
    сумма в строке зашифрована и собрать Expense из неё нельзя."""
    async with db.transaction() as conn:
        cursor = await conn.execute(
            "SELECT 1 FROM transactions WHERE id = ? AND kind = 'expense' AND category = 'printer'",
            (expense_id,),
        )
        if await cursor.fetchone() is None:
            return False
        await expenses.update(conn, expense_id, description, amount, finance_key)
        return True


async def delete_printer_expense(db: Database, expense_id: int) -> Expense | None:
    """Удаляет расход (и запись в «Финансах»). None, если расхода уже нет."""
    async with db.transaction() as conn:
        expense = await expenses.get(conn, expense_id)
        if expense is None:
            return None
        await expenses.delete(conn, expense_id)
        return expense
