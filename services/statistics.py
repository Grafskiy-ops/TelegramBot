from dataclasses import dataclass

from database import Database
from database import expenses, people, works
from database.models import Person, Work


@dataclass(frozen=True, slots=True)
class Statistics:
    people: list[Person]
    unprinted_works: list[Work]
    unpaid_works: list[Work]
    total_debt: int  # сколько пользователи ещё должны
    total_received: int  # сколько пользователи уже заплатили
    total_expenses: int  # сумма всех расходов

    @property
    def net_profit(self) -> int:
        """Чистая прибыль без учёта долга: полученное минус расходы."""
        return self.total_received - self.total_expenses

    @property
    def net_profit_with_debt(self) -> int:
        """Чистая прибыль с учётом долга: если бы все долги были выплачены."""
        return self.net_profit + self.total_debt


async def collect_statistics(db: Database) -> Statistics:
    all_people = await people.get_all(db.conn)

    return Statistics(
        people=all_people,
        unprinted_works=await works.get_unprinted(db.conn),
        unpaid_works=await works.get_unpaid(db.conn),
        total_debt=sum(person.debt for person in all_people),
        total_received=sum(person.received for person in all_people),
        total_expenses=await expenses.total_amount(db.conn),
    )
