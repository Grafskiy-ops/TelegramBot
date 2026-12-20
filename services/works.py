"""Операции с работами, которые затрагивают сразу несколько таблиц.

Каждая функция выполняется в одной транзакции: либо применяются все
изменения (работа + долг пользователя), либо ни одного.
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

import aiosqlite

from database import Database
from database import people, transactions, works
from database.models import Category, PaymentMethod, TransactionKind, Work


async def add_work(
    db: Database,
    *,
    person_id: int,
    title: str,
    file_path: str,
    pages: int,
    price: Decimal,
    telegram_file_id: str | None = None,
) -> int:
    """Создаёт работу и увеличивает долг пользователя на её стоимость.

    telegram_file_id - file_id загруженного PDF: по нему работу можно отправить
    снова, даже если файла в storage/ уже нет."""
    async with db.transaction() as conn:
        work_id = await works.insert(
            conn,
            person_id=person_id,
            title=title,
            file_path=file_path,
            pages=pages,
            price=price,
            created_at=datetime.now(),
            telegram_file_id=telegram_file_id,
        )
        await people.change_debt(conn, person_id, price)
    return work_id


def _income_title(work: Work) -> str:
    """Название дохода в «Финансах» для оплаты этой работы."""
    return f"{work.title} — {work.person_name}"


async def _credit(conn: aiosqlite.Connection, person_id: int) -> Decimal:
    """Предоплата клиента: сколько он заплатил вперёд, сверх своих неоплаченных работ.

    Поле «долг» у пользователя всегда равно «стоимость неоплаченных работ
    минус предоплата». Поэтому предоплата = стоимость неоплаченных работ - долг
    (отрицательный долг и есть предоплата). Если данные когда-то правили вручную и
    получилось отрицательное число, считаем, что предоплаты нет.
    """
    person = await people.get(conn, person_id)
    unpaid = await works.sum_unpaid_prices(conn, person_id)
    return max(Decimal(0), unpaid - person.debt)


async def get_person_credit(db: Database, person_id: int) -> Decimal:
    return await _credit(db.conn, person_id)


async def credit_in(conn: aiosqlite.Connection, person_id: int) -> Decimal:
    """Предоплата клиента внутри уже открытой транзакции."""
    return await _credit(conn, person_id)


@dataclass(frozen=True, slots=True)
class PaymentInfo:
    """Что нужно знать перед тем, как принять оплату за работу."""

    work: Work
    credit: Decimal  # предоплата клиента сейчас
    due: Decimal  # сколько ещё нужно принять, чтобы закрыть работу: цена минус предоплата

    def credit_after(self, paid: Decimal) -> Decimal:
        """Какая предоплата будет у клиента, если он сейчас отдаст `paid`."""
        return self.credit + paid - self.work.price


async def get_payment_info(db: Database, work_id: int) -> PaymentInfo | None:
    work = await works.get(db.conn, work_id)
    if work is None:
        return None
    credit = await _credit(db.conn, work.person_id)
    return PaymentInfo(work=work, credit=credit, due=max(Decimal(0), work.price - credit))


class PaymentTooSmallError(ValueError):
    """Клиент отдал меньше, чем нужно, чтобы закрыть работу."""

    def __init__(self, minimum: Decimal) -> None:
        super().__init__(f"amount is below the minimum {minimum}")
        self.minimum = minimum


@dataclass(frozen=True, slots=True)
class PaymentResult:
    work: Work
    already_paid: bool  # работа и так была оплачена: ничего не менялось
    received: Decimal  # сколько денег принято сейчас
    credit_before: Decimal  # предоплата клиента до оплаты
    credit_after: Decimal  # предоплата клиента после оплаты


async def mark_paid(
    db: Database,
    work_id: int,
    method: PaymentMethod | None,
    amount: Decimal | None = None,
) -> PaymentResult | None:
    """Отмечает работу оплаченной.

    amount: сколько денег клиент отдал сейчас. По умолчанию столько, сколько
    ещё нужно для закрытия работы (цена минус его предоплата). Можно отдать
    больше: излишек остаётся у клиента предоплатой (в поле «долг» со знаком
    минус) и сам зачтётся при оплате его следующих работ. Меньше нужного
    нельзя (PaymentTooSmallError).

    Принятые деньги: «получено» растёт, долг уменьшается, а в «Финансах»
    появляется доход на принятую сумму (с выбранным способом оплаты). Если
    деньги принимать не нужно (работа закрыта предоплатой), дохода нет и
    способ оплаты не требуется.

    Повторный вызов безопасен: деньги второй раз не засчитываются.
    Возвращает None, если работы не существует.
    """
    async with db.transaction() as conn:
        return await mark_paid_in(conn, work_id, method, amount)


async def mark_paid_in(
    conn: aiosqlite.Connection,
    work_id: int,
    method: PaymentMethod | None,
    amount: Decimal | None = None,
) -> PaymentResult | None:
    """mark_paid внутри уже открытой транзакции (её открывает вызывающий код)."""
    work = await works.get(conn, work_id)
    if work is None:
        return None

    credit_before = await _credit(conn, work.person_id)
    if work.is_paid:
        return PaymentResult(work, True, Decimal(0), credit_before, credit_before)

    due = max(Decimal(0), work.price - credit_before)
    paid = due if amount is None else amount
    if paid < due:
        raise PaymentTooSmallError(due)
    if paid > 0 and method is None:
        raise ValueError("Для приёма денег нужен способ оплаты.")

    transaction_id = None
    if paid > 0:
        transaction_id = await transactions.add(
            conn,
            kind=TransactionKind.INCOME,
            method=method,
            category=Category.PRINTER,
            custom_title=_income_title(work),
            amount=paid,
            created_at=datetime.now(),
        )
    await works.set_paid(conn, work_id, transaction_id, paid)
    await people.register_payment(conn, work.person_id, paid)

    credit_after = await _credit(conn, work.person_id)
    return PaymentResult(
        await works.get(conn, work_id), False, paid, credit_before, credit_after
    )


@dataclass(frozen=True, slots=True)
class UnpayResult:
    work: Work
    changed: bool  # False: работа и не была оплачена, ничего не менялось
    income_expected: bool  # деньги принимались, значит в «Финансах» должен быть доход
    income_removed: bool  # этот доход найден и удалён


async def unmark_paid(db: Database, work_id: int) -> UnpayResult | None:
    """Отменяет оплату: «получено» -> обратно в долг, доход из «Финансов» удаляется.

    Доход ищется по сохранённой ссылке. У оплат, сделанных до появления ссылки,
    запись ищется по названию и сумме (категория «Принтер»). Если её удалили или
    изменили вручную, ничего лишнего не трогаем: income_removed будет False и
    пользователю стоит проверить «Финансы».
    Возвращает None, если работы не существует.
    """
    async with db.transaction() as conn:
        work = await works.get(conn, work_id)
        if work is None:
            return None
        if not work.is_paid:
            return UnpayResult(work, False, False, False)

        # Сколько денег принято при оплате (у старых оплат поле пустое: платили цену).
        paid = work.price if work.paid_amount is None else work.paid_amount
        expected = paid > 0
        removed = False
        if expected:
            transaction_id = work.paid_transaction_id
            if transaction_id is None:
                found = await transactions.find_printer_income(
                    conn, _income_title(work), paid
                )
                transaction_id = found.id if found else None
            if transaction_id is not None:
                removed = await transactions.delete(conn, transaction_id)

        await works.set_unpaid(conn, work_id)
        await people.reverse_payment(conn, work.person_id, paid)
        return UnpayResult(await works.get(conn, work_id), True, expected, removed)


async def mark_printed(db: Database, work_id: int) -> Work | None:
    async with db.transaction() as conn:
        if await works.get(conn, work_id) is None:
            return None
        await works.set_printed(conn, work_id)
        return await works.get(conn, work_id)


async def mark_unprinted(db: Database, work_id: int) -> Work | None:
    """Откатывает статус «Распечатана» (если нажали по ошибке)."""
    async with db.transaction() as conn:
        if await works.get(conn, work_id) is None:
            return None
        await works.set_unprinted(conn, work_id)
        return await works.get(conn, work_id)


async def remember_file_id(db: Database, work_id: int, file_id: str) -> None:
    """Запоминает file_id PDF в Telegram (после отправки файла с диска)."""
    async with db.transaction() as conn:
        await works.set_telegram_file_id(conn, work_id, file_id)


async def delete_work(db: Database, work_id: int) -> Work | None:
    """Удаляет работу из БД.

    Долг пользователя НЕ меняется: если работа не была оплачена, её стоимость
    остаётся за клиентом долгом, который потом закрывается кнопкой «Оплачен долг»
    в карточке пользователя (платёж пойдёт в «Финансы» как обычная оплата).

    Возвращает удалённую работу (чтобы вызывающий мог удалить файл с диска)
    или None, если работы не существует.
    """
    async with db.transaction() as conn:
        work = await works.get(conn, work_id)
        if work is None:
            return None
        await works.delete(conn, work_id)
    return work
