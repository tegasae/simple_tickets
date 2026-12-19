from typing import Annotated

from fastapi import APIRouter, Depends, Query

from src.application.dto.ticket_dto import TicketDTO
from src.application.factory import ApplicationServiceFactory
from src.web.dependencies.auth import get_current_admin, get_employee_id_from_request
from src.web.dependencies.services import get_application_service_factory
from src.web.models.reports import ExecutorWorkDurationResponse


router = APIRouter(
    prefix="/reports",
    tags=["reports"],
    dependencies=[Depends(get_current_admin)],
)


@router.get(
    "",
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
