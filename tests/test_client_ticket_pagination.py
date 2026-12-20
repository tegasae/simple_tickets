"""Check batched ticket reads through SQLite and FastAPI."""

from collections import Counter
from contextlib import closing
from itertools import islice
import sqlite3

import pytest

from src.adapters.repositories.ticket_repository import TicketRepositorySQLite
from src.adapters.uow.sqlite_unit_of_work import SQLiteUnitOfWork
from src.domain.client import Client
from src.domain.rbac.permissions import AdminPermission
from src.domain.ticket import Ticket
from test_creation_and_refresh import application
from test_ticket_deletion_permission import admin_headers_with_permission
from utils.db.connect import Connection


@pytest.fixture
def client_tickets(application):
    ids = []
    all_ids = []
    with closing(Connection.create_connection(str(application.database), engine=sqlite3)) as connection:
        with SQLiteUnitOfWork(connection) as uow:
            client_id = uow.users.get(user_id=application.user_id).client_id
            other_id = uow.clients.save(
                Client.create(name="Other test client", created_by_admin_id=application.admin_id),
            ).client_id
            for number, owner in enumerate((client_id, other_id) * 4, start=1):
                ticket = uow.tickets.save(
                    Ticket.create(
                        client_id=owner,
                        admin_id=application.admin_id,
                        text_of_ticket=f"Test ticket {number}",
                        comment=f"Test comment {number}",
                    ),
                )
                all_ids.append(ticket.ticket_id)
                if owner == client_id:
                    ids.append(ticket.ticket_id)
    return client_id, ids, all_ids


@pytest.mark.parametrize("by_client", [True, False], ids=["client", "all"])
def test_ticket_iterators_read_histories_in_batches(application, client_tickets, by_client):
    client_id, ids, all_ids = client_tickets
    expected_ids = ids if by_client else all_ids
    comment_numbers = range(1, 9, 2) if by_client else range(1, 9)
    statements = []
    with closing(Connection.create_connection(str(application.database), engine=sqlite3)) as connection:
        connection.connect.set_trace_callback(statements.append)
        with SQLiteUnitOfWork(connection) as uow:
            if by_client:
                tickets = uow.tickets.iter_by_client_id(client_id=client_id, batch_size=2)
            else:
                tickets = uow.tickets.iter_get_all(batch_size=2)
            results = list(islice(tickets, 2))
            assert sum(sql.lstrip().upper().startswith("SELECT") for sql in statements) == 3
            results.extend(tickets)

    assert [ticket.ticket_id for ticket in results] == expected_ids
    assert [ticket.comments[0].comment.value for ticket in results] == [
        f"Test comment {number}" for number in comment_numbers
    ]
    assert all(len(ticket.statuses) == 1 for ticket in results)
    selects = Counter()
    for statement in statements:
        sql = " ".join(statement.lower().split())
        if sql.startswith("select "):
            for table in ("tickets", "ticket_status_records", "ticket_comments"):
                if f" from {table} " in sql:
                    selects[table] += 1

    batch_count = (len(expected_ids) + 1) // 2
    assert selects == {table: batch_count for table in ("tickets", "ticket_status_records", "ticket_comments")}


def test_ticket_iterators_validate_batch_size_before_querying():
    with closing(Connection.create_connection(":memory:", engine=sqlite3)) as connection:
        repository = TicketRepositorySQLite(connection)
        for batch_size in (0, -1):
            with pytest.raises(ValueError, match="batch_size must be positive"):
                list(repository.iter_get_all(batch_size=batch_size))
            with pytest.raises(ValueError, match="batch_size must be positive"):
                list(repository.iter_by_client_id(client_id=1, batch_size=batch_size))


def test_client_page_filters_tickets_and_continues_from_cursor(application, client_tickets):
    client_id, ids, _ = client_tickets
    path = f"/admin/tickets/by-client/{client_id}"
    headers = application.admin_headers
    full = application.api.get(path, headers=headers)
    assert full.status_code == 200, full.text
    assert [ticket["ticket_id"] for ticket in full.json()] == ids

    first = application.api.get(f"{path}/page", params={"limit": 2}, headers=headers)
    assert first.status_code == 200, first.text
    assert first.json() == {"items": full.json()[:2], "next_after_ticket_id": ids[1]}

    second = application.api.get(
        f"{path}/page",
        params={"limit": 2, "after_ticket_id": first.json()["next_after_ticket_id"]},
        headers=headers,
    )
    assert second.status_code == 200, second.text
    assert second.json() == {"items": full.json()[2:], "next_after_ticket_id": None}

    empty = application.api.get(
        f"{path}/page", params={"after_ticket_id": ids[-1]}, headers=headers,
    )
    assert empty.status_code == 200, empty.text
    assert empty.json() == {"items": [], "next_after_ticket_id": None}


def test_client_page_requires_ticket_view_and_valid_parameters(application):
    path = "/admin/tickets/by-client/1/page"
    assert application.api.get(path).status_code == 401

    headers = admin_headers_with_permission(application, AdminPermission.TICKET_AT_WORK.value)
    assert application.api.get(path, headers=headers).status_code == 403

    for client_id in (0, 2**63):
        response = application.api.get(
            f"/admin/tickets/by-client/{client_id}/page", headers=application.admin_headers,
        )
        assert response.status_code == 422, response.text

    response = application.api.get(path, params={"limit": 0}, headers=application.admin_headers)
    assert response.status_code == 422, response.text
