"""Check executor reports against persisted ticket workflows."""

from contextlib import closing
import sqlite3

import pytest

from src.adapters.repositories.mappers.ticket_mapper import TicketMapper
from src.adapters.uow.sqlite_unit_of_work import SQLiteUnitOfWork
from src.application.dto.ticket_dto import TicketDTO
from src.application.factory import ApplicationServiceFactory
from src.domain.exceptions import DomainOperationError, ItemNotFoundError
from src.domain.rbac.permissions import AdminPermission
from utils.db.connect import Connection
from test_creation_and_refresh import application
from test_ticket_workflows import (
    accepted_pair,
    add_operator,
    support_department,
    ticket_requester,
    transition,
)


REPORT_PATH = "/reports/ticket_executor_work_report"


@pytest.fixture
def report_service(application):
    connection = Connection.create_connection(str(application.database), engine=sqlite3)
    with closing(connection):
        factory = ApplicationServiceFactory(SQLiteUnitOfWork(connection))
        yield factory.ticket_report_service()


def test_executor_report_sums_retroactive_work_without_loading_ticket(
    application, support_department, ticket_requester, report_service, monkeypatch,
):
    first_id, _ = add_operator(application, support_department, AdminPermission.TICKET_AT_WORK)
    second_id, _ = add_operator(application, support_department, AdminPermission.TICKET_AT_WORK_REMOTE)
    _, reader_headers = add_operator(application, support_department, AdminPermission.TICKET_VIEW)
    pair = accepted_pair(application, support_department, ticket_requester, recommended=False)
    root_headers = application.admin_headers
    periods = (
        (first_id, {"duration": "PT30M"}),
        (
            second_id,
            {
                "actual_started_at": "2025-01-15T10:00:00Z",
                "actual_finished_at": "2025-01-15T10:45:00Z",
            },
        ),
        (first_id, {"duration": "PT10M"}),
    )

    for executor_id, work in periods:
        transition(
            application, pair.internal, "executor", root_headers,
            body={"executor_id": executor_id},
        )
        transition(
            application, pair.internal, "complete-work-retroactively", root_headers,
            body=work,
        )

    closed = transition(application, pair.internal, "execute", root_headers)
    assert closed["is_closed"]
    assert closed["time_spent"] == 5100

    def fail_on_ticket_load(*args, **kwargs):
        pytest.fail("The report must work without rehydrating a Ticket")

    monkeypatch.setattr(TicketMapper, "row_to_ticket", fail_on_ticket_load)
    report = report_service.get_work_by_executor(
        ticket_dto=TicketDTO(actor_admin_id=application.admin_id, ticket_id=closed["ticket_id"]),
    )

    expected = [
        {"executor_id": first_id, "duration": 2400},
        {"executor_id": second_id, "duration": 2700},
    ]
    assert report == expected

    response = application.api.get(
        REPORT_PATH,
        params={"ticket_id": closed["ticket_id"]},
        headers=reader_headers,
        follow_redirects=False,
    )
    assert response.status_code == 200, response.text
    assert response.json() == expected


def test_executor_report_is_empty_before_work_starts(
    application, support_department, ticket_requester, report_service,
):
    executor_id, _ = add_operator(application, support_department, AdminPermission.TICKET_AT_WORK)
    pair = accepted_pair(application, support_department, ticket_requester, recommended=False)
    ticket = transition(
        application, pair.internal, "executor", application.admin_headers,
        body={"executor_id": executor_id},
    )

    assert report_service.get_work_by_executor(
        ticket_dto=TicketDTO(actor_admin_id=application.admin_id, ticket_id=ticket["ticket_id"]),
    ) == []

    response = application.api.get(
        REPORT_PATH, params={"ticket_id": ticket["ticket_id"]}, headers=application.admin_headers,
    )
    assert response.status_code == 200, response.text
    assert response.json() == []


def test_executor_report_requires_ticket_view(
    application, support_department, ticket_requester, report_service,
):
    operator_id, operator_headers = add_operator(
        application, support_department, AdminPermission.TICKET_AT_WORK,
    )
    pair = accepted_pair(application, support_department, ticket_requester, recommended=False)
    ticket_id = int(pair.internal.rsplit("/", 1)[-1])

    with pytest.raises(PermissionError):
        report_service.get_work_by_executor(
            ticket_dto=TicketDTO(actor_admin_id=operator_id, ticket_id=ticket_id),
        )

    for headers, expected_status in (
        ({}, 401),
        (application.user_headers, 401),
        (operator_headers, 403),
    ):
        response = application.api.get(REPORT_PATH, params={"ticket_id": ticket_id}, headers=headers)
        assert response.status_code == expected_status, response.text


@pytest.mark.parametrize(
    ("ticket_id", "error", "expected_status"),
    [(0, DomainOperationError, 422), (123456, ItemNotFoundError, 404)],
    ids=["invalid-id", "missing-ticket"],
)
def test_executor_report_rejects_invalid_or_missing_ticket(
    application, report_service, ticket_id, error, expected_status,
):
    with pytest.raises(error):
        report_service.get_work_by_executor(
            ticket_dto=TicketDTO(actor_admin_id=application.admin_id, ticket_id=ticket_id),
        )

    response = application.api.get(
        REPORT_PATH, params={"ticket_id": ticket_id}, headers=application.admin_headers,
    )
    assert response.status_code == expected_status, response.text


def test_executor_report_declares_required_ticket_id_and_admin_auth(application):
    response = application.api.get(REPORT_PATH, headers=application.admin_headers)
    assert response.status_code == 422, response.text

    schema = application.api.get("/openapi.json")
    assert schema.status_code == 200, schema.text
    paths = schema.json()["paths"]
    assert "/reports" not in paths
    operation = paths[REPORT_PATH]["get"]
    assert operation["security"] == [{"AdminAuth": []}]
    assert any(
        parameter["name"] == "ticket_id" and parameter["in"] == "query" and parameter["required"]
        for parameter in operation["parameters"]
    )
