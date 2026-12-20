from datetime import date, datetime
from typing import Annotated

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from src.domain.repositories.ticket_report import MAX_TICKET_REPORT_ID

from src.web.models.base_response import BaseResponse


_ReportId = Annotated[int, Field(ge=1, le=MAX_TICKET_REPORT_ID)]


class TicketReportQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ticket_id: _ReportId | None = None
    client_id: _ReportId | None = None
    department_id: _ReportId | None = None
    created_from: AwareDatetime | None = Field(default=None, description="Inclusive creation bound")
    created_before: AwareDatetime | None = Field(default=None, description="Exclusive creation bound")
    finished_from: AwareDatetime | None = Field(default=None, description="Inclusive closure bound")
    finished_before: AwareDatetime | None = Field(default=None, description="Exclusive closure bound")
    is_closed: bool | None = None


class ClientTicketSummaryQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    created_from: date | None = Field(default=None, description="First UTC date, inclusive. Defaults to today.")
    created_to: date | None = Field(default=None, description="Last UTC date, inclusive. Defaults to today.")
    client_id: _ReportId | None = None


class ExecutorWorkDurationResponse(BaseResponse):
    executor_id: int
    duration: int = Field(description="Total working time in seconds")


class TicketReportExecutorResponse(ExecutorWorkDurationResponse):
    executor: str | None
    department_id: int
    department: str | None


class TicketReportDepartmentResponse(BaseResponse):
    department_id: int
    department: str | None
    duration: int = Field(description="Working seconds attributed to this department")


class TicketReportSummaryResponse(BaseResponse):
    model_config = ConfigDict(from_attributes=True)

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
    time_spent: int = Field(description="Total working time in seconds")


class TicketReportResponse(TicketReportSummaryResponse):
    executors: list[TicketReportExecutorResponse]


class TicketReportByDepartmentResponse(TicketReportSummaryResponse):
    departments: list[TicketReportDepartmentResponse]


class TicketTotalsResponse(BaseResponse):
    model_config = ConfigDict(from_attributes=True)

    duration: int = Field(description="Working time on matching tickets in seconds")
    tickets: int = Field(description="Number of matching tickets")
    closed_tickets: int = Field(description="Number of matching tickets that are currently closed")


class DepartmentTicketSummaryResponse(TicketTotalsResponse):
    department_id: int
    department: str | None


class ClientTicketSummaryResponse(TicketTotalsResponse):
    client_id: int
    client: str | None
    departments: list[DepartmentTicketSummaryResponse]
