"""HTTP regressions for client and ticket department totals."""

from contextlib import closing
from datetime import UTC, datetime, timedelta
import sqlite3

from src.adapters.repositories.mappers.ticket_mapper import TicketMapper
from src.adapters.uow.sqlite_unit_of_work import SQLiteUnitOfWork
from src.application.services import ticket_report_service
from src.domain.client import Client
from src.domain.department import Department
from src.domain.employee import Admin
from src.domain.rbac.permissions import AdminPermission
from src.domain.statuses.ticket_status import TicketStatus
from src.domain.statuses.ticket_status_record import TicketStatusRecord
from src.domain.ticket import Ticket
from src.domain.value_objects import CommonComment, TextOfTicket
from test_creation_and_refresh import application
from test_ticket_workflows import (
    accepted_pair,
    add_operator,
    support_department,
    ticket_requester,
    transition,
)
from utils.db.connect import Connection


REPORT_PATH = "/reports/clients/summary"


def _save_ticket(uow, actor_id, client_id, created_at, *, department_id=0, closed_at=None):
    ticket = Ticket(
        ticket_id=0, client_id=client_id, department_id=department_id,
        text_of_ticket=TextOfTicket("Synthetic report request"), date_created=created_at,
        statuses=[TicketStatusRecord(
            status=TicketStatus.CREATED, actor_employee_id=actor_id, date_created=created_at,
        )],
    )
    if closed_at is not None:
        ticket.append_status(TicketStatusRecord(
            status=TicketStatus.REJECTED, actor_employee_id=actor_id,
            date_created=closed_at, comment=CommonComment("Test rejection"),
        ))
    return uow.tickets.save(ticket)


def _get_summary(application, *, params=None, headers=None):
    response = application.api.get(
        REPORT_PATH, params=params, headers=application.admin_headers if headers is None else headers,
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_summary_counts_work_for_the_ticket_department(
    application, support_department, ticket_requester, monkeypatch,
):
    headers = application.admin_headers
    with closing(Connection.create_connection(str(application.database), engine=sqlite3)) as connection:
        with SQLiteUnitOfWork(connection) as uow:
            field_department = uow.departments.save(Department.create(name="Test field support"))
            worker = uow.admins.save(Admin.create(first_name="Taylor", department_id=support_department))
            second_worker = uow.admins.save(Admin.create(first_name="Riley", department_id=support_department))
            other_client = uow.clients.save(
                Client.create(name="Other client", created_by_admin_id=application.admin_id),
            )
            empty_client = uow.clients.save(
                Client.create(name="Client with no requests", created_by_admin_id=application.admin_id),
            )

    first = accepted_pair(application, support_department, ticket_requester, recommended=False)
    transition(application, first.internal, "executor", headers, body={"executor_id": worker.employee_id})
    started = datetime.now(UTC) - timedelta(days=7)
    transition(application, first.internal, "complete-work-retroactively", headers, body={
        "actual_started_at": started.isoformat(),
        "actual_finished_at": (started + timedelta(minutes=45)).isoformat(),
    })
    closed = transition(application, first.internal, "execute", headers)
    moved = application.api.patch(
        f"/admin/admins/{worker.employee_id}/department",
        headers=headers, json={"department_id": field_department.department_id},
    )
    assert moved.status_code == 200, moved.text

    second = accepted_pair(application, support_department, ticket_requester, recommended=False)
    transition(application, second.internal, "executor", headers, body={"executor_id": second_worker.employee_id})
    open_ticket = transition(
        application, second.internal, "complete-work-retroactively", headers, body={"duration": "PT10M"},
    )
    assert open_ticket["is_closed"] is False

    first_created = datetime.fromisoformat(closed["date_created"])
    second_created = datetime.fromisoformat(open_ticket["date_created"])
    client_id = closed["client_id"]
    with closing(Connection.create_connection(str(application.database), engine=sqlite3)) as connection:
        with SQLiteUnitOfWork(connection) as uow:
            _save_ticket(
                uow, application.admin_id, client_id, first_created,
                department_id=field_department.department_id, closed_at=second_created,
            )
            _save_ticket(uow, application.admin_id, client_id, first_created)
            _save_ticket(
                uow, application.admin_id, other_client.client_id, first_created,
                department_id=support_department,
            )

    _, reader_headers = add_operator(application, support_department, AdminPermission.TICKET_VIEW)

    def fail_on_ticket_load(*args, **kwargs):
        raise AssertionError("The summary must use the report projections")

    monkeypatch.setattr(TicketMapper, "row_to_ticket", fail_on_ticket_load)
    period = {
        "created_from": min(first_created, second_created).date().isoformat(),
        "created_to": max(first_created, second_created).date().isoformat(),
    }
    expected = [
        {
            "client_id": client_id, "client": "Test client",
            "duration": 3300, "tickets": 4, "closed_tickets": 2,
            "departments": [
                {
                    "department_id": 0, "department": None,
                    "duration": 0, "tickets": 1, "closed_tickets": 0,
                },
                {
                    "department_id": support_department, "department": "Test support",
                    "duration": 3300, "tickets": 2, "closed_tickets": 1,
                },
                {
                    "department_id": field_department.department_id, "department": "Test field support",
                    "duration": 0, "tickets": 1, "closed_tickets": 1,
                },
            ],
        },
        {
            "client_id": other_client.client_id, "client": "Other client",
            "duration": 0, "tickets": 1, "closed_tickets": 0,
            "departments": [
                {
                    "department_id": support_department, "department": "Test support",
                    "duration": 0, "tickets": 1, "closed_tickets": 0,
                },
            ],
        },
    ]
    assert _get_summary(application, params=period, headers=reader_headers) == expected
    assert _get_summary(application, params=period | {"client_id": client_id}) == expected[:1]
    assert _get_summary(application, params=period | {"client_id": empty_client.client_id}) == []


def test_summary_date_defaults_and_inclusive_utc_bounds(application, monkeypatch):
    midnight = datetime(2026, 1, 15, tzinfo=UTC)
    yesterday = midnight - timedelta(days=1)
    tomorrow = midnight + timedelta(days=1)

    class FixedDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return (midnight + timedelta(hours=12)).astimezone(tz)

    monkeypatch.setattr(ticket_report_service, "datetime", FixedDatetime)
    with closing(Connection.create_connection(str(application.database), engine=sqlite3)) as connection:
        with SQLiteUnitOfWork(connection) as uow:
            client_id = uow.users.get(user_id=application.user_id).client_id
            _save_ticket(
                uow, application.admin_id, client_id, midnight - timedelta(microseconds=1),
                closed_at=midnight,
            )
            for created in (midnight, tomorrow - timedelta(microseconds=1), tomorrow):
                _save_ticket(uow, application.admin_id, client_id, created)

    def counts(params):
        result, = _get_summary(application, params=params)
        return result["tickets"], result["closed_tickets"]

    assert counts({}) == (2, 0)
    assert counts({"created_from": yesterday.date().isoformat()}) == (3, 1)
    assert counts({"created_to": tomorrow.date().isoformat()}) == (3, 0)
    assert counts({"created_from": "2026-01-14", "created_to": "2026-01-14"}) == (1, 1)
    assert counts({"created_from": "0001-01-01", "created_to": "9999-12-31"}) == (4, 1)
    assert _get_summary(application, params={"created_from": "2026-01-17", "created_to": "2026-01-17"}) == []


def test_summary_requires_ticket_view_and_valid_filters(application, support_department):
    _, forbidden = add_operator(application, support_department, AdminPermission.TICKET_AT_WORK)
    for headers, status in (({}, 401), (application.user_headers, 401), (forbidden, 403)):
        response = application.api.get(REPORT_PATH, headers=headers)
        assert response.status_code == status, response.text

    for params, status in (
        ({"client_id": 0}, 422),
        ({"created_from": "2026-02-31"}, 422),
        ({"created_from": "2026-01-16", "created_to": "2026-01-15"}, 400),
    ):
        response = application.api.get(REPORT_PATH, headers=application.admin_headers, params=params)
        assert response.status_code == status, response.text
