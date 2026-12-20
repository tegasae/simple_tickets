from dataclasses import dataclass, field
from datetime import datetime
from typing import TypedDict

from src.application.dto.ticket_dto import ExecutorWorkDurationDTO


class TicketReportExecutorDTO(ExecutorWorkDurationDTO):
    executor: str | None
    department_id: int
    department: str | None


class TicketReportDepartmentDTO(TypedDict):
    department_id: int
    department: str | None
    duration: int


@dataclass(frozen=True, slots=True, kw_only=True)
class TicketReportSummaryDTO:
    ticket_id: int
    client_id: int
    client: str | None
    department_id: int
    department: str | None
    is_closed: bool
    last_executor_id: int
    last_executor: str | None
    date_created: datetime
    date_finished: datetime | None
    text_of_ticket: str
    time_spent: int


@dataclass(frozen=True, slots=True, kw_only=True)
class TicketReportDTO(TicketReportSummaryDTO):
    executors: list[TicketReportExecutorDTO]


@dataclass(frozen=True, slots=True, kw_only=True)
class TicketReportByDepartmentDTO(TicketReportSummaryDTO):
    departments: list[TicketReportDepartmentDTO]


@dataclass(slots=True, kw_only=True)
class TicketTotalsDTO:
    duration: int = 0
    tickets: int = 0
    closed_tickets: int = 0


@dataclass(slots=True, kw_only=True)
class DepartmentTicketSummaryDTO(TicketTotalsDTO):
    department_id: int
    department: str | None


@dataclass(slots=True, kw_only=True)
class ClientTicketSummaryDTO(TicketTotalsDTO):
    client_id: int
    client: str | None
    departments: list[DepartmentTicketSummaryDTO] = field(default_factory=list)
