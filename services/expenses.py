"""Расходы раздела «Принтер».

Каждый расход принтера хранится дважды: в таблице expenses (статистика принтера)
и в «Финансах» (категория «Принтер»). Записи связаны (expenses.transaction_id),
поэтому правка и удаление действуют на обе сразу, с какой бы стороны их ни сделали:
* удалили расход в «Принтере» - исчезла и запись в «Финансах»;
* удалили запись в «Финансах» - расход принтера удаляется вместе с ней (ON DELETE CASCADE);
* поправили сумму или дату в «Финансах» - они же меняются у расхода принтера
  (см. services/finance.py).
"""

from datetime import datetime
from decimal import Decimal

from database import Database
from database import expenses, transactions
from database.models import Category, Expense, PaymentMethod, TransactionKind


async def add_printer_expense(
    db: Database, description: str, amount: int, method: PaymentMethod
) -> int:
    """Записывает расход принтера и дублирует его в «Финансы».

    В финансах он попадает в расходы с категорией «Принтер» с выбранным
    способом оплаты (наличные или безнал).
    Обе записи создаются одной транзакцией: либо обе, либо ни одной.
    Возвращает id расхода.
    """
    now = datetime.now()
    async with db.transaction() as conn:
        transaction_id = await transactions.add(
            conn,
            kind=TransactionKind.EXPENSE,
            method=method,
            category=Category.PRINTER,
            custom_title=description,
            amount=Decimal(amount),
            created_at=now,
        )
        return await expenses.add(conn, description, amount, now, transaction_id)


async def update_printer_expense(
    db: Database, expense_id: int, description: str, amount: int
) -> Expense | None:
    """Меняет описание и сумму расхода и той же записи в «Финансах».
    None, если расхода уже нет."""
    async with db.transaction() as conn:
        expense = await expenses.get(conn, expense_id)
        if expense is None:
            return None
        await expenses.update(conn, expense_id, description, amount)
        if expense.transaction_id is not None:
            await transactions.set_amount(conn, expense.transaction_id, Decimal(amount))
            await transactions.set_title(conn, expense.transaction_id, description)
        return await expenses.get(conn, expense_id)


async def delete_printer_expense(db: Database, expense_id: int) -> Expense | None:
    """Удаляет расход и парную запись в «Финансах». None, если расхода уже нет."""
    async with db.transaction() as conn:
        expense = await expenses.get(conn, expense_id)
        if expense is None:
            return None
        if expense.transaction_id is not None:
            # Расход принтера удалится сам (ON DELETE CASCADE); на случай
            # отключённых внешних ключей удаляем и явно.
            await transactions.delete(conn, expense.transaction_id)
        await expenses.delete(conn, expense_id)
        return expense
