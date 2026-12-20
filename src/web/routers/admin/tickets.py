# src/web/routers/admin/tickets.py

from collections.abc import Iterator
from dataclasses import dataclass
from itertools import chain
from typing import Annotated



from fastapi import APIRouter, Depends, Path, Query, status
from fastapi.responses import StreamingResponse

from fastapi import Request, Response

from src.web.idempotency import CreationOperation, IdempotencyKey, create_response
from src.application.dto.ticket_dto import (
    DEFAULT_TICKET_PAGE_SIZE,
    MAX_TICKET_PAGE_CURSOR,
    MAX_TICKET_PAGE_SIZE,
    TicketDTO,
    TicketResponseDTO,
)
from src.application.factory import ApplicationServiceFactory
from src.application.services.ticket_service import TicketApplicationService
from src.web.dependencies.auth import (
    get_current_admin,
    get_employee_id_from_request,
)
from src.web.dependencies.services import (
    get_application_service_factory,
)
from src.web.models.tickets import (
    TicketAcceptRequest,
    TicketAssignRequest,
    TicketCancelRequest,
    TicketChangeDepartmentRequest,
    TicketRequiredCommentRequest,
    TicketCompleteWorkRetroactivelyRequest,
    TicketContactUserRequest,
    TicketCreateRequest,
    TicketDeferRequest,
    TicketDescriptionRequest,
    TicketExecuteRequest,
    TicketFinishWorkRequest,
    TicketPageResponse,
    TicketPauseWorkRequest,
    TicketRejectRequest,
    TicketRemoteWorkRecommendationRequest,
    TicketResponse,
    TicketResumeWorkRequest,
    TicketScheduleRequest,
    TicketStartRemoteWorkRequest,
    TicketStartWorkRequest,
    TicketUrgencyRequest,
)


router = APIRouter(
    prefix="/admin/tickets",
    tags=["admin tickets"],
    dependencies=[
        Depends(get_current_admin),
    ],
)


# =====================================================================
# Response mapping
# =====================================================================

_TICKET_STREAM_MEDIA_TYPE = "application/x-ndjson"


def _ticket_stream(tickets: Iterator[TicketResponseDTO]) -> StreamingResponse:
    lines = (
        TicketResponse.from_dto(ticket).model_dump_json(by_alias=True) + "\n"
        for ticket in tickets
    )
    # Run authorization and the first read before sending response headers.
    first_line = next(lines, None)
    body = lines if first_line is None else chain((first_line,), lines)
    return StreamingResponse(body, media_type=_TICKET_STREAM_MEDIA_TYPE)
# =====================================================================
# Creation
# =====================================================================


@dataclass(frozen=True)
class CreateTicketOperation(CreationOperation[TicketResponse]):
    service: TicketApplicationService
    dto: TicketDTO

    def authorize_replay(self) -> None:
        self.service.require_create_access(self.dto)

    def execute(self, *, join_transaction: bool) -> TicketResponse:
        result = self.service.create_ticket(
            ticket_dto=self.dto,
            join_transaction=join_transaction,
        )
        return TicketResponse.from_dto(result)


@router.post(
    "/",
    response_model=TicketResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create internal ticket",
)
def create_ticket(
    http_request: Request,
    idempotency_key: IdempotencyKey,
    request: TicketCreateRequest,
    asf=Depends(
        get_application_service_factory
    ),
    actor_admin_id: int = Depends(
        get_employee_id_from_request
    ),
) -> TicketResponse | Response:

    dto = TicketDTO(
        actor_admin_id=actor_admin_id,
        **request.model_dump(),
    )
    service = asf.ticket_service()
    return create_response(
        request=http_request, idempotency_key=idempotency_key, uow=asf.uow,
        employee_id=actor_admin_id, command="ticket.admin.create",
        payload=request, status_code=201,
        operation=CreateTicketOperation(service=service, dto=dto),
    )


# =====================================================================
# Queries
#
# Static paths intentionally come before /{ticket_id}.
# =====================================================================


@router.get(
    "/",
    response_model=list[TicketResponse],
    status_code=status.HTTP_200_OK,
    summary="Get all tickets",
)
def get_all_tickets(
    asf=Depends(
        get_application_service_factory
    ),
    actor_admin_id: int = Depends(
        get_employee_id_from_request
    ),
)->list[TicketResponse]:
    dto = TicketDTO(
        actor_admin_id=actor_admin_id,
    )

    response_dtos = (
        asf.ticket_service()
        .get_all(
            ticket_dto=dto,
        )
    )

    return TicketResponse.from_dtos(response_dtos)


@router.get(
    "/page",
    response_model=TicketPageResponse,
    summary="Get a page of internal tickets in ascending ID order",
)
def get_ticket_page(
    limit: Annotated[int, Query(ge=1, le=MAX_TICKET_PAGE_SIZE)] = DEFAULT_TICKET_PAGE_SIZE,
    after_ticket_id: Annotated[int, Query(ge=0, le=MAX_TICKET_PAGE_CURSOR)] = 0,
    actor_admin_id: int = Depends(get_employee_id_from_request),
    asf: ApplicationServiceFactory = Depends(get_application_service_factory),
) -> TicketPageResponse:
    page = asf.ticket_service().get_page(
        ticket_dto=TicketDTO(actor_admin_id=actor_admin_id),
        after_ticket_id=after_ticket_id,
        limit=limit,
    )
    return TicketPageResponse.from_dto(page)


@router.get(
    "/stream",
    response_class=StreamingResponse,
    responses={200: {"content": {_TICKET_STREAM_MEDIA_TYPE: {"schema": {"type": "string"}}}}},
    summary="Stream all internal tickets as NDJSON",
)
def stream_all_tickets(
    batch_size: Annotated[int, Query(ge=1, le=MAX_TICKET_PAGE_SIZE)] = DEFAULT_TICKET_PAGE_SIZE,
    actor_admin_id: int = Depends(get_employee_id_from_request),
    asf: ApplicationServiceFactory = Depends(get_application_service_factory),
) -> StreamingResponse:
    tickets = asf.ticket_service().iter_get_all(
        ticket_dto=TicketDTO(actor_admin_id=actor_admin_id),
        batch_size=batch_size,
    )
    return _ticket_stream(tickets)


@router.get(
    "/open",
    response_model=list[TicketResponse],
    status_code=status.HTTP_200_OK,
    summary="Get open tickets",
)
def get_open_tickets(
    asf=Depends(
        get_application_service_factory
    ),
    actor_admin_id: int = Depends(
        get_employee_id_from_request
    ),
)->list[TicketResponse]:
    dto = TicketDTO(
        actor_admin_id=actor_admin_id,
    )

    response_dtos = (
        asf.ticket_service()
        .get_open(
            ticket_dto=dto,
        )
    )

    return TicketResponse.from_dtos(response_dtos)


@router.get(
    "/closed",
    response_model=list[TicketResponse],
    status_code=status.HTTP_200_OK,
    summary="Get closed tickets",
)
def get_closed_tickets(
    asf=Depends(
        get_application_service_factory
    ),
    actor_admin_id: int = Depends(
        get_employee_id_from_request
    ),
)->list[TicketResponse]:
    dto = TicketDTO(
        actor_admin_id=actor_admin_id,
    )

    response_dtos = (
        asf.ticket_service()
        .get_closed(
            ticket_dto=dto,
        )
    )

    return TicketResponse.from_dtos(response_dtos)


@router.get(
    "/by-client/{client_id}",
    response_model=list[TicketResponse],
    status_code=status.HTTP_200_OK,
    summary="Get tickets by client",
)
def get_tickets_by_client(
    client_id: int,
    asf=Depends(
        get_application_service_factory
    ),
    actor_admin_id: int = Depends(
        get_employee_id_from_request
    ),
)->list[TicketResponse]:
    dto = TicketDTO(
        actor_admin_id=actor_admin_id,
        client_id=client_id,
    )

    response_dtos = (
        asf.ticket_service()
        .get_by_client_id(
            ticket_dto=dto,
        )
    )

    return TicketResponse.from_dtos(response_dtos)


@router.get(
    "/by-client/{client_id}/page",
    response_model=TicketPageResponse,
    summary="Get a page of internal tickets for a client",
)
def get_client_ticket_page(
    client_id: Annotated[int, Path(gt=0, le=MAX_TICKET_PAGE_CURSOR)],
    limit: Annotated[int, Query(ge=1, le=MAX_TICKET_PAGE_SIZE)] = DEFAULT_TICKET_PAGE_SIZE,
    after_ticket_id: Annotated[int, Query(ge=0, le=MAX_TICKET_PAGE_CURSOR)] = 0,
    actor_admin_id: int = Depends(get_employee_id_from_request),
    asf: ApplicationServiceFactory = Depends(get_application_service_factory),
) -> TicketPageResponse:
    page = asf.ticket_service().get_page(
        ticket_dto=TicketDTO(actor_admin_id=actor_admin_id),
        after_ticket_id=after_ticket_id,
        limit=limit,
        client_id=client_id,
    )
    return TicketPageResponse.from_dto(page)


@router.get(
    "/by-client/{client_id}/stream",
    response_class=StreamingResponse,
    responses={200: {"content": {_TICKET_STREAM_MEDIA_TYPE: {"schema": {"type": "string"}}}}},
    summary="Stream internal tickets for a client as NDJSON",
)
def stream_client_tickets(
    client_id: Annotated[int, Path(gt=0, le=MAX_TICKET_PAGE_CURSOR)],
    batch_size: Annotated[int, Query(ge=1, le=MAX_TICKET_PAGE_SIZE)] = DEFAULT_TICKET_PAGE_SIZE,
    actor_admin_id: int = Depends(get_employee_id_from_request),
    asf: ApplicationServiceFactory = Depends(get_application_service_factory),
) -> StreamingResponse:
    tickets = asf.ticket_service().iter_by_client_id(
        ticket_dto=TicketDTO(actor_admin_id=actor_admin_id, client_id=client_id),
        batch_size=batch_size,
    )
    return _ticket_stream(tickets)


@router.get(
    "/by-user/{user_id}",
    response_model=list[TicketResponse],
    status_code=status.HTTP_200_OK,
    summary="Get tickets by user",
)
def get_tickets_by_user(
    user_id: int,
    asf=Depends(
        get_application_service_factory
    ),
    actor_admin_id: int = Depends(
        get_employee_id_from_request
    ),
)->list[TicketResponse]:
    dto = TicketDTO(
        actor_admin_id=actor_admin_id,
        user_id=user_id,
    )

    response_dtos = (
        asf.ticket_service()
        .get_by_user_id(
            ticket_dto=dto,
        )
    )

    return TicketResponse.from_dtos(response_dtos)


@router.get(
    "/by-contact-user/{contact_user_id}",
    response_model=list[TicketResponse],
    status_code=status.HTTP_200_OK,
    summary="Get tickets by contact user",
)
def get_tickets_by_contact_user(
    contact_user_id: int,
    asf=Depends(
        get_application_service_factory
    ),
    actor_admin_id: int = Depends(
        get_employee_id_from_request
    ),
)->list[TicketResponse]:
    dto = TicketDTO(
        actor_admin_id=actor_admin_id,
        contact_user_id=contact_user_id,
    )

    response_dtos = (
        asf.ticket_service()
        .get_by_contact_user_id(
            ticket_dto=dto,
        )
    )

    return TicketResponse.from_dtos(response_dtos)


@router.get(
    "/by-department/{department_id}",
    response_model=list[TicketResponse],
    status_code=status.HTTP_200_OK,
    summary="Get tickets by department",
)
def get_tickets_by_department(
    department_id: int,
    asf=Depends(
        get_application_service_factory
    ),
    actor_admin_id: int = Depends(
        get_employee_id_from_request
    ),
)->list[TicketResponse]:
    dto = TicketDTO(
        actor_admin_id=actor_admin_id,
        department_id=department_id,
    )

    response_dtos = (
        asf.ticket_service()
        .get_by_department_id(
            ticket_dto=dto,
        )
    )

    return TicketResponse.from_dtos(response_dtos)


@router.get(
    "/by-executor/{executor_id}",
    response_model=list[TicketResponse],
    status_code=status.HTTP_200_OK,
    summary="Get tickets by current executor",
)
def get_tickets_by_current_executor(
    executor_id: int,
    asf=Depends(
        get_application_service_factory
    ),
    actor_admin_id: int = Depends(
        get_employee_id_from_request
    ),
)->list[TicketResponse]:
    dto = TicketDTO(
        actor_admin_id=actor_admin_id,
        executor_id=executor_id,
    )

    response_dtos = (
        asf.ticket_service()
        .get_by_current_executor(
            ticket_dto=dto,
        )
    )

    return TicketResponse.from_dtos(response_dtos)

@router.get(
    "/{ticket_id}",
    response_model=TicketResponse,
    status_code=status.HTTP_200_OK,
    summary="Get ticket by id",
)
def get_ticket(
    ticket_id: int,
    asf=Depends(
        get_application_service_factory
    ),
    actor_admin_id: int = Depends(
        get_employee_id_from_request
    ),
)->TicketResponse:
    dto = TicketDTO(
        actor_admin_id=actor_admin_id,
        ticket_id=ticket_id,
    )

    response_dto = (
        asf.ticket_service()
        .get_by_id(
            ticket_dto=dto,
        )
    )

    return TicketResponse.from_dto(response_dto)


# =====================================================================
# Ticket data
# =====================================================================


@dataclass(frozen=True)
class AddTicketCommentOperation(CreationOperation[TicketResponse]):
    service: TicketApplicationService
    dto: TicketDTO

    def authorize_replay(self) -> None:
        self.service.require_comment_access(self.dto)

    def execute(self, *, join_transaction: bool) -> TicketResponse:
        result = self.service.add_comment(
            ticket_dto=self.dto,
            join_transaction=join_transaction,
        )
        return TicketResponse.from_dto(result)


@router.post(
    "/{ticket_id}/comments",
    response_model=TicketResponse,
    status_code=status.HTTP_200_OK,
    summary="Add ticket comment",
)
def add_comment(
    http_request: Request,
    idempotency_key: IdempotencyKey,
    ticket_id: int,
    request: TicketRequiredCommentRequest,
    asf=Depends(
        get_application_service_factory
    ),
    actor_admin_id: int = Depends(
        get_employee_id_from_request
    ),
) -> TicketResponse | Response:

    dto = TicketDTO(
        actor_admin_id=actor_admin_id,
        ticket_id=ticket_id,
        **request.model_dump(),
    )
    service = asf.ticket_service()
    return create_response(
        request=http_request, idempotency_key=idempotency_key, uow=asf.uow,
        employee_id=actor_admin_id, command="ticket.admin.comment",
        payload=request, status_code=200,
        target_id=ticket_id,
        operation=AddTicketCommentOperation(service=service, dto=dto),
    )



@router.patch(
    "/{ticket_id}/description",
    response_model=TicketResponse,
    status_code=status.HTTP_200_OK,
    summary="Update ticket description",
)
def update_description(
    ticket_id: int,
    request: TicketDescriptionRequest,
    asf=Depends(
        get_application_service_factory
    ),
    actor_admin_id: int = Depends(
        get_employee_id_from_request
    ),
)->TicketResponse:


    dto = TicketDTO(
        actor_admin_id=actor_admin_id,
        ticket_id=ticket_id,
        **request.model_dump()
    )

    response_dto = (
        asf.ticket_service()
        .update_description(
            ticket_dto=dto,
        )
    )

    return TicketResponse.from_dto(response_dto)


@router.patch(
    "/{ticket_id}/contact-user",
    response_model=TicketResponse,
    status_code=status.HTTP_200_OK,
    summary="Change ticket contact user",
)
def change_contact_user(
    ticket_id: int,
    request: TicketContactUserRequest,
    asf=Depends(
        get_application_service_factory
    ),
    actor_admin_id: int = Depends(
        get_employee_id_from_request
    ),
)->TicketResponse:


    dto = TicketDTO(
        actor_admin_id=actor_admin_id,
        ticket_id=ticket_id,
        **request.model_dump()
    )


    response_dto = (
        asf.ticket_service()
        .change_contact_user(
            ticket_dto=dto,
        )
    )

    return TicketResponse.from_dto(response_dto)


@router.patch(
    "/{ticket_id}/department",
    response_model=TicketResponse,
    status_code=status.HTTP_200_OK,
    summary="Change ticket department",
)
def change_department(
    ticket_id: int,
    request: TicketChangeDepartmentRequest,
    asf=Depends(
        get_application_service_factory
    ),
    actor_admin_id: int = Depends(
        get_employee_id_from_request
    ),
)->TicketResponse:
    dto = TicketDTO(
        actor_admin_id=actor_admin_id,
        ticket_id=ticket_id,
        **request.model_dump()
    )


    response_dto = (
        asf.ticket_service()
        .change_department(
            ticket_dto=dto,
        )
    )

    return TicketResponse.from_dto(response_dto)


@router.patch(
    "/{ticket_id}/remote-work-recommended",
    response_model=TicketResponse,
    status_code=status.HTTP_200_OK,
    summary="Change remote work recommendation",
)
def set_remote_work_recommended(
    ticket_id: int,
    request: TicketRemoteWorkRecommendationRequest,
    asf=Depends(
        get_application_service_factory
    ),
    actor_admin_id: int = Depends(
        get_employee_id_from_request
    ),
)->TicketResponse:


    dto = TicketDTO(
        actor_admin_id=actor_admin_id,
        ticket_id=ticket_id,
        **request.model_dump()
    )

    response_dto = (
        asf.ticket_service()
        .set_remote_work_recommended(
            ticket_dto=dto,
        )
    )

    return TicketResponse.from_dto(response_dto)


@router.patch(
    "/{ticket_id}/urgency",
    response_model=TicketResponse,
    status_code=status.HTTP_200_OK,
    summary="Change ticket urgency",
)
def change_urgency(
    ticket_id: int,
    request: TicketUrgencyRequest,
    asf=Depends(
        get_application_service_factory
    ),
    actor_admin_id: int = Depends(
        get_employee_id_from_request
    ),
)->TicketResponse:


    dto = TicketDTO(
        actor_admin_id=actor_admin_id,
        ticket_id=ticket_id,
        **request.model_dump()
    )

    response_dto = (
        asf.ticket_service()
        .change_urgency(
            ticket_dto=dto,
        )
    )

    return TicketResponse.from_dto(response_dto)


# =====================================================================
# Planning
# =====================================================================


@router.patch(
    "/{ticket_id}/schedule",
    response_model=TicketResponse,
    status_code=status.HTTP_200_OK,
    summary="Set ticket schedule",
)
def schedule_ticket(
    ticket_id: int,
    request: TicketScheduleRequest,
    asf=Depends(
        get_application_service_factory
    ),
    actor_admin_id: int = Depends(
        get_employee_id_from_request
    ),
)->TicketResponse:
    dto = TicketDTO(
        actor_admin_id=actor_admin_id,
        ticket_id=ticket_id,
        **request.model_dump()
    )

    response_dto = (
        asf.ticket_service()
        .schedule(
            ticket_dto=dto,
        )
    )

    return TicketResponse.from_dto(response_dto)


@router.delete(
    "/{ticket_id}/schedule",
    response_model=TicketResponse,
    status_code=status.HTTP_200_OK,
    summary="Clear ticket schedule",
)
def clear_ticket_schedule(
    ticket_id: int,
    asf=Depends(
        get_application_service_factory
    ),
    actor_admin_id: int = Depends(
        get_employee_id_from_request
    ),
)->TicketResponse:
    dto = TicketDTO(
        actor_admin_id=actor_admin_id,
        ticket_id=ticket_id,

    )


    response_dto = (
        asf.ticket_service()
        .clear_schedule(
            ticket_dto=dto,
        )
    )

    return TicketResponse.from_dto(response_dto)


# =====================================================================
# Management workflow
# =====================================================================


@router.patch(
    "/{ticket_id}/accept",
    response_model=TicketResponse,
    status_code=status.HTTP_200_OK,
    summary="Accept ticket",
)
def accept_ticket(
    ticket_id: int,
    request: TicketAcceptRequest,
    asf=Depends(
        get_application_service_factory
    ),
    actor_admin_id: int = Depends(
        get_employee_id_from_request
    ),
)->TicketResponse:

    dto = TicketDTO(
        actor_admin_id=actor_admin_id,
        ticket_id=ticket_id,
        **request.model_dump()
    )

    response_dto = (
        asf.ticket_service()
        .accept(
            ticket_dto=dto,
        )
    )

    return TicketResponse.from_dto(response_dto)


@router.patch(
    "/{ticket_id}/reject",
    response_model=TicketResponse,
    status_code=status.HTTP_200_OK,
    summary="Reject ticket",
)
def reject_ticket(
    ticket_id: int,
    request: TicketRejectRequest,
    asf=Depends(
        get_application_service_factory
    ),
    actor_admin_id: int = Depends(
        get_employee_id_from_request
    ),
)->TicketResponse:

    dto = TicketDTO(
        actor_admin_id=actor_admin_id,
        ticket_id=ticket_id,
        **request.model_dump()
    )

    response_dto = (
        asf.ticket_service()
        .reject(
            ticket_dto=dto,
        )
    )

    return TicketResponse.from_dto(response_dto)


@router.patch(
    "/{ticket_id}/defer",
    response_model=TicketResponse,
    status_code=status.HTTP_200_OK,
    summary="Defer ticket",
)
def defer_ticket(
    ticket_id: int,
    request: TicketDeferRequest,
    asf=Depends(
        get_application_service_factory
    ),
    actor_admin_id: int = Depends(
        get_employee_id_from_request
    ),
)->TicketResponse:
    dto = TicketDTO(
        actor_admin_id=actor_admin_id,
        ticket_id=ticket_id,
        **request.model_dump()
    )

    response_dto = (
        asf.ticket_service()
        .defer(
            ticket_dto=dto,
        )
    )

    return TicketResponse.from_dto(response_dto)

@router.patch(
    "/{ticket_id}/executor",
    response_model=TicketResponse,
    status_code=status.HTTP_200_OK,
    summary="Assign ticket executor",
)
def assign_ticket(
    ticket_id: int,
    request: TicketAssignRequest,
    asf=Depends(
        get_application_service_factory
    ),
    actor_admin_id: int = Depends(
        get_employee_id_from_request
    ),
)->TicketResponse:
    dto = TicketDTO(
        actor_admin_id=actor_admin_id,
        ticket_id=ticket_id,
        **request.model_dump()
    )


    response_dto = (
        asf.ticket_service()
        .assign(
            ticket_dto=dto,
        )
    )

    return TicketResponse.from_dto(response_dto)

# =====================================================================
# Work
# =====================================================================


@router.patch(
    "/{ticket_id}/start-work",
    response_model=TicketResponse,
    status_code=status.HTTP_200_OK,
    summary="Start ticket work",
)
def start_work(
    ticket_id: int,
    request: TicketStartWorkRequest,
    asf=Depends(
        get_application_service_factory
    ),
    actor_admin_id: int = Depends(
        get_employee_id_from_request
    ),
)->TicketResponse:
    dto = TicketDTO(
        actor_admin_id=actor_admin_id,
        ticket_id=ticket_id,
        **request.model_dump()
    )

    response_dto = (
        asf.ticket_service()
        .start_work(
            ticket_dto=dto,
        )
    )

    return TicketResponse.from_dto(response_dto)


@router.patch(
    "/{ticket_id}/start-remote-work",
    response_model=TicketResponse,
    status_code=status.HTTP_200_OK,
    summary="Start recommended remote work",
)
def start_remote_work(
    ticket_id: int,
    request: TicketStartRemoteWorkRequest,
    asf=Depends(
        get_application_service_factory
    ),
    actor_admin_id: int = Depends(
        get_employee_id_from_request
    ),
)->TicketResponse:
    dto = TicketDTO(
        actor_admin_id=actor_admin_id,
        ticket_id=ticket_id,
        **request.model_dump()
    )

    response_dto = (
        asf.ticket_service()
        .start_remote_work(
            ticket_dto=dto,
        )
    )

    return TicketResponse.from_dto(response_dto)


@router.patch(
    "/{ticket_id}/pause-work",
    response_model=TicketResponse,
    status_code=status.HTTP_200_OK,
    summary="Pause ticket work",
)
def pause_work(
    ticket_id: int,
    request: TicketPauseWorkRequest,
    asf=Depends(
        get_application_service_factory
    ),
    actor_admin_id: int = Depends(
        get_employee_id_from_request
    ),
)->TicketResponse:
    dto = TicketDTO(
        actor_admin_id=actor_admin_id,
        ticket_id=ticket_id,
        **request.model_dump()
    )


    response_dto = (
        asf.ticket_service()
        .pause_work(
            ticket_dto=dto,
        )
    )

    return TicketResponse.from_dto(response_dto)


@router.patch(
    "/{ticket_id}/resume-work",
    response_model=TicketResponse,
    status_code=status.HTTP_200_OK,
    summary="Resume ticket work",
)
def resume_work(
    ticket_id: int,
    request: TicketResumeWorkRequest,
    asf=Depends(
        get_application_service_factory
    ),
    actor_admin_id: int = Depends(
        get_employee_id_from_request
    ),
)->TicketResponse:
    dto = TicketDTO(
        actor_admin_id=actor_admin_id,
        ticket_id=ticket_id,
        **request.model_dump()
    )


    response_dto = (
        asf.ticket_service()
        .resume_work(
            ticket_dto=dto,
        )
    )

    return TicketResponse.from_dto(response_dto)


@router.patch(
    "/{ticket_id}/finish-work",
    response_model=TicketResponse,
    status_code=status.HTTP_200_OK,
    summary="Finish ticket work",
)
def finish_work(
    ticket_id: int,
    request: TicketFinishWorkRequest,
    asf=Depends(
        get_application_service_factory
    ),
    actor_admin_id: int = Depends(
        get_employee_id_from_request
    ),
)->TicketResponse:
    dto = TicketDTO(
        actor_admin_id=actor_admin_id,
        ticket_id=ticket_id,
        **request.model_dump()
    )


    response_dto = (
        asf.ticket_service()
        .finish_work(
            ticket_dto=dto,
        )
    )

    return TicketResponse.from_dto(response_dto)

@router.patch(
    "/{ticket_id}/complete-work-retroactively",
    response_model=TicketResponse,
    status_code=status.HTTP_200_OK,
    summary="Register completed work retrospectively",
)
def complete_work_retroactively(
    ticket_id: int,
    request: TicketCompleteWorkRetroactivelyRequest,
    asf=Depends(
        get_application_service_factory
    ),
    actor_admin_id: int = Depends(
        get_employee_id_from_request
    ),
)->TicketResponse:
    dto = TicketDTO(
        actor_admin_id=actor_admin_id,
        ticket_id=ticket_id,
        **request.model_dump()
    )


    response_dto = (
        asf.ticket_service()
        .register_work(
            ticket_dto=dto,
        )
    )

    return TicketResponse.from_dto(response_dto)


# =====================================================================
# Finalization
# =====================================================================


@router.patch(
    "/{ticket_id}/execute",
    response_model=TicketResponse,
    status_code=status.HTTP_200_OK,
    summary="Execute ticket",
)
def execute_ticket(
    ticket_id: int,
    request: TicketExecuteRequest,
    asf=Depends(
        get_application_service_factory
    ),
    actor_admin_id: int = Depends(
        get_employee_id_from_request
    ),
)->TicketResponse:
    dto = TicketDTO(
        actor_admin_id=actor_admin_id,
        ticket_id=ticket_id,
        **request.model_dump()
    )

    response_dto = (
        asf.ticket_service()
        .execute(
            ticket_dto=dto,
        )
    )

    return TicketResponse.from_dto(response_dto)


@router.patch(
    "/{ticket_id}/cancel",
    response_model=TicketResponse,
    status_code=status.HTTP_200_OK,
    summary="Cancel ticket",
)
def cancel_ticket(
    ticket_id: int,
    request: TicketCancelRequest,
    asf=Depends(
        get_application_service_factory
    ),
    actor_admin_id: int = Depends(
        get_employee_id_from_request
    ),
)->TicketResponse:
    dto = TicketDTO(
        actor_admin_id=actor_admin_id,
        ticket_id=ticket_id,
        **request.model_dump()
    )

    response_dto = (
        asf.ticket_service()
        .cancel(
            ticket_dto=dto,
        )
    )

    return TicketResponse.from_dto(response_dto)


@router.delete(
    "/{ticket_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete ticket",
)
def delete_ticket(
    ticket_id: int,
    asf=Depends(
        get_application_service_factory
    ),
    actor_admin_id: int = Depends(
        get_employee_id_from_request
    ),
)->None:
    dto = TicketDTO(
        actor_admin_id=actor_admin_id,
        ticket_id=ticket_id,

    )



    asf.ticket_service().delete(ticket_dto=dto)



