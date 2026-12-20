"""Check NDJSON ticket streams and read transaction boundaries."""

from contextlib import closing
import json
import sqlite3

import pytest

from src.adapters.repositories.ticket_repository import TicketRepositorySQLite
from src.adapters.uow.sqlite_unit_of_work import SQLiteUnitOfWork
from src.application.dto.ticket_dto import TicketDTO
from src.application.factory import ApplicationServiceFactory
from src.domain.rbac.permissions import AdminPermission
from test_client_ticket_pagination import client_tickets
from test_creation_and_refresh import application
from test_ticket_deletion_permission import admin_headers_with_permission
from utils.db.connect import Connection


@pytest.mark.parametrize("by_client", [False, True], ids=["all", "client"])
def test_ticket_stream_matches_the_ticket_list(application, client_tickets, by_client):
    client_id, client_ids, all_ids = client_tickets
    base_path = "/admin/tickets"
    if by_client:
        base_path += f"/by-client/{client_id}"
    expected_ids = client_ids if by_client else all_ids

    listing = application.api.get(
        base_path if by_client else base_path + "/", headers=application.admin_headers,
    )
    assert listing.status_code == 200, listing.text
    headers = admin_headers_with_permission(application, AdminPermission.TICKET_VIEW.value)

    with application.api.stream(
        "GET", base_path + "/stream", params={"batch_size": 2}, headers=headers,
    ) as response:
        assert response.status_code == 200
        assert response.headers["content-type"] == "application/x-ndjson"
        tickets = [json.loads(line) for line in response.iter_lines()]

    assert [ticket["ticket_id"] for ticket in tickets] == expected_ids
    assert tickets == listing.json()


def test_ticket_service_stream_closes_each_transaction_before_yielding(application, client_tickets):
    _, _, all_ids = client_tickets
    statements = []
    with closing(Connection.create_connection(str(application.database), engine=sqlite3)) as connection:
        connection.connect.set_trace_callback(statements.append)
        uow = SQLiteUnitOfWork(connection)
        service = ApplicationServiceFactory(uow).ticket_service()
        tickets = service.iter_get_all(
            ticket_dto=TicketDTO(actor_admin_id=application.admin_id), batch_size=2,
        )
        assert statements == []

        def ticket_reads():
            return [
                statement for statement in statements
                if " from tickets " in " ".join(statement.lower().split())
            ]

        assert next(tickets).ticket_id == all_ids[0]
        assert len(ticket_reads()) == 1
        assert not connection.connect.in_transaction

        assert next(tickets).ticket_id == all_ids[1]
        assert len(ticket_reads()) == 1
        assert not connection.connect.in_transaction

        assert next(tickets).ticket_id == all_ids[2]
        assert len(ticket_reads()) == 2
        assert not connection.connect.in_transaction


def test_ticket_stream_checks_access_and_parameters_before_sending_ndjson(application, monkeypatch):
    restricted = admin_headers_with_permission(application, AdminPermission.TICKET_AT_WORK.value)
    iterator_calls = []

    def track_iterator(self, *, batch_size, client_id=None):
        iterator_calls.append(client_id)
        return iter(())

    monkeypatch.setattr(TicketRepositorySQLite, "iter_get_all", track_iterator)
    monkeypatch.setattr(TicketRepositorySQLite, "iter_by_client_id", track_iterator)

    for path in ("/admin/tickets/stream", "/admin/tickets/by-client/1/stream"):
        unauthorized = application.api.get(path)
        assert unauthorized.status_code == 401, unauthorized.text

        forbidden = application.api.get(path, headers=restricted)
        assert forbidden.status_code == 403, forbidden.text
        assert forbidden.headers["content-type"] == "application/json"

        for batch_size in (0, 101):
            invalid = application.api.get(
                path, params={"batch_size": batch_size}, headers=application.admin_headers,
            )
            assert invalid.status_code == 422, invalid.text

    invalid_client = application.api.get(
        "/admin/tickets/by-client/0/stream", headers=application.admin_headers,
    )
    assert invalid_client.status_code == 422, invalid_client.text
    assert iterator_calls == []


def test_empty_ticket_stream_and_openapi_media_type(application):
    empty = application.api.get("/admin/tickets/stream", headers=application.admin_headers)
    assert empty.status_code == 200, empty.text
    assert empty.headers["content-type"] == "application/x-ndjson"
    assert empty.content == b""

    schema = application.api.get("/openapi.json")
    assert schema.status_code == 200, schema.text
    for path in ("/admin/tickets/stream", "/admin/tickets/by-client/{client_id}/stream"):
        response = schema.json()["paths"][path]["get"]["responses"]["200"]
        assert "application/x-ndjson" in response["content"]
