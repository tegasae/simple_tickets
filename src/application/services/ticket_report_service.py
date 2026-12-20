from datetime import UTC, date, datetime, time, timedelta

from src.application.dto.ticket_dto import ExecutorWorkDurationDTO, TicketDTO
from src.application.dto.ticket_report_dto import (
    ClientTicketSummaryDTO,
    DepartmentTicketSummaryDTO,
    TicketReportByDepartmentDTO,
    TicketReportDepartmentDTO,
    TicketReportDTO,
    TicketReportExecutorDTO,
)
from src.application.helper.actor_helper import EmployeeActorHelper
from src.domain.exceptions import DomainOperationError
from src.domain.rbac.permissions import AdminPermission
from src.domain.repositories.ticket_report import (
    TicketReportFilters,
    TicketReportStatus,
    TicketReportTicket,
)
from src.domain.statuses.ticket_status import TicketStatus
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

    def get_tickets_report(
        self,
        *,
        actor_admin_id: int,
        filters: TicketReportFilters,
    ) -> list[TicketReportDTO]:
        tickets, histories, reported_at = self._load_report_data(
            actor_admin_id=actor_admin_id, filters=filters,
        )
        return [
            self._to_report_row(ticket, histories.get(ticket.ticket_id, []), reported_at=reported_at)
            for ticket in tickets
        ]

    def get_tickets_report_by_department(
        self,
        *,
        actor_admin_id: int,
        filters: TicketReportFilters,
    ) -> list[TicketReportByDepartmentDTO]:
        reports = self.get_tickets_report(actor_admin_id=actor_admin_id, filters=filters)
        return [self._group_by_department(report) for report in reports]

    def get_client_summary(
        self,
        *,
        actor_admin_id: int,
        created_from: date | None = None,
        created_to: date | None = None,
        client_id: int | None = None,
    ) -> list[ClientTicketSummaryDTO]:
        today = datetime.now(UTC).date()
        first_day = created_from if created_from is not None else today
        last_day = created_to if created_to is not None else today
        if first_day > last_day:
            raise DomainOperationError("created_from must be on or before created_to")

        created_before = None
        if last_day < date.max:
            created_before = datetime.combine(last_day + timedelta(days=1), time.min, tzinfo=UTC)
        filters = TicketReportFilters(
            client_id=client_id,
            created_from=datetime.combine(first_day, time.min, tzinfo=UTC),
            created_before=created_before,
        )
        tickets, histories, reported_at = self._load_report_data(
            actor_admin_id=actor_admin_id, filters=filters,
        )

        clients: dict[int, ClientTicketSummaryDTO] = {}
        departments: dict[tuple[int, int], DepartmentTicketSummaryDTO] = {}
        for ticket in tickets:
            client = clients.get(ticket.client_id)
            if client is None:
                client = ClientTicketSummaryDTO(client_id=ticket.client_id, client=ticket.client)
                clients[ticket.client_id] = client

            department_key = (ticket.client_id, ticket.department_id)
            department = departments.get(department_key)
            if department is None:
                department = DepartmentTicketSummaryDTO(
                    department_id=ticket.department_id, department=ticket.department,
                )
                departments[department_key] = department
                client.departments.append(department)

            history = histories.get(ticket.ticket_id, [])
            seconds = working_time_by_executor(
                [entry.work_status for entry in history], now=reported_at,
            )
            duration = sum(seconds.values())
            for totals in (client, department):
                totals.tickets += 1
                totals.closed_tickets += int(ticket.is_closed)
                totals.duration += duration

        for client in clients.values():
            client.departments.sort(key=lambda department: department.department_id)
        return [clients[client_id] for client_id in sorted(clients)]

    def _load_report_data(
        self,
        *,
        actor_admin_id: int,
        filters: TicketReportFilters,
    ) -> tuple[list[TicketReportTicket], dict[int, list[TicketReportStatus]], datetime]:
        with self.uow:
            self.actor.require_actor_admin(
                actor_admin_id=actor_admin_id,
                permission=AdminPermission.TICKET_VIEW,
            )
            tickets = self.uow.tickets.get_report_tickets(filters)
            histories = self.uow.tickets.get_report_histories([ticket.ticket_id for ticket in tickets])
            reported_at = datetime.now(UTC)
        return tickets, histories, reported_at

    @staticmethod
    def _group_by_department(report: TicketReportDTO) -> TicketReportByDepartmentDTO:
        departments: dict[int, TicketReportDepartmentDTO] = {}
        seconds_without_executor = report.time_spent
        for executor in report.executors:
            department_id = executor["department_id"]
            department = departments.setdefault(
                department_id,
                TicketReportDepartmentDTO(
                    department_id=department_id,
                    department=executor["department"],
                    duration=0,
                ),
            )
            department["duration"] += executor["duration"]
            seconds_without_executor -= executor["duration"]

        if seconds_without_executor:
            # Preserve time recorded without an executor in the department totals.
            without_department = departments.setdefault(
                0, TicketReportDepartmentDTO(department_id=0, department=None, duration=0),
            )
            without_department["duration"] += seconds_without_executor

        return TicketReportByDepartmentDTO(
            ticket_id=report.ticket_id,
            client_id=report.client_id,
            client=report.client,
            department_id=report.department_id,
            department=report.department,
            is_closed=report.is_closed,
            last_executor_id=report.last_executor_id,
            last_executor=report.last_executor,
            date_created=report.date_created,
            date_finished=report.date_finished,
            text_of_ticket=report.text_of_ticket,
            time_spent=report.time_spent,
            departments=[departments[department_id] for department_id in sorted(departments)],
        )

    @staticmethod
    def _to_report_row(
        ticket: TicketReportTicket,
        history: list[TicketReportStatus],
        *,
        reported_at: datetime,
    ) -> TicketReportDTO:
        totals = working_time_by_executor(
            [entry.work_status for entry in history], now=reported_at,
        )
        assigned_executors: dict[int, TicketReportStatus] = {}
        last_executor_id = 0
        for entry in history:
            if entry.work_status.status == TicketStatus.ASSIGNED:
                last_executor_id = entry.work_status.executor_id
                assigned_executors[last_executor_id] = entry

        executors: list[TicketReportExecutorDTO] = []
        for executor_id, duration in sorted(totals.items()):
            if executor_id <= 0:
                continue

            assignment = assigned_executors[executor_id]
            executors.append(
                TicketReportExecutorDTO(
                    executor_id=executor_id,
                    executor=assignment.executor,
                    duration=duration,
                    department_id=assignment.department_id,
                    department=assignment.department,
                ),
            )

        last_executor = assigned_executors.get(last_executor_id)
        return TicketReportDTO(
            ticket_id=ticket.ticket_id,
            client_id=ticket.client_id,
            client=ticket.client,
            department_id=ticket.department_id,
            department=ticket.department,
            is_closed=ticket.is_closed,
            last_executor_id=last_executor_id,
            last_executor=last_executor.executor if last_executor is not None else None,
            date_created=ticket.date_created,
            date_finished=ticket.date_finished,
            text_of_ticket=ticket.text_of_ticket,
            time_spent=sum(totals.values()),
            executors=executors,
        )
