from src.web.models.ticket_input import TicketDescriptionText
# src/web/models/tickets.py

from datetime import datetime, UTC, timedelta
from typing import Annotated, Any

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field

from src.domain.ticket_components import TicketUrgency
from src.web.models.base_response import BaseResponse
from src.web.models.ticket_input import (
    RequiredTicketCommentText, TicketCommentText, TicketText,
)


def _to_utc(value: datetime) -> datetime:
    return value.astimezone(UTC)


UtcDatetime = Annotated[AwareDatetime, AfterValidator(_to_utc)]


# =====================================================================
# Creation
# =====================================================================


class TicketCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_id: int
    text_of_ticket: TicketText
    description: TicketDescriptionText = ""

    user_id: int = 0
    contact_user_id: int = 0
    department_id: int = 0

    remote_work_recommended: bool = False
    urgency: TicketUrgency = TicketUrgency.NORMAL

    planned_at: UtcDatetime | None = None

    comment: TicketCommentText = ""

class TicketCreateForUserRequest(TicketCreateRequest):
    """
    Admin creates TicketUser and corresponding internal Ticket.
    """

    user_id: int = Field(gt=0)


# =====================================================================
# Ticket data
# =====================================================================






class TicketCommentBaseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    comment: TicketCommentText = ""


class TicketCommentRequest(TicketCommentBaseRequest):
    pass


class TicketRequiredCommentRequest(TicketCommentBaseRequest):
    comment: RequiredTicketCommentText


class TicketAcceptRequest(TicketCommentRequest):
    pass


class TicketRejectRequest(TicketRequiredCommentRequest):
    pass


class TicketDeferRequest(TicketRequiredCommentRequest):
    pass


class TicketDescriptionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    description: TicketDescriptionText = ""


class TicketContactUserRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    contact_user_id: int = Field(ge=0)


class TicketChangeDepartmentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    department_id: int = Field(ge=0)


class TicketRemoteWorkRecommendationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    remote_work_recommended: bool


class TicketUrgencyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    urgency: TicketUrgency


# =====================================================================
# Planning
# =====================================================================


class TicketScheduleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    planned_at: UtcDatetime


# =====================================================================
# Workflow
# =====================================================================




class TicketAssignRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    executor_id: int = Field(gt=0)
    comment: TicketCommentText = ""


# =====================================================================
# Work
# =====================================================================


class TicketStartWorkRequest(BaseModel):
    """
    Normal ASSIGNED -> AT_WORK.

    work_is_remote describes this concrete work episode.
    """

    model_config = ConfigDict(extra="forbid")

    work_is_remote: bool = False
    comment: TicketCommentText = ""


class TicketStartRemoteWorkRequest(BaseModel):
    """
    Special operation for Ticket where remote work is recommended.

    Work mode is always remote, therefore work_is_remote is not supplied.
    """

    model_config = ConfigDict(extra="forbid")

    comment: TicketCommentText = ""


class TicketPauseWorkRequest(TicketCommentRequest):
    pass


class TicketResumeWorkRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    work_is_remote: bool = False
    comment: TicketCommentText = ""


class TicketFinishWorkRequest(TicketCommentRequest):
    """
    Finish current work.

    Work moves to READY_FOR_REVIEW. A separate execute request
    performs administrative finalization.
    """

    pass


class TicketCompleteWorkRetroactivelyRequest(BaseModel):
    """
    Register already completed work.

    Domain validates that either:

        actual_started_at + actual_finished_at

    or:

        positive duration

    is supplied.
    """


    model_config = ConfigDict(extra="forbid")

    work_is_remote: bool = False

    actual_started_at: UtcDatetime | None = None
    actual_finished_at: UtcDatetime | None = None

    duration: timedelta = Field(
            default_factory=timedelta
        )

    comment: TicketCommentText = ""

# =====================================================================
# Finalization
# =====================================================================


class TicketExecuteRequest(TicketCommentRequest):
    pass


class TicketCancelRequest(TicketRequiredCommentRequest):
    pass


# =====================================================================
# Response
# =====================================================================


class TicketResponse(BaseResponse):
    """
    Web representation of internal Ticket.

    Field names must correspond to TicketResponseDTO.
    """

    model_config = ConfigDict(
        from_attributes=True,
    )

    ticket_id: int

    client_id: int

    user_id: int
    contact_user_id: int
    user_ticket_id: int

    department_id: int

    text_of_ticket: str
    description: str

    date_created: datetime
    date_finished: datetime | None

    planned_at: datetime | None = None

    remote_work_recommended: bool

    urgency: TicketUrgency
    current_executor_id:int=0
    last_executor_id:int=0

    is_closed: bool

    time_spent: int = 0

    statuses: list[dict[str, Any]] = Field(
        default_factory=list,
    )

    comments: list[dict[str, Any]] = Field(
        default_factory=list,
    )


class TicketPageResponse(BaseResponse):
    model_config = ConfigDict(from_attributes=True)

    items: list[TicketResponse]
    next_after_ticket_id: int | None