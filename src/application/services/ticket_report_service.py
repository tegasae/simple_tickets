from datetime import UTC, datetime

from src.application.dto.ticket_dto import ExecutorWorkDurationDTO, TicketDTO
from src.application.helper.actor_helper import EmployeeActorHelper
from src.domain.exceptions import DomainOperationError
from src.domain.rbac.permissions import AdminPermission
from src.domain.statuses.work_time import working_time_by_executor
from src.domain.uow.unit_of_work import UnitOfWork


class TicketReportService:
    """Read-only reports based on internal ticket histories."""

    def __init__(self, uow: UnitOfWork) -> None:
        self.uow = uow
        self.actor = EmployeeActorHelper(uow)

    def get_work_by_executor(
        self,
        *,
        ticket_dto: TicketDTO,
    ) -> list[ExecutorWorkDurationDTO]:
        """Return working seconds grouped by executor for one ticket."""
        with self.uow:
            self.actor.require_actor_admin(
                actor_admin_id=ticket_dto.actor_admin_id,
                permission=AdminPermission.TICKET_VIEW,
            )
            if ticket_dto.ticket_id <= 0:
                raise DomainOperationError("ticket_id must be positive")

            history = self.uow.tickets.get_work_history(ticket_dto.ticket_id)
            reported_at = datetime.now(UTC)

        totals = working_time_by_executor(history, now=reported_at)
        return [
            {"executor_id": executor_id, "duration": duration}
            for executor_id, duration in sorted(totals.items())
            if executor_id > 0
        ]
