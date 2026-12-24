"""Операции над пользователем «Принтера» сразу по нескольким таблицам.

Все функции выполняются одной транзакцией: либо применяются все изменения
(работы, долг, доход в «Финансах»), либо ни одного.

Как устроен долг. people.debt = «стоимость неоплаченных работ + долг за уже
удалённые работы - предоплата клиента». Принятые деньги уменьшают долг, а излишек
делает его отрицательным (это и есть предоплата, см. services/works.py).
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from database import Database, people, transactions, works
from database.models import Category, PaymentMethod, Person, TransactionKind, Work
from services import works as works_service


class PersonNotFoundError(LookupError):
    """Пользователя не существует (например, его уже удалили)."""


class WorksNotPrintedError(ValueError):
    """Есть нераспечатанные работы: действие пока недоступно."""

    def __init__(self, count: int) -> None:
        super().__init__(f"{count} works are not printed")
        self.count = count


class WorksNotFinishedError(ValueError):
    """Есть неоплаченные или нераспечатанные работы: удалять всё рано."""

    def __init__(self, unpaid: int, unprinted: int) -> None:
        super().__init__(f"{unpaid} unpaid, {unprinted} unprinted")
        self.unpaid = unpaid
        self.unprinted = unprinted


class NothingToPayError(ValueError):
    """Неоплаченных работ нет."""


class NoDebtError(ValueError):
    """У клиента нет долга, закрывать нечего."""


@dataclass(frozen=True, slots=True)
class PersonOverview:
    person: Person
    works: list[Work]  # новые сверху
    credit: Decimal  # предоплата по неоплаченным работам

    @property
    def unpaid(self) -> list[Work]:
        return [work for work in self.works if not work.is_paid]

    @property
    def unprinted(self) -> list[Work]:
        return [work for work in self.works if not work.is_printed]

    @property
    def unpaid_total(self) -> Decimal:
        return sum((work.price for work in self.unpaid), Decimal(0))

    @property
    def works_due(self) -> Decimal:
        """Сколько нужно принять, чтобы закрыть все неоплаченные работы."""
        return max(Decimal(0), self.unpaid_total - self.credit)


async def get_overview(db: Database, person_id: int) -> PersonOverview | None:
    person = await people.get(db.conn, person_id)
    if person is None:
        return None
    person_works = await works.get_by_person(db.conn, person_id)
    credit = await works_service.get_person_credit(db, person_id)
    return PersonOverview(person, person_works, credit)


async def rename(db: Database, person_id: int, name: str) -> bool:
    async with db.transaction() as conn:
        return await people.rename(conn, person_id, name)


async def set_debt(db: Database, person_id: int, debt: Decimal) -> bool:
    """Ручная правка долга клиента: новое значение заменяет текущее.

    Деньги при этом не принимаются, записей в «Финансах» не создаётся: это просто
    исправление суммы долга (например, поправить ошибку или внести старый долг).
    """
    async with db.transaction() as conn:
        return await people.set_debt(conn, person_id, debt)


# ---- «Оплачены все работы» --------------------------------------------------------


@dataclass(frozen=True, slots=True)
class AllPaidResult:
    paid_works: int  # у скольких работ выставлена оплата
    received: Decimal  # сколько денег принято всего
    credit_after: Decimal  # предоплата клиента после оплаты


async def mark_all_paid(
    db: Database,
    person_id: int,
    method: PaymentMethod | None,
    finance_key: bytes | None = None,
) -> AllPaidResult:
    """Ставит «Оплачена» всем неоплаченным работам пользователя.

    Допустимо, только если все его работы распечатаны. Каждая работа оплачивается
    так же, как по кнопке «Оплачена» → «Продолжить»: сначала в счёт предоплаты
    клиента, остальное - деньгами с выбранным способом (отдельный доход
    в «Финансах» на каждую работу, поэтому оплату любой из них можно отменить).
    """
    async with db.transaction() as conn:
        if await people.get(conn, person_id) is None:
            raise PersonNotFoundError
        person_works = await works.get_by_person(conn, person_id)
        unprinted = sum(1 for work in person_works if not work.is_printed)
        if unprinted:
            raise WorksNotPrintedError(unprinted)
        unpaid = [work for work in reversed(person_works) if not work.is_paid]
        if not unpaid:
            raise NothingToPayError

        received = Decimal(0)
        for work in unpaid:  # от старых к новым
            result = await works_service.mark_paid_in(conn, work.id, method, finance_key=finance_key)
            received += result.received
        credit_after = await works_service.credit_in(conn, person_id)
        return AllPaidResult(len(unpaid), received, credit_after)


# ---- «Удалить все работы» ---------------------------------------------------------


async def delete_all_works(db: Database, person_id: int) -> list[Work]:
    """Удаляет все работы пользователя; допустимо, только если все они оплачены
    и распечатаны. Возвращает удалённые работы (чтобы удалить их файлы с диска).
    Долг пользователя не меняется."""
    async with db.transaction() as conn:
        if await people.get(conn, person_id) is None:
            raise PersonNotFoundError
        person_works = await works.get_by_person(conn, person_id)
        unpaid = sum(1 for work in person_works if not work.is_paid)
        unprinted = sum(1 for work in person_works if not work.is_printed)
        if unpaid or unprinted:
            raise WorksNotFinishedError(unpaid, unprinted)
        for work in person_works:
            await works.delete(conn, work.id)
        return person_works


# ---- «Оплачен долг» / аванс -------------------------------------------------------


@dataclass(frozen=True, slots=True)
class DebtPaymentResult:
    person: Person  # после оплаты
    received: Decimal  # сколько принято
    debt_before: Decimal
    debt_after: Decimal  # отрицательный: предоплата


async def pay_debt(
    db: Database,
    person_id: int,
    method: PaymentMethod,
    amount: Decimal | None = None,
    finance_key: bytes | None = None,
) -> DebtPaymentResult:
    """Принимает оплату в счёт долга пользователя.

    amount=None - закрыть весь долг (кнопка «Продолжить»). Иначе принимается
    введённая сумма; если она больше долга (или долга нет), остаток становится
    предоплатой клиента и сам зачтётся при оплате следующих работ.

    Деньги учитываются так же, как при оплате работы: «получено» растёт, долг
    уменьшается, а в «Финансах» появляется доход (категория «Принтер»).
    """
    async with db.transaction() as conn:
        person = await people.get(conn, person_id)
        if person is None:
            raise PersonNotFoundError
        if amount is None:
            if person.debt <= 0:
                raise NoDebtError
            amount = person.debt
        if amount <= 0:
            raise ValueError("amount must be positive")

        title = (
            f"Погашение долга — {person.name}"
            if person.debt > 0
            else f"Аванс — {person.name}"
        )
        await transactions.add(
            conn,
            kind=TransactionKind.INCOME,
            method=method,
            category=Category.PRINTER,
            custom_title=title,
            amount=amount,
            created_at=datetime.now(),
            finance_key=finance_key,
        )
        await people.register_payment(conn, person_id, amount)
        updated = await people.get(conn, person_id)
        return DebtPaymentResult(updated, amount, person.debt, updated.debt)
