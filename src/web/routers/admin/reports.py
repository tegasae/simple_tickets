from typing import Annotated

from fastapi import APIRouter, Depends, Query

from src.application.dto.ticket_dto import TicketDTO
from src.application.factory import ApplicationServiceFactory
from src.domain.repositories.ticket_report import TicketReportFilters
from src.web.dependencies.auth import get_current_admin, get_employee_id_from_request
from src.web.dependencies.services import get_application_service_factory
from src.web.models.reports import (
    ClientTicketSummaryQuery,
    ClientTicketSummaryResponse,
    ExecutorWorkDurationResponse,
    TicketReportByDepartmentResponse,
    TicketReportQuery,
    TicketReportResponse,
)


router = APIRouter(
    prefix="/reports",
    tags=["reports"],
    dependencies=[Depends(get_current_admin)],
)


@router.get(
    "/ticket_executor_work_report",
    response_model=list[ExecutorWorkDurationResponse],
    summary="Get ticket working time by executor",
)
def get_ticket_executor_work_report(
    ticket_id: Annotated[int, Query(gt=0, description="Internal ticket ID")],
    actor_admin_id: int = Depends(get_employee_id_from_request),
    asf: ApplicationServiceFactory = Depends(get_application_service_factory),
) -> list[ExecutorWorkDurationResponse]:
    report = asf.ticket_report_service().get_work_by_executor(
        ticket_dto=TicketDTO(actor_admin_id=actor_admin_id, ticket_id=ticket_id),
    )
    return ExecutorWorkDurationResponse.from_dtos(report)


@router.get(
    "/tickets",
    response_model=list[TicketReportResponse],
    summary="Get a report of matching internal tickets",
)
def get_tickets_report(
    query: Annotated[TicketReportQuery, Query()],
    actor_admin_id: int = Depends(get_employee_id_from_request),
    asf: ApplicationServiceFactory = Depends(get_application_service_factory),
) -> list[TicketReportResponse]:
    reports = asf.ticket_report_service().get_tickets_report(
        actor_admin_id=actor_admin_id,
        filters=TicketReportFilters(**query.model_dump()),
    )
    return TicketReportResponse.from_dtos(reports)


@router.get(
    "/tickets/by-department",
    response_model=list[TicketReportByDepartmentResponse],
    summary="Get matching tickets with working time grouped by department",
)
def get_tickets_report_by_department(
    query: Annotated[TicketReportQuery, Query()],
    actor_admin_id: int = Depends(get_employee_id_from_request),
    asf: ApplicationServiceFactory = Depends(get_application_service_factory),
) -> list[TicketReportByDepartmentResponse]:
    reports = asf.ticket_report_service().get_tickets_report_by_department(
        actor_admin_id=actor_admin_id,
        filters=TicketReportFilters(**query.model_dump()),
    )
    return TicketReportByDepartmentResponse.from_dtos(reports)


@router.get(
    "/clients/summary",
    response_model=list[ClientTicketSummaryResponse],
    summary="Summarize matching tickets by client and ticket department",
    description="Select tickets by their creation dates and sum all work on those tickets.",
)
def get_client_ticket_summary(
    query: Annotated[ClientTicketSummaryQuery, Query()],
    actor_admin_id: int = Depends(get_employee_id_from_request),
    asf: ApplicationServiceFactory = Depends(get_application_service_factory),
) -> list[ClientTicketSummaryResponse]:
    report = asf.ticket_report_service().get_client_summary(
        actor_admin_id=actor_admin_id,
        created_from=query.created_from,
        created_to=query.created_to,
        client_id=query.client_id,
    )
    return ClientTicketSummaryResponse.from_dtos(report)
