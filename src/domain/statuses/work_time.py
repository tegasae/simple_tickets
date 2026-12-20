from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Protocol

from src.domain.statuses.rules.ticket_state_rule import TICKET_STATE_RULES
from src.domain.statuses.rules.ticket_status_rule import TICKET_STATUS_RULES
from src.domain.statuses.ticket_status import TicketStatus


class WorkStatus(Protocol):
    """Fields needed to calculate work time from ticket history."""

    @property
    def status(self) -> TicketStatus: ...

    @property
    def executor_id(self) -> int: ...

    @property
    def date_created(self) -> datetime: ...

    @property
    def duration(self) -> timedelta: ...

    @property
    def actual_started_at(self) -> datetime | None: ...

    @property
    def actual_finished_at(self) -> datetime | None: ...


def working_time_by_executor(
    statuses: Sequence[WorkStatus],
    *,
    now: datetime,
) -> dict[int, int]:
    """Group working seconds by executor using statuses in history order.

    Executor ID zero preserves any time in history without an assignment.
    """
    seconds_by_executor: dict[int, int] = {}
    executor_id = 0

    for index, record in enumerate(statuses):
        if record.status == TicketStatus.ASSIGNED:
            executor_id = record.executor_id
        elif not TICKET_STATE_RULES[record.status].has_executor:
            executor_id = 0

        if not TICKET_STATUS_RULES[record.status].tracks_work_time:
            continue

        if record.duration:
            duration = record.duration
        elif (
            record.actual_started_at is not None
            and record.actual_finished_at is not None
        ):
            duration = record.actual_finished_at - record.actual_started_at
        else:
            finish_at = (
                statuses[index + 1].date_created
                if index + 1 < len(statuses)
                else now
            )
            duration = finish_at - record.date_created

        seconds_by_executor[executor_id] = (
            seconds_by_executor.get(executor_id, 0) + int(duration.total_seconds())
        )

    return seconds_by_executor
