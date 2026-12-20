from dataclasses import dataclass
from datetime import datetime

from src.domain.exceptions import DomainOperationError
from src.domain.statuses.work_time import WorkStatus


MAX_TICKET_REPORT_ID = 2**63 - 1


@dataclass(frozen=True, slots=True, kw_only=True)
class TicketReportTicket:
    ticket_id: int
    client_id: int
    client: str | None
    department_id: int
    department: str | None
    date_created: datetime
    date_finished: datetime | None
    text_of_ticket: str

    @property
    def is_closed(self) -> bool:
        return self.date_finished is not None


def _in_date_range(
    value: datetime | None,
    start: datetime | None,
    before: datetime | None,
) -> bool:
    if value is None:
        return start is None and before is None
    return (start is None or start <= value) and (before is None or value < before)


@dataclass(frozen=True, slots=True, kw_only=True)
class TicketReportFilters:
    ticket_id: int | None = None
    client_id: int | None = None
    department_id: int | None = None
    created_from: datetime | None = None
    created_before: datetime | None = None
    finished_from: datetime | None = None
    finished_before: datetime | None = None
    is_closed: bool | None = None

    def __post_init__(self) -> None:
        for name, value in (
            ("ticket_id", self.ticket_id),
            ("client_id", self.client_id),
            ("department_id", self.department_id),
        ):
            if value is not None and not 1 <= value <= MAX_TICKET_REPORT_ID:
                raise DomainOperationError(f"{name} must be between 1 and {MAX_TICKET_REPORT_ID}")

        for field, start, before in (
            ("created", self.created_from, self.created_before),
            ("finished", self.finished_from, self.finished_before),
        ):
            if any(bound is not None and bound.utcoffset() is None for bound in (start, before)):
                raise DomainOperationError(f"{field} bounds must have a timezone")
            if start is not None and before is not None and start >= before:
                raise DomainOperationError(f"{field}_from must be earlier than {field}_before")

    def matches_dates_and_state(self, ticket: TicketReportTicket) -> bool:
        return (
            (self.is_closed is None or self.is_closed == ticket.is_closed)
            and _in_date_range(ticket.date_created, self.created_from, self.created_before)
            and _in_date_range(ticket.date_finished, self.finished_from, self.finished_before)
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class TicketReportStatus:
    work_status: WorkStatus
    executor: str | None
    department_id: int
    department: str | None
