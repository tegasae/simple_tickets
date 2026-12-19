from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from src.domain.statuses.ticket_status import TicketStatus
from src.domain.statuses.work_time import working_time_by_executor


@dataclass(frozen=True)
class HistoryRow:
    status: TicketStatus
    date_created: datetime
    executor_id: int = 0
    duration: timedelta = timedelta()
    actual_started_at: datetime | None = None
    actual_finished_at: datetime | None = None


def test_working_time_by_executor_counts_live_intervals_and_excludes_pauses():
    started_at = datetime(2026, 1, 1, tzinfo=UTC)
    history = [
        HistoryRow(TicketStatus.ASSIGNED, started_at, executor_id=1),
        HistoryRow(TicketStatus.AT_WORK, started_at + timedelta(seconds=30)),
        HistoryRow(TicketStatus.PAUSED, started_at + timedelta(seconds=90)),
        HistoryRow(TicketStatus.AT_WORK, started_at + timedelta(seconds=210)),
        HistoryRow(TicketStatus.ASSIGNED, started_at + timedelta(seconds=240), executor_id=2),
        HistoryRow(TicketStatus.AT_WORK, started_at + timedelta(seconds=270)),
    ]

    durations = working_time_by_executor(history, now=started_at + timedelta(seconds=350))

    assert durations == {1: 90, 2: 80}


def test_working_time_by_executor_sums_retrospective_entries_in_history_order():
    registered_at = datetime(2026, 1, 2, tzinfo=UTC)
    history = [
        HistoryRow(TicketStatus.ASSIGNED, registered_at, executor_id=1),
        HistoryRow(TicketStatus.AT_WORK, registered_at, duration=timedelta(minutes=30)),
        HistoryRow(TicketStatus.READY_FOR_REVIEW, registered_at),
        HistoryRow(TicketStatus.ASSIGNED, registered_at, executor_id=2),
        HistoryRow(
            TicketStatus.AT_WORK,
            registered_at,
            actual_started_at=registered_at - timedelta(days=1, minutes=45),
            actual_finished_at=registered_at - timedelta(days=1),
        ),
        HistoryRow(TicketStatus.READY_FOR_REVIEW, registered_at),
        HistoryRow(TicketStatus.ASSIGNED, registered_at, executor_id=1),
        HistoryRow(TicketStatus.AT_WORK, registered_at, duration=timedelta(minutes=10)),
        HistoryRow(TicketStatus.READY_FOR_REVIEW, registered_at),
    ]

    assert working_time_by_executor(history, now=registered_at) == {1: 2400, 2: 2700}
