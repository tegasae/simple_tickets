from __future__ import annotations

from collections import defaultdict
from typing import Iterator

from src.adapters.repositories.base_repository import BaseRepository
from src.adapters.repositories.exceptions import (
    OptimisticLockError,
    PersistenceError,
)
from src.adapters.repositories.gateways.ticket_gateway import (
    TicketCommentGateway,
    TicketGateway,
    TicketStatusGateway,
)
from src.adapters.repositories.mappers.ticket_mapper import TicketMapper
from src.domain.exceptions import ItemNotFoundError
from src.domain.repositories.ticket_report import (
    TicketReportFilters,
    TicketReportStatus,
    TicketReportTicket,
)
from src.domain.repositories.ticket_repository import TicketRepository

from src.domain.statuses.ticket_status_record import TicketStatusRecord
from src.domain.statuses.work_time import WorkStatus
from src.domain.ticket import Ticket
from src.domain.ticket_components import Comment


_MAX_TICKET_BATCH_SIZE = 500


class TicketRepositorySQLite(TicketRepository, BaseRepository):
    """
    SQLite repository for the Ticket aggregate.

    Aggregate persistence:
        Ticket
        TicketStatusRecord[]
        Comment[]

    Status records and comments are append-only.
    Executor history is stored inside TicketStatusRecord.executor_id.
    """



    # ---------------------------
    # Load helpers
    # ---------------------------

    def _load_comments(self, ticket_id: int) -> list[Comment]:
        rows = self._get_many(
            TicketCommentGateway.SELECT_BY_TICKET_ID,
            TicketMapper.COMMENT_FIELDS,
            {"ticket_id": ticket_id},
        )

        return [
            TicketMapper.row_to_comment(row)
            for row in rows
        ]

    def _load_statuses(
        self,
        ticket_id: int,
    ) -> list[TicketStatusRecord]:
        rows = self._get_many(
            TicketStatusGateway.SELECT_BY_TICKET_ID,
            TicketMapper.STATUS_FIELDS,
            {"ticket_id": ticket_id},
        )

        return [
            TicketMapper.row_to_status_record(row)
            for row in rows
        ]

    def _load_ticket(self, row: dict) -> Ticket:
        ticket_id = row["ticket_id"]

        statuses = self._load_statuses(ticket_id)
        comments = self._load_comments(ticket_id)

        return TicketMapper.row_to_ticket(
            row,
            statuses=statuses,
            comments=comments,
        )

    def _load_page_tickets(self, rows: list[dict]) -> list[Ticket]:
        if not rows:
            return []

        params = {f"ticket_id_{index}": row["ticket_id"] for index, row in enumerate(rows)}
        placeholders = ", ".join(f":{name}" for name in params)

        statuses: defaultdict[int, list[TicketStatusRecord]] = defaultdict(list)
        for row in self._get_many(
            TicketStatusGateway.SELECT_BY_TICKET_IDS.format(ticket_ids=placeholders),
            ["ticket_id", *TicketMapper.STATUS_FIELDS],
            params,
        ):
            statuses[row["ticket_id"]].append(TicketMapper.row_to_status_record(row))

        comments: defaultdict[int, list[Comment]] = defaultdict(list)
        for row in self._get_many(
            TicketCommentGateway.SELECT_BY_TICKET_IDS.format(ticket_ids=placeholders),
            ["ticket_id", *TicketMapper.COMMENT_FIELDS],
            params,
        ):
            comments[row["ticket_id"]].append(TicketMapper.row_to_comment(row))

        return [
            TicketMapper.row_to_ticket(
                row,
                statuses=statuses[row["ticket_id"]],
                comments=comments[row["ticket_id"]],
            )
            for row in rows
        ]

    # ---------------------------
    # Append-only sync helpers
    # ---------------------------

    def _append_new_comments(self, ticket: Ticket) -> None:
        for comment in ticket.new_comments():
            result = self._exec(
                TicketCommentGateway.INSERT,
                TicketMapper.comment_params(
                    ticket_id=ticket.ticket_id,
                    comment=comment,
                ),
            )

            comment.comment_id = result.last_row_id

    def _append_new_statuses(self, ticket: Ticket) -> None:
        for record in ticket.new_statuses():
            result = self._exec(
                TicketStatusGateway.INSERT,
                TicketMapper.status_record_params(
                    ticket_id=ticket.ticket_id,
                    record=record,
                ),
            )

            record.status_id = result.last_row_id

    # ---------------------------
    # Reads
    # ---------------------------

    def get(self, ticket_id: int) -> Ticket:
        row = self._get_one(
            TicketGateway.SELECT_BY_ID,
            TicketMapper.TICKET_FIELDS,
            {"ticket_id": ticket_id},
        )

        if not row:
            raise ItemNotFoundError(f"Ticket {ticket_id}")

        return self._load_ticket(row)

    def get_work_history(self, ticket_id: int) -> list[WorkStatus]:
        rows = self._get_many(
            TicketStatusGateway.SELECT_WORK_HISTORY_BY_TICKET_ID,
            TicketMapper.WORK_HISTORY_FIELDS,
            {"ticket_id": ticket_id},
        )
        if not rows:
            raise ItemNotFoundError(f"Ticket {ticket_id}")

        return [
            TicketMapper.row_to_work_history_entry(row)
            for row in rows
            if row["status"] is not None
        ]

    def get_report_tickets(self, filters: TicketReportFilters) -> list[TicketReportTicket]:
        params = {
            name: value
            for name, value in (
                ("ticket_id", filters.ticket_id),
                ("client_id", filters.client_id),
                ("department_id", filters.department_id),
            )
            if value is not None
        }
        predicates = [f"ticket.{name} = :{name}" for name in params]
        where = "WHERE " + " AND ".join(predicates) if predicates else ""
        rows = self._get_many(
            TicketGateway.SELECT_REPORT_TICKETS.format(where=where),
            TicketMapper.REPORT_TICKET_FIELDS,
            params,
        )

        # Compare decoded UTC times so older SQLite date encodings work as well.
        tickets = map(TicketMapper.row_to_report_ticket, rows)
        return [ticket for ticket in tickets if filters.matches_dates_and_state(ticket)]

    def get_report_histories(self, ticket_ids: list[int]) -> dict[int, list[TicketReportStatus]]:
        histories: dict[int, list[TicketReportStatus]] = {}
        # Keep the number of bound SQLite parameters within a single batch.
        batch_size = 500
        for start in range(0, len(ticket_ids), batch_size):
            batch = ticket_ids[start:start + batch_size]
            params = {f"ticket_id_{index}": ticket_id for index, ticket_id in enumerate(batch)}
            placeholders = ", ".join(f":{name}" for name in params)
            rows = self._get_many(
                TicketStatusGateway.SELECT_REPORT_HISTORIES.format(ticket_ids=placeholders),
                TicketMapper.REPORT_HISTORY_FIELDS,
                params,
            )
            for row in rows:
                histories.setdefault(row["ticket_id"], []).append(TicketMapper.row_to_report_status(row))
        return histories

    def get_by_user_ticket_id(
            self,
            user_ticket_id: int,
    ) -> Ticket:
        row = self._get_one(
            TicketGateway.SELECT_BY_USER_TICKET_ID,
            TicketMapper.TICKET_FIELDS,
            {"user_ticket_id": user_ticket_id},
        )

        if not row:
            raise ItemNotFoundError(
                f"Ticket for user ticket {user_ticket_id}"
            )

        return self._load_ticket(row)

    def get_all(self) -> list[Ticket]:
        return self._load_many_tickets(
            TicketGateway.SELECT_ALL,
        )

    def get_page(
        self,
        *,
        after_ticket_id: int,
        limit: int,
        client_id: int | None = None,
    ) -> tuple[list[Ticket], bool]:
        sql = TicketGateway.SELECT_ALL_BATCH
        params = {"last_id": after_ticket_id, "limit": limit + 1}
        if client_id is not None:
            sql = TicketGateway.SELECT_BY_CLIENT_ID_BATCH
            params["client_id"] = client_id

        rows = self._get_many(
            sql,
            TicketMapper.TICKET_FIELDS,
            params,
        )
        return self._load_page_tickets(rows[:limit]), len(rows) > limit



    def iter_by_client_id(
            self,
            *,
            client_id: int,
            batch_size: int = _MAX_TICKET_BATCH_SIZE,
    ) -> Iterator[Ticket]:
        """Yield a client's tickets in ID order, loading history per batch."""
        return self._iter_tickets(batch_size=batch_size, client_id=client_id)

    def iter_get_all(
            self,
            *,
            batch_size: int = _MAX_TICKET_BATCH_SIZE,
    ) -> Iterator[Ticket]:
        return self._iter_tickets(batch_size=batch_size)

    def _iter_tickets(
            self,
            *,
            batch_size: int,
            client_id: int | None = None,
    ) -> Iterator[Ticket]:
        if batch_size <= 0:
            raise ValueError("batch_size must be positive")

        # Bound the parameter count in bulk history reads even for large batch sizes.
        limit = min(batch_size, _MAX_TICKET_BATCH_SIZE)
        last_id = 0

        while True:
            tickets, has_more = self.get_page(
                after_ticket_id=last_id,
                limit=limit,
                client_id=client_id,
            )
            yield from tickets
            if not has_more:
                return

            last_id = tickets[-1].ticket_id


    def get_by_client_id(
            self,
            client_id: int,
    ) -> list[Ticket]:
        return self._load_many_tickets(
            TicketGateway.SELECT_BY_CLIENT_ID,
            {"client_id": client_id},
        )

    def get_by_user_id(
            self,
            user_id: int,
    ) -> list[Ticket]:
        return self._load_many_tickets(
            TicketGateway.SELECT_BY_USER_ID,
            {"user_id": user_id},
        )

    def get_by_contact_user_id(
            self,
            contact_user_id: int,
    ) -> list[Ticket]:
        return self._load_many_tickets(
            TicketGateway.SELECT_BY_CONTACT_USER_ID,
            {"contact_user_id": contact_user_id},
        )


    def get_by_department_id(
            self,
            department_id: int,
    ) -> list[Ticket]:
        return self._load_many_tickets(
            TicketGateway.SELECT_BY_DEPARTMENT_ID,
            {"department_id": department_id},
        )

    def get_by_current_executor(
            self,
            executor_id: int,
    ) -> list[Ticket]:
        return self._load_many_tickets(
            TicketGateway.SELECT_BY_EXECUTOR_ID,
            {"current_executor_id": executor_id},
        )

    def get_open(self,client_id:int=0) -> list[Ticket]:
        if client_id:
            sql=TicketGateway.SELECT_BY_OPEN_CLIENT_ID
        else:
            sql = TicketGateway.SELECT_BY_OPEN
        return self._load_many_tickets(
            sql,
            {"client_id":client_id}
        )

    def get_finished(self,client_id:int=0) -> list[Ticket]:
        if client_id:
            sql=TicketGateway.SELECT_BY_FINISHED_CLIENT_ID
        else:
            sql = TicketGateway.SELECT_BY_FINISHED

        return self._load_many_tickets(
            sql,
            {"client_id": client_id} if client_id else None,
        )




    # ---------------------------
    # Save
    # ---------------------------

    def save(self, ticket: Ticket) -> Ticket:
        """
        Saves Ticket aggregate.

        For a new ticket:
            1. inserts Ticket row;
            2. inserts initial status history;
            3. inserts initial comments.

        For an existing ticket:
            1. updates Ticket root using optimistic locking;
            2. appends new status records;
            3. appends new comments.
        """
        try:
            if ticket.ticket_id == 0:
                result = self._exec(
                    TicketGateway.INSERT,
                    TicketMapper.ticket_params(ticket),
                )

                ticket.ticket_id = result.last_row_id

                self._append_new_statuses(ticket)
                self._append_new_comments(ticket)

                return ticket

            result = self._exec(
                TicketGateway.UPDATE,
                TicketMapper.ticket_params(ticket),
            )

            if result.rowcount == 0:
                raise OptimisticLockError(
                    f"Ticket {ticket.ticket_id} "
                    f"was changed by another transaction"
                )

            self._append_new_statuses(ticket)
            self._append_new_comments(ticket)

            ticket.version += 1

            return ticket

        except (OptimisticLockError, PersistenceError):
            raise
        except Exception as exc:
            raise PersistenceError(
                f"Failed to save ticket {ticket.ticket_id}: {exc}"
            ) from exc

    # ---------------------------
    # Delete
    # ---------------------------

    def delete(self, ticket_id: int) -> None:
        """
        ticket_status_records and ticket_comments must use
        ON DELETE CASCADE for ticket_id foreign key.
        """
        self._exec(
            TicketGateway.DELETE,
            {"ticket_id": ticket_id},
        )

    # ---------------------------
    # Reference checks
    # ---------------------------

    def does_client_exist(self, client_id: int) -> bool:
        """
        Historical name preserved.

        Returns True when at least one Ticket belongs to client_id.
        """
        row = self._get_one(
            TicketGateway.COUNT_BY_CLIENT_ID,
            ["cnt"],
            {"client_id": client_id},
        )

        return bool(row and int(row["cnt"]) > 0)

    def does_user_tickets_exist(
        self,
        user_ticket_id: int,
    ) -> bool:
        """
        Historical name preserved.

        Returns True when at least one Ticket references user_ticket_id.
        """
        row = self._get_one(
            TicketGateway.COUNT_BY_USER_TICKET_ID,
            ["cnt"],
            {"user_ticket_id": user_ticket_id},
        )

        return bool(row and int(row["cnt"]) > 0)

    def has_admin_reference(self, admin_id: int) -> bool:
        """
        Checks whether an Admin is referenced by Ticket aggregate data.

        Reference sources:
            - Ticket.admin_id;
            - TicketStatusRecord.actor_employee_id;
            - TicketStatusRecord.executor_id;
            - Comment.employee_id.
        """
        return (
            self._exists(
                TicketStatusGateway.EXISTS_BY_EMPLOYEE_ID,
                {"employee_id": admin_id},
            )
            or self._exists(
                TicketCommentGateway.EXISTS_BY_EMPLOYEE_ID,
                {"employee_id": admin_id},
            )
        )

    def has_department_reference(self, department_id: int) -> bool:
        return self._exists(
            TicketGateway.EXISTS_BY_DEPARTMENT_ID,
            {"department_id": department_id},
        )

    def touch(
            self,
            ticket: Ticket,
    ) -> None:
        self._touch_version(
            TicketGateway.TOUCH,
            {
                "ticket_id": ticket.ticket_id,
                "version": ticket.version,
            },
            entity_name="Ticket",
            entity_id=ticket.ticket_id,
        )

        ticket.version += 1

    def _load_many_tickets(
            self,
            sql: str,
            params: dict[str, object] | None = None,
    ) -> list[Ticket]:
        rows = self._get_many(
            sql,
            TicketMapper.TICKET_FIELDS,
            params,
        )
        r=[]
        for row in rows:
            t=self._load_ticket(row)
            r.append(t)

        return r



'''
    def search(
            self,
            criteria: TicketSearchCriteria,
    ) -> list[Ticket]:
        where: list[str] = []
        params: dict[str, object] = {}

        if criteria.client_id != 0:
            where.append("t.client_id = :client_id")
            params["client_id"] = criteria.client_id

        if criteria.user_id != 0:
            where.append("t.user_id = :user_id")
            params["user_id"] = criteria.user_id

        if criteria.admin_id != 0:
            where.append("t.admin_id = :admin_id")
            params["admin_id"] = criteria.admin_id

        if criteria.department_id != 0:
            where.append("t.department_id = :department_id")
            params["department_id"] = criteria.department_id

        if criteria.executor_id != 0:
            where.append(
                "current_executor.executor_id = :executor_id"
            )
            params["executor_id"] = criteria.executor_id

        if criteria.status:
            where.append("current_status.status = :status")
            params["status"] = criteria.status

        if criteria.is_closed is not None:
            where.append("t.is_closed = :is_closed")
            params["is_closed"] = 1 if criteria.is_closed else 0

        if criteria.date_from is not None:
            where.append("t.date_created >= :date_from")
            params["date_from"] = criteria.date_from

        if criteria.date_to is not None:
            where.append("t.date_created < :date_to")
            params["date_to"] = criteria.date_to

        if criteria.text:
            where.append(
                """
                (
                    lower(t.text_of_ticket) LIKE :text
                    OR lower(t.description) LIKE :text
                )
                """
            )
            params["text"] = f"%{criteria.text.lower()}%"

        where_sql = ""

        if where:
            where_sql = "WHERE " + " AND ".join(where)

        params["limit"] = criteria.limit
        params["offset"] = criteria.offset

        sql = f"""
            SELECT
                t.ticket_id
            FROM tickets AS t

            LEFT JOIN ticket_status_records AS current_status
                ON current_status.status_id = (
                    SELECT status_record.status_id
                    FROM ticket_status_records AS status_record
                    WHERE status_record.ticket_id = t.ticket_id
                    ORDER BY status_record.status_id DESC
                    LIMIT 1
                )

            LEFT JOIN ticket_status_records AS current_executor
                ON current_executor.status_id = (
                    SELECT executor_record.status_id
                    FROM ticket_status_records AS executor_record
                    WHERE executor_record.ticket_id = t.ticket_id
                      AND executor_record.executor_id IS NOT NULL
                    ORDER BY executor_record.status_id DESC
                    LIMIT 1
                )

            {where_sql}

            ORDER BY t.date_created DESC, t.ticket_id DESC
            LIMIT :limit
            OFFSET :offset
        """

        rows = self._get_many(
            sql,
            ["ticket_id"],
            params,
        )

        return [
            self.get(row["ticket_id"])
            for row in rows
        ]
        
        '''

