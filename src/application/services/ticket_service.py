# src/application/services/ticket_application_service.py

from collections.abc import Iterator
from itertools import islice

from src.application.assemblers.assembler import TicketAssembler
from src.application.dto.ticket_dto import (
    DEFAULT_TICKET_PAGE_SIZE,
    MAX_TICKET_PAGE_CURSOR,
    MAX_TICKET_PAGE_SIZE,
    TicketDTO,
    TicketPageDTO,
    TicketResponseDTO,
)
from src.application.exceptions import ApplicationStoreError
from src.application.helper.actor_helper import EmployeeActorHelper
from src.domain.client import Client
from src.domain.department import Department
from src.domain.employee import Admin, User

from src.domain.exceptions import DomainOperationError
from src.domain.rbac.permissions import AdminPermission
from src.domain.services.ticket_service import TicketService
from src.domain.services.ticket_sync_service import TicketSyncService
from src.domain.services.ticket_user_service import TicketUserService
from src.domain.statuses.ticket_status import TicketStatus
from src.domain.ticket import Ticket
from src.domain.ticket_components import TicketUrgency
from src.domain.ticket_user import TicketUser
from src.domain.uow.unit_of_work import UnitOfWork



class TicketApplicationService:
    """
    Application service for internal Ticket.

    Responsibilities:
    - RBAC / permissions;
    - UnitOfWork and transaction;
    - aggregate loading;
    - validation of external references;
    - optimistic concurrency guards for read-only aggregates;
    - calling TicketService;
    - persistence;
    - DTO assembly.

    Does not contain:
    - Ticket workflow rules;
    - TicketStatusRecord construction;
    - Ticket / TicketUser synchronization rules;
    - SQL;
    - repository business logic.

    TicketService coordinates Ticket and linked TicketUser.

    EmployeeActorHelper is responsible for:
    - loading actor;
    - checking actor enabled state;
    - permission checks;
    - actor caching inside its lifecycle.
    """

    def __init__(
        self,
        uow: UnitOfWork,
    ) -> None:
        self.uow = uow

        self.actor = EmployeeActorHelper(
            self.uow
        )

        self.ticket_sync_service = TicketSyncService()

        self.ticket_service = TicketService(
            ticket_sync_service=self.ticket_sync_service,
        )

    # ==================================================================
    # Creation
    # ==================================================================

    def create_ticket(
            self,
            *,
            ticket_dto: TicketDTO,
            join_transaction: bool = False,
    ) -> TicketResponseDTO:
        """
        Create internal Ticket.

        Required permission:

            TICKET_CREATED
                OR
            TICKET_OPERATION

        If user_id == 0:

            create standalone internal Ticket:

                Ticket.CREATED

        If user_id > 0:

            create TicketUser first:

                TicketUser.CREATED

            then create linked internal Ticket:

                Ticket.CREATED_FROM_USER_REQUEST

            Ticket is created by Admin, therefore its initial status
            is CREATED, not CREATED_FROM_TICKET_USER.

        If actor additionally has TICKET_ACCEPTED:

            standalone Ticket:

                CREATED -> ACCEPTED

            linked Ticket:

                Ticket.CREATED -> ACCEPTED
                TicketUser.CREATED -> IN_WORK
        """

        with self.uow.transaction(join=join_transaction):
            actor = self.require_create_access(ticket_dto)


            user=User.create_empty()
            contact_user=User.create_empty()
            client=Client.create_empty()
            department=Department.create_empty()
            ticket_user:TicketUser|None=None
            if ticket_dto.client_id:
                client=self.uow.clients.get(client_id=ticket_dto.client_id)
                self.uow.clients.touch(client)
            if ticket_dto.user_id:
                user = self.uow.users.get(user_id=ticket_dto.user_id)
                self.uow.users.touch(user)
            if ticket_dto.contact_user_id:
                contact_user=self.uow.users.get(user_id=ticket_dto.contact_user_id)
                self.uow.users.touch(contact_user)
            if ticket_dto.department_id:
                department=self.uow.departments.get(department_id=ticket_dto.department_id)
                self.uow.departments.touch(department)

            if not user.is_empty():
                ticket_user1 = TicketUserService.create(
                    text_of_ticket=ticket_dto.text_of_ticket,
                    description=ticket_dto.description,
                    comment="",
                    client=client,
                    user=user,
                    contact_user=contact_user
                )
                if ticket_dto.comment.strip():
                    TicketUserService.add_comment(
                        ticket_user=ticket_user1,
                        employee_id=actor.employee_id,
                        comment=ticket_dto.comment,
                    )

                saved_ticket_user = self.uow.user_tickets.save(
                        ticket_user1
                    )



                if ticket_user1.ticket_user_id <= 0:
                    raise ApplicationStoreError(
                        "TicketUser repository must assign "
                        "ticket_user_id before creating linked Ticket"
                    )


                ticket = self.ticket_service.create_from_user_request(
                    client=client,
                    admin=actor,
                    user=user,
                    contact_user=contact_user,
                    department=department,
                    ticket_user=saved_ticket_user,
                    text_of_ticket=ticket_dto.text_of_ticket,
                    description=ticket_dto.description,
                    remote_work_recommended=ticket_dto.remote_work_recommended,
                    urgency=TicketUrgency(ticket_dto.urgency),
                    planned_at=ticket_dto.planned_at,
                    comment=ticket_dto.comment,
                )
                ticket_user=ticket_user1
            else:
                ticket = self.ticket_service.create(
                    client=client,
                    admin=actor,
                    text_of_ticket=ticket_dto.text_of_ticket,
                    contact_user=contact_user,
                    department=department,
                    description=ticket_dto.description,
                    remote_work_recommended=(
                        ticket_dto.remote_work_recommended
                    ),
                    urgency=TicketUrgency(
                        ticket_dto.urgency
                    ),
                    planned_at=ticket_dto.planned_at,
                    comment=ticket_dto.comment,
                )



            if self.actor.has_admin_permission(
                    actor_admin_id=actor.employee_id,
                    permission=AdminPermission.TICKET_ACCEPTED,
            ):

                self.ticket_service.accept(
                    ticket=ticket,
                    ticket_user=ticket_user if ticket_user else None,
                    actor_employee_id=actor.employee_id,
                    comment=ticket_dto.comment,
                )

            return self._save_and_to_dto(
                ticket=ticket,
                ticket_user=ticket_user,
                commit=not join_transaction,
            )
    # ==================================================================
    # Ticket data
    # ==================================================================

    def require_create_access(self, ticket_dto: TicketDTO) -> Admin:
        actor = self.actor.require_actor_admin_any(
            actor_admin_id=ticket_dto.actor_admin_id,
            permissions=(
                AdminPermission.TICKET_CREATED,
                AdminPermission.TICKET_OPERATION,
            ),
        )
        if ticket_dto.remote_work_recommended:
            self.actor.require_actor_admin(
                actor_admin_id=actor.employee_id,
                permission=AdminPermission.TICKET_SET_REMOTE_RECOMMENDATION,
            )
        return actor

    def add_comment(
        self,
        *,
        ticket_dto: TicketDTO,
        join_transaction: bool = False,
    ) -> TicketResponseDTO:
        with self.uow.transaction(join=join_transaction):
            ticket, actor = self.require_comment_access(ticket_dto)

            self.ticket_service.add_comment(
                ticket=ticket,
                employee_id=actor.employee_id,
                comment=ticket_dto.comment,
            )

            return self._save_and_to_dto(
                ticket=ticket,
                commit=not join_transaction,
            )

    def require_comment_access(self, ticket_dto: TicketDTO) -> tuple[Ticket, Admin]:
        actor = self.actor.require_actor_admin(
            actor_admin_id=ticket_dto.actor_admin_id,
            permission=AdminPermission.TICKET_OPERATION,
        )

        ticket = self._get_ticket(
            ticket_dto.ticket_id,
        )
        return ticket, actor

    def update_description(
        self,
        *,
        ticket_dto: TicketDTO,
    ) -> TicketResponseDTO:
        """
        Ticket.description is independent from
        TicketUser.description.
        """

        with self.uow:
            self.actor.require_actor_admin(
                actor_admin_id=ticket_dto.actor_admin_id,
                permission=AdminPermission.TICKET_OPERATION,
            )

            ticket = self._get_ticket(
                ticket_dto.ticket_id,
            )

            self.ticket_service.update_description(
                ticket=ticket,
                description=ticket_dto.description,
            )

            return self._save_and_to_dto(
                ticket=ticket,
            )

    def change_department(
        self,
        *,
        ticket_dto: TicketDTO,
    ) -> TicketResponseDTO:
        with self.uow:
            self.actor.require_actor_admin(
                actor_admin_id=ticket_dto.actor_admin_id,
                permission=AdminPermission.TICKET_OPERATION,
            )

            ticket = self._get_ticket(
                ticket_dto.ticket_id,
            )

            if ticket_dto.department_id < 0:
                raise DomainOperationError(
                    "department_id cannot be negative"
                )
            department=Department.create_empty()
            if ticket_dto.department_id > 0:
                department = self.uow.departments.get(
                    ticket_dto.department_id,
                )

                # Department is read-only, but its enabled state
                # participates in the business decision.
                self.uow.departments.touch(
                    department
                )

            self.ticket_service.change_department(
                ticket=ticket,
                department=department
            )

            return self._save_and_to_dto(
                ticket=ticket,
            )

    def change_contact_user(
        self,
        *,
        ticket_dto: TicketDTO,
    ) -> TicketResponseDTO:
        with self.uow:
            self.actor.require_actor_admin(
                actor_admin_id=ticket_dto.actor_admin_id,
                permission=AdminPermission.TICKET_OPERATION,
            )

            if ticket_dto.contact_user_id < 0:
                raise DomainOperationError(
                    "contact_user_id cannot be negative"
                )

            ticket = self._get_ticket(
                ticket_dto.ticket_id,
            )

            ticket_user = self._load_linked_ticket_user(
                ticket=ticket,
            )


            contact_user=User.create_empty()
            if ticket_dto.contact_user_id > 0:
                contact_user = self.uow.users.get(
                    ticket_dto.contact_user_id,
                )


                self.uow.users.touch(
                    contact_user
                )

            self.ticket_service.change_contact_user(
                    user=contact_user,
                    ticket=ticket,
                    ticket_user=ticket_user
                )


            return self._save_and_to_dto(
                ticket=ticket,
                ticket_user=ticket_user,
            )

    def set_remote_work_recommended(
        self,
        *,
        ticket_dto: TicketDTO,
    ) -> TicketResponseDTO:
        with self.uow:
            self.actor.require_actor_admin(
                actor_admin_id=ticket_dto.actor_admin_id,
                permission=AdminPermission.TICKET_SET_REMOTE_RECOMMENDATION,
            )

            ticket = self._get_ticket(
                ticket_dto.ticket_id,
            )

            self.ticket_service.set_remote_work_recommended(
                ticket=ticket,
                recommend=ticket_dto.remote_work_recommended,
            )

            return self._save_and_to_dto(
                ticket=ticket,
            )

    def change_urgency(
        self,
        *,
        ticket_dto: TicketDTO,
    ) -> TicketResponseDTO:
        with self.uow:
            self.actor.require_actor_admin(
                actor_admin_id=ticket_dto.actor_admin_id,
                permission=AdminPermission.TICKET_OPERATION,
            )

            ticket = self._get_ticket(
                ticket_dto.ticket_id,
            )

            self.ticket_service.change_urgency(
                ticket=ticket,
                urgency=TicketUrgency(ticket_dto.urgency),
            )

            return self._save_and_to_dto(
                ticket=ticket,
            )

    # ==================================================================
    # Planning
    # ==================================================================

    def schedule(
        self,
        *,
        ticket_dto: TicketDTO,
    ) -> TicketResponseDTO:
        with self.uow:
            self.actor.require_actor_admin(
                actor_admin_id=ticket_dto.actor_admin_id,
                permission=AdminPermission.TICKET_OPERATION,
            )

            if ticket_dto.planned_at is None:
                raise DomainOperationError(
                    "planned_at is required"
                )

            ticket = self._get_ticket(
                ticket_dto.ticket_id,
            )

            self.ticket_service.schedule(
                ticket=ticket,
                planned_at=ticket_dto.planned_at,
            )

            return self._save_and_to_dto(
                ticket=ticket,
            )

    def clear_schedule(
        self,
        *,
        ticket_dto: TicketDTO,
    ) -> TicketResponseDTO:
        with self.uow:
            self.actor.require_actor_admin(
                actor_admin_id=ticket_dto.actor_admin_id,
                permission=AdminPermission.TICKET_OPERATION,
            )

            ticket = self._get_ticket(
                ticket_dto.ticket_id,
            )

            self.ticket_service.clear_schedule(
                ticket=ticket,
            )

            return self._save_and_to_dto(
                ticket=ticket,
            )

    # ==================================================================
    # Management workflow
    # ==================================================================

    def accept(
        self,
        *,
        ticket_dto: TicketDTO,
    ) -> TicketResponseDTO:
        """
        Requires TICKET_ACCEPTED.
        """

        with self.uow:
            actor = self.actor.require_actor_admin(
                actor_admin_id=ticket_dto.actor_admin_id,
                permission=AdminPermission.TICKET_ACCEPTED,
            )

            ticket = self._get_ticket(
                ticket_dto.ticket_id,
            )

            ticket_user = self._load_linked_ticket_user(
                ticket=ticket,
            )

            self.ticket_service.accept(
                ticket=ticket,
                ticket_user=ticket_user,
                actor_employee_id=actor.employee_id,
                comment=ticket_dto.comment,
            )

            return self._save_and_to_dto(
                ticket=ticket,
                ticket_user=ticket_user,
            )

    def reject(
        self,
        *,
        ticket_dto: TicketDTO,
    ) -> TicketResponseDTO:
        """
        Requires TICKET_CANCELLED.
        """

        with self.uow:
            actor = self.actor.require_actor_admin(
                actor_admin_id=ticket_dto.actor_admin_id,
                permission=AdminPermission.TICKET_CANCELLED,
            )

            ticket = self._get_ticket(
                ticket_dto.ticket_id,
            )

            ticket_user = self._load_linked_ticket_user(
                ticket=ticket,
            )

            self.ticket_service.reject(
                ticket=ticket,
                ticket_user=ticket_user,
                actor_employee_id=actor.employee_id,
                comment=ticket_dto.comment,
            )

            return self._save_and_to_dto(
                ticket=ticket,
                ticket_user=ticket_user,
            )

    def defer(
        self,
        *,
        ticket_dto: TicketDTO,
    ) -> TicketResponseDTO:
        with self.uow:
            actor = self.actor.require_actor_admin(
                actor_admin_id=ticket_dto.actor_admin_id,
                permission=AdminPermission.TICKET_OPERATION,
            )

            ticket = self._get_ticket(
                ticket_dto.ticket_id,
            )

            ticket_user = self._load_linked_ticket_user(
                ticket=ticket,
            )

            self.ticket_service.defer(
                ticket=ticket,
                ticket_user=ticket_user,
                actor_employee_id=actor.employee_id,
                comment=ticket_dto.comment,
            )

            return self._save_and_to_dto(
                ticket=ticket,
                ticket_user=ticket_user,
            )

    def assign(
        self,
        *,
        ticket_dto: TicketDTO,
    ) -> TicketResponseDTO:
        with self.uow:
            ticket, actor = self.require_assign_access(ticket_dto)

            # If Admin assigns Ticket to himself, we already have
            # the loaded and validated aggregate in actor cache.
            if ticket_dto.executor_id == actor.employee_id:
                executor = actor
            else:
                executor = self.uow.admins.get(
                    ticket_dto.executor_id,
                )

            ticket_user = self._load_linked_ticket_user(
                ticket=ticket,
            )

            self.ticket_service.assign(
                ticket=ticket,
                ticket_user=ticket_user,
                actor_employee_id=actor.employee_id,
                executor=executor,
                comment=ticket_dto.comment,
            )

            self.uow.admins.touch(
                executor
            )

            return self._save_and_to_dto(
                ticket=ticket,
                ticket_user=ticket_user,
            )

    def require_assign_access(self, ticket_dto: TicketDTO) -> tuple[Ticket, Admin]:
        is_self_assignment = ticket_dto.executor_id == ticket_dto.actor_admin_id
        permission = (
            AdminPermission.TICKET_AT_WORK_REMOTE
            if is_self_assignment
            else AdminPermission.TICKET_ASSIGN_EXECUTOR
        )
        actor = self.actor.require_actor_admin(
            actor_admin_id=ticket_dto.actor_admin_id,
            permission=permission,
        )

        if ticket_dto.executor_id <= 0:
            raise DomainOperationError("assign requires executor_id > 0")

        ticket = self._get_ticket(ticket_dto.ticket_id)
        if is_self_assignment:
            ticket.require_remote_work_recommendation()
            if ticket.current_executor_id() not in (0, actor.employee_id):
                raise DomainOperationError("Ticket is assigned to another executor")
            if ticket.current_status() not in (TicketStatus.ACCEPTED, TicketStatus.ASSIGNED):
                raise DomainOperationError(
                    "Remote self-assignment requires an accepted or assigned ticket"
                )
        return ticket, actor

    # ==================================================================
    # Work
    # ==================================================================

    def start_work(
        self,
        *,
        ticket_dto: TicketDTO,
    ) -> TicketResponseDTO:
        """
        Requires TICKET_AT_WORK.

        Ticket validates that actor is current executor.
        """

        with self.uow:
            actor = self.actor.require_actor_admin(
                actor_admin_id=ticket_dto.actor_admin_id,
                permission=AdminPermission.TICKET_AT_WORK,
            )

            ticket = self._get_ticket(
                ticket_dto.ticket_id,
            )

            ticket_user = self._load_linked_ticket_user(
                ticket=ticket,
            )

            self.ticket_service.start_work(
                ticket=ticket,
                ticket_user=ticket_user,
                actor_employee_id=actor.employee_id,
                work_is_remote=ticket_dto.work_is_remote,
                comment=ticket_dto.comment,
            )

            return self._save_and_to_dto(
                ticket=ticket,
                ticket_user=ticket_user,
            )

    def start_remote_work(
        self,
        *,
        ticket_dto: TicketDTO,
    ) -> TicketResponseDTO:
        """
        Requires TICKET_AT_WORK_REMOTE.

        Ticket performs:

            ACCEPTED
                -> ASSIGNED
                -> AT_WORK

        or:

            ASSIGNED
                -> AT_WORK
        """

        with self.uow:
            actor = self.actor.require_actor_admin(
                actor_admin_id=ticket_dto.actor_admin_id,
                permission=AdminPermission.TICKET_AT_WORK_REMOTE,
            )

            ticket = self._get_ticket(
                ticket_dto.ticket_id,
            )

            ticket_user = self._load_linked_ticket_user(
                ticket=ticket,
            )

            if ticket.current_status() == TicketStatus.ACCEPTED:
                self.ticket_service.ensure_can_assign(ticket=ticket, executor=actor)
                self.uow.admins.touch(actor)

            self.ticket_service.start_remote_work(
                    ticket=ticket,
                    ticket_user=ticket_user,
                    actor_employee_id=actor.employee_id,
                    comment=ticket_dto.comment,
                )


            return self._save_and_to_dto(
                ticket=ticket,
                ticket_user=ticket_user,
            )

    def pause_work(
        self,
        *,
        ticket_dto: TicketDTO,
    ) -> TicketResponseDTO:
        with self.uow:
            ticket, actor = self.require_pause_or_finish_access(ticket_dto)

            ticket_user = self._load_linked_ticket_user(
                ticket=ticket,
            )

            self.ticket_service.pause_work(
                ticket=ticket,
                ticket_user=ticket_user,
                actor_employee_id=actor.employee_id,
                comment=ticket_dto.comment,
            )

            return self._save_and_to_dto(
                ticket=ticket,
                ticket_user=ticket_user,
            )

    def resume_work(
        self,
        *,
        ticket_dto: TicketDTO,
    ) -> TicketResponseDTO:
        with self.uow:
            ticket, actor = self.require_resume_work_access(ticket_dto)

            ticket_user = self._load_linked_ticket_user(
                ticket=ticket,
            )

            self.ticket_service.resume_work(
                ticket=ticket,
                ticket_user=ticket_user,
                actor_employee_id=actor.employee_id,
                work_is_remote=ticket_dto.work_is_remote,
                comment=ticket_dto.comment,
            )

            return self._save_and_to_dto(
                ticket=ticket,
                ticket_user=ticket_user,
            )

    def require_resume_work_access(self, ticket_dto: TicketDTO) -> tuple[Ticket, Admin]:
        if not ticket_dto.work_is_remote:
            actor = self.actor.require_actor_admin(
                actor_admin_id=ticket_dto.actor_admin_id,
                permission=AdminPermission.TICKET_AT_WORK,
            )
            return self._get_ticket(ticket_dto.ticket_id), actor

        actor, permission = self._require_work_actor(ticket_dto.actor_admin_id)
        ticket = self._get_ticket(ticket_dto.ticket_id)
        if permission == AdminPermission.TICKET_AT_WORK_REMOTE:
            ticket.require_remote_work_recommendation()
        return ticket, actor

    # ==================================================================
    # Completion
    # ==================================================================

    def finish_work(
        self,
        *,
        ticket_dto: TicketDTO,
    ) -> TicketResponseDTO:
        """
        Requires general or remote work permission.

        Normal actor:

            AT_WORK
                -> READY_FOR_REVIEW

        Completing review is a separate operation.
        """

        with self.uow:
            ticket, actor = self.require_pause_or_finish_access(ticket_dto)

            ticket_user = self._load_linked_ticket_user(
                ticket=ticket,
            )


            self.ticket_service.submit_for_review(
                    ticket=ticket,
                    ticket_user=ticket_user,
                    actor_employee_id=actor.employee_id,
                    comment=ticket_dto.comment,
                )



            return self._save_and_to_dto(
                ticket=ticket,
                ticket_user=ticket_user,
            )

    def require_pause_or_finish_access(self, ticket_dto: TicketDTO) -> tuple[Ticket, Admin]:
        actor, permission = self._require_work_actor(ticket_dto.actor_admin_id)
        ticket = self._get_ticket(ticket_dto.ticket_id)
        if permission == AdminPermission.TICKET_AT_WORK_REMOTE and (
            ticket.current_executor_id() != actor.employee_id
            or not ticket.current_status_record().work_is_remote
        ):
            raise DomainOperationError("Only the executor of the current remote work may do this")
        return ticket, actor

    def _require_work_actor(self, actor_admin_id: int) -> tuple[Admin, AdminPermission]:
        permission = AdminPermission.TICKET_AT_WORK
        try:
            actor = self.actor.require_actor_admin(
                actor_admin_id=actor_admin_id,
                permission=permission,
            )
        except PermissionError as denied:
            permission = AdminPermission.TICKET_AT_WORK_REMOTE
            try:
                actor = self.actor.require_actor_admin(
                    actor_admin_id=actor_admin_id,
                    permission=permission,
                )
            except PermissionError:
                raise denied from None

        return actor, permission

    def register_work(
        self,
        *,
        ticket_dto: TicketDTO,
    ) -> TicketResponseDTO:
        """
        Requires TICKET_AT_WORK_RETROSPECTIVE.

        Ticket performs:

            ASSIGNED
                -> AT_WORK
                -> READY_FOR_REVIEW


        """

        with self.uow:
            actor = self.actor.require_actor_admin(
                actor_admin_id=ticket_dto.actor_admin_id,
                permission=(
                    AdminPermission.TICKET_AT_WORK_RETROSPECTIVE
                ),
            )

            ticket = self._get_ticket(
                ticket_dto.ticket_id,
            )

            ticket_user = self._load_linked_ticket_user(
                ticket=ticket,
            )

            self.ticket_service.register_work(
                    ticket=ticket,
                    ticket_user=ticket_user,
                    actor_employee_id=actor.employee_id,
                    work_is_remote=ticket_dto.work_is_remote,
                    actual_started_at=ticket_dto.actual_started_at,
                    actual_finished_at=ticket_dto.actual_finished_at,
                    duration=ticket_dto.duration,
                    comment=ticket_dto.comment,
                )



            return self._save_and_to_dto(
                ticket=ticket,
                ticket_user=ticket_user,
            )

    # ==================================================================
    # Finalization
    # ==================================================================

    def execute(
            self,
            *,
            ticket_dto: TicketDTO,
    ) -> TicketResponseDTO:
        """Confirm completed work if an execution permission covers this ticket."""
        with self.uow:
            actor_admin = self.actor.require_actor_admin_any(
                actor_admin_id=ticket_dto.actor_admin_id,
                permissions=(
                    AdminPermission.TICKET_EXECUTED,
                    AdminPermission.TICKET_EXECUTED_OWN,
                    AdminPermission.TICKET_EXECUTED_DEPARTMENT,
                ),
            )

            ticket = self._get_ticket(ticket_dto.ticket_id)
            actor_id = actor_admin.employee_id

            allowed = (
                    self.actor.has_admin_permission(
                        actor_admin_id=actor_id,
                        permission=AdminPermission.TICKET_EXECUTED,
                    )
                    or (
                            actor_admin.department_id > 0
                            and actor_admin.department_id == ticket.department_id
                            and self.actor.has_admin_permission(
                        actor_admin_id=actor_id,
                        permission=AdminPermission.TICKET_EXECUTED_DEPARTMENT,
                    )
                    )
                    or (
                            self.actor.has_admin_permission(
                                actor_admin_id=actor_id,
                                permission=AdminPermission.TICKET_EXECUTED_OWN,
                            )
                            and actor_id == ticket.current_executor_id()
                    )
            )

            if not allowed:
                raise PermissionError("Subject lacks permission to execute this ticket")

            ticket_user = self._load_linked_ticket_user(ticket=ticket)

            self.ticket_service.execute(
                ticket=ticket,
                ticket_user=ticket_user,
                actor_employee_id=actor_id,
                comment=ticket_dto.comment,
            )

            return self._save_and_to_dto(
                ticket=ticket,
                ticket_user=ticket_user,
            )

    def cancel(
        self,
        *,
        ticket_dto: TicketDTO,
    ) -> TicketResponseDTO:
        """
        Requires TICKET_CANCELLED.
        """

        with self.uow:
            actor = self.actor.require_actor_admin(
                actor_admin_id=ticket_dto.actor_admin_id,
                permission=AdminPermission.TICKET_CANCELLED,
            )

            ticket = self._get_ticket(
                ticket_dto.ticket_id,
            )

            ticket_user = self._load_linked_ticket_user(
                ticket=ticket,
            )

            self.ticket_service.cancel(
                ticket=ticket,
                ticket_user=ticket_user,
                actor_employee_id=actor.employee_id,
                comment=ticket_dto.comment,
            )

            return self._save_and_to_dto(
                ticket=ticket,
                ticket_user=ticket_user,
            )


    def delete(self,*,ticket_dto: TicketDTO)->None:
        with self.uow:
            self.actor.require_actor_admin(
                actor_admin_id=ticket_dto.actor_admin_id,
                permission=AdminPermission.TICKET_DELETE,
            )

            ticket = self._get_ticket(
                ticket_dto.ticket_id,
            )

            ticket_user = self._load_linked_ticket_user(
                ticket=ticket,
            )

            self.uow.tickets.delete(ticket_id=ticket_dto.ticket_id)
            if ticket_user is not None:
                self.uow.user_tickets.delete(ticket_id=ticket_user.ticket_user_id)
            self.uow.commit()

    # ==================================================================
    # Queries
    # ==================================================================

    def get_by_id(
        self,
        *,
        ticket_dto: TicketDTO,
    ) -> TicketResponseDTO:
        with self.uow:
            self.actor.require_actor_admin(
                actor_admin_id=ticket_dto.actor_admin_id,
                permission=AdminPermission.TICKET_VIEW,
            )

            ticket = self._get_ticket(
                ticket_dto.ticket_id,
            )

            return TicketAssembler.to_dto(
                ticket
            )

    def get_all(
        self,
        *,
        ticket_dto: TicketDTO,
    ) -> list[TicketResponseDTO]:
        with self.uow:
            self.actor.require_actor_admin(
                actor_admin_id=ticket_dto.actor_admin_id,
                permission=AdminPermission.TICKET_VIEW,
            )
            n=self.uow.tickets.get_all()
            return self._to_dto_list(
                n
            )

    def get_page(
        self,
        *,
        ticket_dto: TicketDTO,
        after_ticket_id: int = 0,
        limit: int = DEFAULT_TICKET_PAGE_SIZE,
        client_id: int | None = None,
    ) -> TicketPageDTO:
        if not 0 <= after_ticket_id <= MAX_TICKET_PAGE_CURSOR:
            raise DomainOperationError(f"after_ticket_id must be between 0 and {MAX_TICKET_PAGE_CURSOR}")
        if not 1 <= limit <= MAX_TICKET_PAGE_SIZE:
            raise DomainOperationError(f"limit must be between 1 and {MAX_TICKET_PAGE_SIZE}")
        if client_id is not None and not 1 <= client_id <= MAX_TICKET_PAGE_CURSOR:
            raise DomainOperationError(f"client_id must be between 1 and {MAX_TICKET_PAGE_CURSOR}")

        with self.uow:
            self.actor.require_actor_admin(
                actor_admin_id=ticket_dto.actor_admin_id,
                permission=AdminPermission.TICKET_VIEW,
            )
            tickets, has_more = self.uow.tickets.get_page(
                after_ticket_id=after_ticket_id,
                limit=limit,
                client_id=client_id,
            )

        return TicketPageDTO(
            items=self._to_dto_list(tickets),
            next_after_ticket_id=tickets[-1].ticket_id if has_more else None,
        )

    def iter_get_all(
        self,
        *,
        ticket_dto: TicketDTO,
        batch_size: int = DEFAULT_TICKET_PAGE_SIZE,
    ) -> Iterator[TicketResponseDTO]:
        """Yield all tickets in ID order, reading one batch at a time."""
        return self._iter_ticket_dtos(
            actor_admin_id=ticket_dto.actor_admin_id,
            batch_size=batch_size,
        )

    def iter_by_client_id(
        self,
        *,
        ticket_dto: TicketDTO,
        batch_size: int = DEFAULT_TICKET_PAGE_SIZE,
    ) -> Iterator[TicketResponseDTO]:
        """Yield a client's tickets in ID order, reading one batch at a time."""
        return self._iter_ticket_dtos(
            actor_admin_id=ticket_dto.actor_admin_id,
            batch_size=batch_size,
            client_id=ticket_dto.client_id,
        )

    def _iter_ticket_dtos(
        self,
        *,
        actor_admin_id: int,
        batch_size: int,
        client_id: int | None = None,
    ) -> Iterator[TicketResponseDTO]:
        if not 1 <= batch_size <= MAX_TICKET_PAGE_SIZE:
            raise DomainOperationError(f"batch_size must be between 1 and {MAX_TICKET_PAGE_SIZE}")
        if client_id is not None and not 1 <= client_id <= MAX_TICKET_PAGE_CURSOR:
            raise DomainOperationError(f"client_id must be between 1 and {MAX_TICKET_PAGE_CURSOR}")

        tickets = (
            self.uow.tickets.iter_get_all(batch_size=batch_size)
            if client_id is None
            else self.uow.tickets.iter_by_client_id(client_id=client_id, batch_size=batch_size)
        )
        with self.uow:
            self.actor.require_actor_admin(
                actor_admin_id=actor_admin_id,
                permission=AdminPermission.TICKET_VIEW,
            )
            batch = list(islice(tickets, batch_size))

        while batch:
            yield from self._to_dto_list(batch)
            if len(batch) < batch_size:
                return

            with self.uow:
                batch = list(islice(tickets, batch_size))

    def get_by_client_id(
        self,
        *,
        ticket_dto: TicketDTO,
    ) -> list[TicketResponseDTO]:
        with self.uow:
            self.actor.require_actor_admin(
                actor_admin_id=ticket_dto.actor_admin_id,
                permission=AdminPermission.TICKET_VIEW,
            )

            return self._to_dto_list(
                self.uow.tickets.get_by_client_id(
                    ticket_dto.client_id,
                )
            )

    def get_by_user_id(
        self,
        *,
        ticket_dto: TicketDTO,
    ) -> list[TicketResponseDTO]:
        with self.uow:
            self.actor.require_actor_admin(
                actor_admin_id=ticket_dto.actor_admin_id,
                permission=AdminPermission.TICKET_VIEW,
            )

            return self._to_dto_list(
                self.uow.tickets.get_by_user_id(
                    ticket_dto.user_id,
                )
            )

    def get_by_contact_user_id(
        self,
        *,
        ticket_dto: TicketDTO,
    ) -> list[TicketResponseDTO]:
        with self.uow:
            self.actor.require_actor_admin(
                actor_admin_id=ticket_dto.actor_admin_id,
                permission=AdminPermission.TICKET_VIEW,
            )

            return self._to_dto_list(
                self.uow.tickets.get_by_contact_user_id(
                    ticket_dto.contact_user_id,
                )
            )

    def get_by_department_id(
        self,
        *,
        ticket_dto: TicketDTO,
    ) -> list[TicketResponseDTO]:
        with self.uow:
            self.actor.require_actor_admin(
                actor_admin_id=ticket_dto.actor_admin_id,
                permission=AdminPermission.TICKET_VIEW,
            )

            return self._to_dto_list(
                self.uow.tickets.get_by_department_id(
                    ticket_dto.department_id,
                )
            )

    def get_by_current_executor(
        self,
        *,
        ticket_dto: TicketDTO,
    ) -> list[TicketResponseDTO]:
        with self.uow:
            self.actor.require_actor_admin(
                actor_admin_id=ticket_dto.actor_admin_id,
                permission=AdminPermission.TICKET_VIEW,
            )

            return self._to_dto_list(
                self.uow.tickets.get_by_current_executor(
                    executor_id=ticket_dto.executor_id,
                )
            )

    def get_open(
        self,
        *,
        ticket_dto: TicketDTO,
    ) -> list[TicketResponseDTO]:
        with self.uow:
            self.actor.require_actor_admin(
                actor_admin_id=ticket_dto.actor_admin_id,
                permission=AdminPermission.TICKET_VIEW,
            )

            return self._to_dto_list(
                self.uow.tickets.get_open()
            )

    def get_closed(
        self,
        *,
        ticket_dto: TicketDTO,
    ) -> list[TicketResponseDTO]:
        with self.uow:
            self.actor.require_actor_admin(
                actor_admin_id=ticket_dto.actor_admin_id,
                permission=AdminPermission.TICKET_VIEW,
            )

            return self._to_dto_list(
                self.uow.tickets.get_finished()
            )

        # ==================================================================
    # Loading
    # ==================================================================

    def _get_ticket(
        self,
        ticket_id: int,
    ) -> Ticket:
        if ticket_id <= 0:
            raise DomainOperationError(
                "ticket_id must be positive"
            )

        return self.uow.tickets.get(
            ticket_id
        )

    def _load_linked_ticket_user(
        self,
        *,
        ticket: Ticket,
    ) -> TicketUser | None:
        """
        Load linked TicketUser.

        Structural consistency is checked by TicketService
        before mutation.
        """

        if ticket.user_ticket_id == 0:
            return None

        return self.uow.user_tickets.get(
            ticket.user_ticket_id
        )

    # ==================================================================
    # Persistence
    # ==================================================================

    def _save_and_to_dto(
        self,
        *,
        ticket: Ticket,
        ticket_user: TicketUser | None = None,
        commit: bool = True,
    ) -> TicketResponseDTO:
        """
        Persist changed aggregates in the current UoW transaction.
        """

        if ticket_user is not None:
            self.uow.user_tickets.save(
                ticket_user
            )

        saved_ticket = self.uow.tickets.save(
            ticket
        )

        response = TicketAssembler.to_dto(saved_ticket)
        if commit:
            self.uow.commit()
        return response

    @staticmethod
    def _to_dto_list(
        tickets: list[Ticket],
    ) -> list[TicketResponseDTO]:
        return [
            TicketAssembler.to_dto(ticket)
            for ticket in tickets
        ]