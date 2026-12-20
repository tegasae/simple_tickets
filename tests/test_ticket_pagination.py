"""Exercise cursor pagination through the admin API on temporary SQLite."""

from contextlib import closing
import sqlite3

from src.adapters.uow.sqlite_unit_of_work import SQLiteUnitOfWork
from src.domain.rbac.permissions import AdminPermission
from src.domain.ticket import Ticket
from test_creation_and_refresh import application
from test_ticket_deletion_permission import admin_headers_with_permission
from utils.db.connect import Connection


def test_ticket_pages_preserve_the_list_order_and_load_only_page_histories(application, monkeypatch):
    api = application.api
    headers = application.admin_headers
    user = api.get(f"/admin/users/{application.user_id}", headers=headers)
    assert user.status_code == 200, user.text
    for ticket_number in range(1, 5):
        created = api.post(
            "/admin/tickets/",
            headers=headers,
            json={
                "client_id": user.json()["client_id"],
                "user_id": application.user_id,
                "contact_user_id": application.user_id,
                "text_of_ticket": f"Test ticket {ticket_number}",
                "comment": f"Test comment {ticket_number}",
            },
        )
        assert created.status_code == 201, created.text

    listing = api.get("/admin/tickets/", headers=headers)
    assert listing.status_code == 200, listing.text
    tickets = listing.json()
    first_page_ids = [ticket["ticket_id"] for ticket in tickets[:2]]
    assert all(ticket["comments"] and len(ticket["statuses"]) > 1 for ticket in tickets)

    statements = []
    create_connection = Connection.create_connection

    def connect_with_trace(cls, *args, **kwargs):
        connection = create_connection(*args, **kwargs)
        connection.connect.set_trace_callback(statements.append)
        return connection

    monkeypatch.setattr(Connection, "create_connection", classmethod(connect_with_trace))
    first = api.get("/admin/tickets/page", params={"limit": 2}, headers=headers)
    assert first.status_code == 200, first.text
    assert first.json() == {"items": tickets[:2], "next_after_ticket_id": first_page_ids[-1]}

    selects = [
        " ".join(sql.lower().split())
        for sql in statements
        if sql.lstrip().upper().startswith("SELECT")
    ]
    ticket_queries = [sql for sql in selects if " from tickets " in sql]
    assert len(ticket_queries) == 1
    assert " limit 3" in ticket_queries[0]
    expected_ids = ", ".join(map(str, first_page_ids))
    for table in ("ticket_status_records", "ticket_comments"):
        queries = [sql for sql in selects if f" from {table} " in sql]
        assert len(queries) == 1
        assert f"where ticket_id in ({expected_ids})" in queries[0]

    second = api.get(
        "/admin/tickets/page",
        params={"limit": 2, "after_ticket_id": first.json()["next_after_ticket_id"]},
        headers=headers,
    )
    assert second.status_code == 200, second.text
    assert second.json() == {"items": tickets[2:], "next_after_ticket_id": None}

    empty = api.get(
        "/admin/tickets/page", params={"after_ticket_id": tickets[-1]["ticket_id"]}, headers=headers,
    )
    assert empty.status_code == 200, empty.text
    assert empty.json() == {"items": [], "next_after_ticket_id": None}


def test_ticket_page_size_is_bounded_with_300_tickets(application):
    with closing(Connection.create_connection(str(application.database), engine=sqlite3)) as connection:
        with SQLiteUnitOfWork(connection) as uow:
            client_id = uow.users.get(user_id=application.user_id).client_id
            for ticket_number in range(1, 301):
                uow.tickets.save(
                    Ticket.create(
                        client_id=client_id,
                        admin_id=application.admin_id,
                        text_of_ticket=f"Test ticket {ticket_number}",
                    ),
                )

    response = application.api.get("/admin/tickets/page", headers=application.admin_headers)
    assert response.status_code == 200, response.text
    page = response.json()
    assert len(page["items"]) == 30
    assert page["next_after_ticket_id"] == page["items"][-1]["ticket_id"]


def test_ticket_page_validates_cursor_and_limit(application):
    for params in (
        {"after_ticket_id": -1},
        {"after_ticket_id": 2**63},
        {"limit": 0},
        {"limit": 101},
    ):
        response = application.api.get("/admin/tickets/page", params=params, headers=application.admin_headers)
        assert response.status_code == 422, response.text


def test_ticket_page_requires_ticket_view(application):
    unauthorized = application.api.get("/admin/tickets/page")
    assert unauthorized.status_code == 401, unauthorized.text

    headers = admin_headers_with_permission(application, AdminPermission.TICKET_AT_WORK.value)
    forbidden = application.api.get("/admin/tickets/page", headers=headers)
    assert forbidden.status_code == 403, forbidden.text
