"""HTTP regressions for the lightweight internal ticket report."""

from contextlib import closing
from datetime import UTC, datetime, timedelta, timezone
import sqlite3

import pytest

from src.adapters.repositories.mappers.ticket_mapper import TicketMapper
from src.adapters.uow.sqlite_unit_of_work import SQLiteUnitOfWork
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


REPORT_PATH = "/reports/tickets"
DEPARTMENT_REPORT_PATH = "/reports/tickets/by-department"


def test_ticket_report_groups_work_and_uses_current_executor_department(
    application, support_department, ticket_requester, monkeypatch,
):
    with closing(Connection.create_connection(str(application.database), engine=sqlite3)) as connection:
        with SQLiteUnitOfWork(connection) as uow:
            other_department = uow.departments.save(Department.create(name="Test field support"))
            first = uow.admins.save(
                Admin.create(first_name="Alex", last_name="Baker", department_id=support_department),
            )
            second = uow.admins.save(
                Admin.create(first_name="Sam", department_id=support_department),
            )

    _, reader_headers = add_operator(
        application, other_department.department_id, AdminPermission.TICKET_VIEW,
    )
    pair = accepted_pair(application, support_department, ticket_requester, recommended=False)
    headers = application.admin_headers
    periods = (
        (first.employee_id, {"duration": "PT30M"}),
        (
            second.employee_id,
            {
                "actual_started_at": "2025-01-15T10:00:00Z",
                "actual_finished_at": "2025-01-15T10:45:00Z",
            },
        ),
        (first.employee_id, {"duration": "PT10M"}),
    )
    for executor_id, work in periods:
        transition(application, pair.internal, "executor", headers, body={"executor_id": executor_id})
        transition(application, pair.internal, "complete-work-retroactively", headers, body=work)
    closed = transition(application, pair.internal, "execute", headers)
    assert closed["current_executor_id"] == 0

    filters = {
        "ticket_id": closed["ticket_id"],
        "created_from": closed["date_created"],
        "finished_from": closed["date_finished"],
    }

    def report_by_department():
        response = application.api.get(DEPARTMENT_REPORT_PATH, headers=reader_headers, params=filters)
        assert response.status_code == 200, response.text
        result, = response.json()
        return result

    assert report_by_department()["departments"] == [
        {"department_id": support_department, "department": "Test support", "duration": 5100},
    ]

    moved = application.api.patch(
        f"/admin/admins/{first.employee_id}/department",
        headers=headers,
        json={"department_id": other_department.department_id},
    )
    assert moved.status_code == 200, moved.text

    def fail_on_ticket_load(*args, **kwargs):
        pytest.fail("The report must work without rehydrating a Ticket")

    monkeypatch.setattr(TicketMapper, "row_to_ticket", fail_on_ticket_load)
    response = application.api.get(
        REPORT_PATH, headers=reader_headers,
        params=filters,
        follow_redirects=False,
    )
    assert response.status_code == 200, response.text
    report = response.json()
    assert len(report) == 1
    report[0]["executors"].sort(key=lambda executor: executor["executor_id"])
    assert report == [{
        "ticket_id": closed["ticket_id"],
        "client_id": closed["client_id"],
        "client": "Test client",
        "department_id": support_department,
        "department": "Test support",
        "is_closed": True,
        "last_executor_id": first.employee_id,
        "last_executor": "Alex Baker",
        "date_created": closed["date_created"],
        "date_finished": closed["date_finished"],
        "text_of_ticket": "Test support request",
        "time_spent": 5100,
        "executors": [
            {
                "executor_id": first.employee_id,
                "executor": "Alex Baker",
                "duration": 2400,
                "department_id": other_department.department_id,
                "department": "Test field support",
            },
            {
                "executor_id": second.employee_id,
                "executor": "Sam",
                "duration": 2700,
                "department_id": support_department,
                "department": "Test support",
            },
        ],
    }]

    expected_summary = {field: value for field, value in report[0].items() if field != "executors"}
    assert report_by_department() == expected_summary | {
        "departments": [
            {"department_id": support_department, "department": "Test support", "duration": 2700},
            {
                "department_id": other_department.department_id,
                "department": "Test field support",
                "duration": 2400,
            },
        ],
    }

    wrong_department = application.api.get(
        REPORT_PATH, headers=reader_headers,
        params={"ticket_id": closed["ticket_id"], "department_id": other_department.department_id},
    )
    assert wrong_department.status_code == 200, wrong_department.text
    assert wrong_department.json() == []

    removed = application.api.delete(f"/admin/admins/{first.employee_id}/department", headers=headers)
    assert removed.status_code == 200, removed.text
    assert report_by_department() == expected_summary | {
        "departments": [
            {"department_id": 0, "department": None, "duration": 2400},
            {"department_id": support_department, "department": "Test support", "duration": 2700},
        ],
    }


@pytest.mark.parametrize("report_path", (REPORT_PATH, DEPARTMENT_REPORT_PATH))
def test_ticket_report_combines_filters_and_applies_half_open_date_ranges(
    application, support_department, report_path,
):
    created_from = datetime(2026, 1, 15, 8, tzinfo=UTC)
    created_between = created_from + timedelta(hours=1)
    created_before = created_from + timedelta(hours=2)
    finished_from = created_from + timedelta(hours=3)
    finished_between = created_from + timedelta(hours=4)
    finished_before = created_from + timedelta(hours=5)

    with closing(Connection.create_connection(str(application.database), engine=sqlite3)) as connection:
        with SQLiteUnitOfWork(connection) as uow:
            client_id = uow.users.get(user_id=application.user_id).client_id
            other_client = uow.clients.save(
                Client.create(name="Other client", created_by_admin_id=application.admin_id),
            )
            other_department = uow.departments.save(Department.create(name="Other department"))
            cases = (
                ("created at upper bound", client_id, support_department, created_before, finished_from),
                ("matching bounds", client_id, support_department, created_from, finished_from),
                ("finished at upper bound", client_id, support_department, created_between, finished_before),
                ("open request", client_id, support_department, created_between, None),
                ("other department", client_id, other_department.department_id, created_between, finished_between),
                ("other client", other_client.client_id, support_department, created_between, finished_between),
            )
            tickets = {}
            for label, ticket_client, department, created, finished in cases:
                ticket = Ticket(
                    ticket_id=0, client_id=ticket_client, department_id=department,
                    text_of_ticket=TextOfTicket(label), date_created=created,
                    statuses=[TicketStatusRecord(
                        status=TicketStatus.CREATED, actor_employee_id=application.admin_id,
                        date_created=created,
                    )],
                )
                if finished is not None:
                    ticket.append_status(TicketStatusRecord(
                        status=TicketStatus.REJECTED, actor_employee_id=application.admin_id,
                        date_created=finished, comment=CommonComment("Test rejection"),
                    ))
                tickets[label] = uow.tickets.save(ticket).ticket_id

            legacy_ticket_id = tickets["matching bounds"]
            legacy_timezone = timezone(timedelta(hours=-5))
            legacy_created = created_from.astimezone(legacy_timezone).isoformat()
            legacy_finished = finished_from.astimezone(legacy_timezone).isoformat()
            connection.connect.execute(
                "UPDATE tickets SET date_created = ?, date_finished = ? WHERE ticket_id = ?",
                (legacy_created, legacy_finished, legacy_ticket_id),
            )
            connection.connect.executemany(
                "UPDATE ticket_status_records SET date_created = ? WHERE ticket_id = ? AND status = ?",
                [
                    (legacy_created, legacy_ticket_id, TicketStatus.CREATED),
                    (legacy_finished, legacy_ticket_id, TicketStatus.REJECTED),
                ],
            )

    def report_ids(params):
        response = application.api.get(report_path, headers=application.admin_headers, params=params)
        assert response.status_code == 200, response.text
        return [ticket["ticket_id"] for ticket in response.json()]

    creation_range = {
        "created_from": created_from.astimezone(timezone(timedelta(hours=2))).isoformat(),
        "created_before": created_before.isoformat(),
    }
    completion_range = {
        "finished_from": finished_from.isoformat(),
        "finished_before": finished_before.isoformat(),
    }
    scope = {"client_id": client_id, "department_id": support_department}

    assert report_ids({}) == list(tickets.values())
    assert report_ids({
        "created_from": "0001-01-01T00:00:00+01:00",
        "created_before": "9999-12-31T23:00:00-02:00",
    }) == list(tickets.values())
    assert report_ids(creation_range | scope) == [
        tickets["matching bounds"], tickets["finished at upper bound"], tickets["open request"],
    ]
    assert report_ids(completion_range | scope) == [
        tickets["created at upper bound"], tickets["matching bounds"],
    ]
    assert report_ids(creation_range | completion_range | scope | {"is_closed": True}) == [
        tickets["matching bounds"],
    ]
    assert report_ids({
        "ticket_id": legacy_ticket_id,
        "created_from": created_from.isoformat(),
        "finished_from": finished_from.isoformat(),
    }) == [legacy_ticket_id]
    assert report_ids({"ticket_id": legacy_ticket_id, "created_before": created_from.isoformat()}) == []
    assert report_ids({"ticket_id": legacy_ticket_id, "finished_before": finished_from.isoformat()}) == []
    assert report_ids(creation_range | scope | {"is_closed": False}) == [tickets["open request"]]
    assert report_ids({"ticket_id": tickets["matching bounds"], "is_closed": False}) == []
    assert report_ids({"ticket_id": max(tickets.values()) + 1}) == []


@pytest.mark.parametrize("report_path", (REPORT_PATH, DEPARTMENT_REPORT_PATH))
def test_ticket_report_requires_admin_with_ticket_view(application, support_department, report_path):
    _, forbidden_headers = add_operator(application, support_department, AdminPermission.TICKET_AT_WORK)
    for headers, expected_status in (
        ({}, 401),
        (application.user_headers, 401),
        (forbidden_headers, 403),
    ):
        response = application.api.get(report_path, headers=headers)
        assert response.status_code == expected_status, response.text

    response = application.api.get("/openapi.json")
    assert response.status_code == 200, response.text
    operation = response.json()["paths"][report_path]["get"]
    assert operation["security"] == [{"AdminAuth": []}]
    assert {parameter["name"] for parameter in operation["parameters"] if parameter["in"] == "query"} == {
        "ticket_id", "client_id", "department_id", "created_from", "created_before",
        "finished_from", "finished_before", "is_closed",
    }
    assert all(not parameter["required"] for parameter in operation["parameters"])


@pytest.mark.parametrize("report_path", (REPORT_PATH, DEPARTMENT_REPORT_PATH))
def test_ticket_report_validates_filters(application, report_path):
    for params in (
        {"ticket_id": 0},
        {"ticket_id": 2**63},
        {"client_id": -1},
        {"department_id": "invalid"},
        {"created_from": "2026-01-15T08:00:00"},
        {"finished_before": "invalid"},
        {"is_closed": "invalid"},
    ):
        response = application.api.get(report_path, headers=application.admin_headers, params=params)
        assert response.status_code == 422, (params, response.text)

    for field in ("created", "finished"):
        params = {f"{field}_from": "2026-01-15T09:00:00Z", f"{field}_before": "2026-01-15T08:00:00Z"}
        response = application.api.get(report_path, headers=application.admin_headers, params=params)
        assert response.status_code == 400, (params, response.text)


@pytest.mark.parametrize(
    ("report_path", "group_field"),
    ((REPORT_PATH, "executors"), (DEPARTMENT_REPORT_PATH, "departments")),
)
def test_ticket_report_returns_300_rows_with_constant_history_queries(application, monkeypatch, report_path, group_field):
    with closing(Connection.create_connection(str(application.database), engine=sqlite3)) as connection:
        with SQLiteUnitOfWork(connection) as uow:
            client_id = uow.users.get(user_id=application.user_id).client_id
            tickets = []
            for index in range(1, 301):
                ticket = Ticket.create(
                    client_id=client_id, admin_id=application.admin_id,
                    text_of_ticket=f"Test report ticket {index}",
                )
                tickets.append(uow.tickets.save(ticket))
    ticket_ids = [ticket.ticket_id for ticket in tickets]

    statements = []
    create_connection = Connection.create_connection

    def connect_with_trace(cls, *args, **kwargs):
        connection = create_connection(*args, **kwargs)
        connection.connect.set_trace_callback(statements.append)
        return connection

    monkeypatch.setattr(Connection, "create_connection", classmethod(connect_with_trace))

    def fetch(params):
        statements.clear()
        response = application.api.get(report_path, headers=application.admin_headers, params=params)
        assert response.status_code == 200, response.text
        selects = [sql.lower() for sql in statements if sql.lstrip().upper().startswith(("SELECT", "WITH"))]
        assert all("ticket_comments" not in sql for sql in selects)
        history_queries = sum("ticket_status_records" in sql for sql in selects)
        return response.json(), history_queries

    one, one_history_queries = fetch({"ticket_id": ticket_ids[0]})
    all_tickets, all_history_queries = fetch({})
    assert [ticket["ticket_id"] for ticket in all_tickets] == ticket_ids
    assert one == all_tickets[:1]
    assert 0 < one_history_queries == all_history_queries
    reported_created = datetime.fromisoformat(one[0]["date_created"])
    assert reported_created.utcoffset() == timedelta(0)
    assert one[0] | {"date_created": reported_created} == {
        "ticket_id": ticket_ids[0],
        "client_id": client_id,
        "client": "Test client",
        "department_id": 0,
        "department": None,
        "is_closed": False,
        "last_executor_id": 0,
        "last_executor": None,
        "date_created": tickets[0].date_created,
        "date_finished": None,
        "text_of_ticket": "Test report ticket 1",
        "time_spent": 0,
        group_field: [],
    }
