"""Frontend checks against FastAPI and a disposable SQLite database.

Explicit BACKEND_ROOT and BACKEND_SHA select a verified main snapshot before any backend import.
Use `--serve` for I1/I2, `--serve-i3` for workflow, `--serve-i4` for administration,
or `--serve-ux` for the linked names, recommendation and client employee scenarios.
The loopback fixture writes temporary login details to its private fixture directory.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import secrets
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Barrier
import unittest
from unittest.mock import patch


FRONTEND = Path(__file__).resolve().parents[1]
REPO = None
SCHEMA = None
BACKEND_SHA = None


@dataclass(frozen=True)
class References:
    client: int
    other_client: int
    requester: int
    contact: int
    other_contact: int
    department: int
    archived_department: int


@dataclass(frozen=True)
class Fixture:
    app: object
    directory: Path
    accounts: dict = field(repr=False)
    ticket_ids: tuple[int, ...]
    references: References
    workflow: dict | None
    management: dict | None
    ux: dict | None


def seed_profiles(uow, profiles, accounts, actor_ids):
    from src.domain.employee import Admin
    from src.domain.rbac.role_new import Role

    for profile, (name, permissions, department_id) in profiles.items():
        role = uow.roles_admin.save(Role.create(name=name, permissions=permissions)) if permissions else None
        login = {"username": "qa" + secrets.token_hex(6), "password": "Aa1!" + secrets.token_hex(12)}
        actor = Admin.create(
            first_name=name, login=login["username"], password=login["password"], department_id=department_id,
        )
        if role is not None:
            actor.grant_role(role.role_id)
        actor_ids[profile] = uow.admins.save(actor).employee_id
        accounts[profile] = login


def seed_workflow(uow, references, accounts, actor_ids):
    from src.domain.department import Department
    from src.domain.employee import Admin
    from src.domain.rbac.permissions import AdminPermission as Permission
    from src.domain.ticket import Ticket

    department = references.department
    other_department = uow.departments.save(Department.create(name="Внешний тестовый отдел")).department_id
    view = Permission.TICKET_VIEW
    work = Permission.TICKET_AT_WORK
    remote = Permission.TICKET_AT_WORK_REMOTE
    # Deliberately separate employee IDs from account IDs in workflow scenarios.
    uow.admins.save(Admin.create(first_name="Синтетическая запись без аккаунта", enable_account=False,
                                department_id=department))
    seed_profiles(uow, {
        "dispatcher": ("Диспетчер И3", {
            view, Permission.TICKET_ACCEPTED, Permission.TICKET_CANCELLED, Permission.TICKET_OPERATION,
            Permission.TICKET_ASSIGN_EXECUTOR, Permission.ADMIN_VIEW, Permission.DEPARTMENT_VIEW,
        }, department),
        "assigner": ("Назначающий Инженер", {
            view, work, remote, Permission.TICKET_ASSIGN_EXECUTOR, Permission.ADMIN_VIEW,
            Permission.DEPARTMENT_VIEW,
        }, department),
        "remote_dispatcher": ("Диспетчер Линии", {
            view, remote, Permission.TICKET_ASSIGN_EXECUTOR, Permission.ADMIN_VIEW, Permission.DEPARTMENT_VIEW,
        }, department),
        "remote_only_catalog": ("Оператор без назначения", {
            view, remote, Permission.ADMIN_VIEW, Permission.DEPARTMENT_VIEW,
        }, department),
        "worker": ("Исполнитель И3", {view, work}, department),
        "peer_worker": ("Сменщик И3", {view, work}, department),
        "hotline": ("Оператор Линии", {view, remote}, department),
        "peer_hotline": ("Сменщик Линии", {view, remote}, department),
        "outside_hotline": ("Внешний Оператор", {view, remote}, other_department),
        "reviewer": ("Проверяющий И3", {view, Permission.TICKET_EXECUTED}, department),
        "recorder": ("Регистратор Работ", {view, Permission.TICKET_AT_WORK_RETROSPECTIVE}, department),
    }, accounts, actor_ids)
    disabled = Admin.create(first_name="Отключённый Исполнитель", enabled=False, enable_account=False,
                            department_id=department)
    actor_ids["disabled_worker"] = uow.admins.save(disabled).employee_id

    scenarios = {
        "ordinary_current": ("Обычное назначение текущего сотрудника", True, True, None),
        "ordinary_other": ("Обычное назначение другого сотрудника", True, False, None),
        "ordinary_stale": ("Исполнитель изменился перед назначением", True, True, None),
        "ordinary_errors": ("Отказ и сеть при назначении", True, True, None),
        "ordinary_lost": ("Потерянный ответ обычного назначения", True, False, None),
        "ordinary_ticket_changed": ("Другой сотрудник изменил заявку", True, False, None),
        "ordinary_denied": ("Текущий сотрудник недопустим", True, True, None),
        "lifecycle": ("И3 Жизненный цикл", False, False, None),
        "reject": ("И3 Отклонение", False, False, None),
        "defer": ("И3 Отложенная заявка", True, False, None),
        "hotline": ("И3 Горячая линия", True, True, None),
        "hotline_race": ("И3 Два оператора", True, True, None),
        "hotline_assigned": ("И3 Назначенная заявка линии", True, True, "hotline"),
        "hotline_no_department": ("И3 Линия без отдела", True, True, None),
        "hotline_closed": ("И3 Закрытая заявка линии", False, True, None),
        "not_recommended": ("И3 Без рекомендации", True, False, None),
        "retrospective": ("И3 Учёт длительности", True, False, "worker"),
        "retrospective_interval": ("И3 Учёт интервала", True, False, "worker"),
        "unknown_unchanged": ("И3 Неопределённый перенос", True, False, None),
        "executor_labels": ("И3 Текущий и последний исполнитель", True, False, "worker"),
    }
    for case, recommended in (("a1", False), ("a2", True), ("a3", False), ("a4", True)):
        for target in ("self", "other"):
            scenarios[f"matrix_{case}_{target}"] = (f"Матрица {case} {target}", True, recommended, None)
    scenarios["matrix_a4_then_hotline"] = ("Назначить и отдельно начать на линии", True, True, None)
    scenarios["remote_only_ordinary"] = ("Нет права обычного назначения", True, True, None)
    scenarios["hotline_other_assigned"] = ("Линия не забирает чужую заявку", True, True, "worker")
    for state in ("assigned", "ready_for_review"):
        for recommended in (False, True):
            for target in ("self", "other"):
                scenarios[f"reassign_{state}_{int(recommended)}_{target}"] = (
                    f"Переназначение {state} {recommended} {target}", True, recommended, "worker")
    for state in ("deferred", "paused", "at_work_other", "at_work_current", "closed"):
        for target in ("self", "other"):
            scenarios[f"state_{state}_{target}"] = (
                f"Общие ограничения {state} {target}", True, False,
                "dispatcher" if state == "at_work_current" else "worker" if state in ("paused", "at_work_other") else None)
    tickets = {}
    dispatcher = actor_ids["dispatcher"]
    for scenario, (title, accepted, recommended, executor) in scenarios.items():
        ticket = Ticket.create(
            client_id=references.client,
            admin_id=dispatcher,
            text_of_ticket=title,
            department_id=0 if scenario == "hotline_no_department" else department,
            remote_work_recommended=recommended,
        )
        if accepted:
            ticket.accept(actor_employee_id=dispatcher)
        if executor:
            ticket.assign(actor_employee_id=dispatcher, executor_id=actor_ids[executor])
        if scenario.startswith("reassign_ready_for_review"):
            ticket.start_work(actor_employee_id=actor_ids["worker"], work_is_remote=False)
            ticket.submit_for_review(actor_employee_id=actor_ids["worker"])
        if scenario.startswith("state_paused") or scenario.startswith("state_at_work"):
            ticket.start_work(actor_employee_id=actor_ids[executor], work_is_remote=False)
        if scenario.startswith("state_paused"):
            ticket.pause_work(actor_employee_id=actor_ids[executor])
        if scenario.startswith("state_deferred"):
            ticket.defer(actor_employee_id=dispatcher, comment="Синтетическое отложение")
        if scenario.startswith("state_closed"):
            ticket.cancel(actor_employee_id=dispatcher, comment="Синтетическая закрытая заявка")
        if scenario == "hotline_closed":
            ticket.reject(actor_employee_id=dispatcher, comment="Синтетическое отклонение заявки линии")
        tickets[scenario] = {"id": uow.tickets.save(ticket).ticket_id, "title": title}
    return {"actors": actor_ids, "tickets": tickets}


def seed_management(uow, references, accounts, actor_ids):
    from src.domain.employee import Admin
    from src.domain.rbac.permissions import AdminPermission as Permission, UserPermission
    from src.domain.rbac.role_new import Role
    from src.domain.ticket import Ticket
    from src.domain.ticket_user import TicketUser

    view = {
        Permission.TICKET_VIEW, Permission.CLIENT_VIEW, Permission.USER_VIEW,
        Permission.ADMIN_VIEW, Permission.DEPARTMENT_VIEW,
    }
    seed_profiles(uow, {
        "catalog_reader": ("Читатель И4", view, 0),
        "client_create": ("Регистрация клиента И4", {Permission.CLIENT_CREATE}, 0),
        "client_decide": ("Решение по клиенту И4", {Permission.CLIENT_DECISION}, 0),
        "catalog_operator": ("Администратор И4", view | {
            Permission.CLIENT_CREATE, Permission.CLIENT_OPERATION, Permission.CLIENT_DECISION,
            Permission.USER_OPERATION, Permission.ADMIN_OPERATION, Permission.DEPARTMENT_OPERATION,
            Permission.ROLE_ASSIGN, Permission.ROLE_USER_ASSIGN,
        }, references.department),
        "admin_role_operator": ("Роли сотрудников И4", {Permission.ADMIN_VIEW, Permission.ROLE_ASSIGN}, 0),
        "user_role_operator": ("Роли пользователей И4", {Permission.USER_VIEW, Permission.ROLE_USER_ASSIGN}, 0),
        "cancel_operator": ("Оператор отмены И4", {Permission.TICKET_VIEW, Permission.TICKET_CANCELLED},
                            references.department),
        "delete_operator": ("Оператор удаления И4", {Permission.TICKET_VIEW, Permission.TICKET_DELETE}, 0),
    }, accounts, actor_ids)
    account_subject = Admin.create(first_name="Сотрудник без аккаунта И4")
    actor_ids["account_subject"] = uow.admins.save(account_subject).employee_id

    admin_role = uow.roles_admin.save(Role.create("Чтение клиентов И4", {Permission.CLIENT_VIEW}))
    user_role = uow.roles_user.save(Role.create("Просмотр заявок И4", {UserPermission.TICKET_VIEW}))
    system_role = uow.roles_admin.save(Role.create(
        "Системная роль И4", {Permission.TICKET_OPERATION}, is_system_role=True,
    ))
    admin = uow.admins.get(actor_ids["catalog_reader"])
    assigned_role = next(iter(admin.role_ids()))
    user = uow.users.get(references.other_contact)
    user.grant_role(user_role.role_id)
    uow.users.save(user)

    cases = {
        "cancel": ("И4 Отмена связанной заявки", True),
        "delete_linked": ("И4 Удаление связанной заявки", True),
        "cancel_at_work": ("И4 Текущий исполнитель", False),
    }
    tickets = {}
    actor = actor_ids["catalog_operator"]
    for case, (title, linked) in cases.items():
        fields = {
            "client_id": references.client,
            "admin_id": actor,
            "text_of_ticket": title,
            "department_id": references.department,
            "comment": "Синтетическая история Admin И4",
        }
        if linked:
            request = TicketUser.create(
                client_id=references.client,
                user_id=references.requester,
                contact_user_id=references.contact,
                text_of_ticket=title,
                comment="Синтетическая история User И4",
            )
            request.mark_in_work(actor_employee_id=actor)
            request = uow.user_tickets.save(request)
            ticket = Ticket.create_from_request_user(
                **fields, user_id=references.requester, user_ticket_id=request.ticket_user_id,
                contact_user_id=references.contact,
            )
        else:
            ticket = Ticket.create(**fields)
        ticket.accept(actor_employee_id=actor)
        if case == "cancel_at_work":
            worker = actor_ids["cancel_operator"]
            ticket.assign(actor_employee_id=actor, executor_id=worker)
            ticket.start_work(actor_employee_id=worker, work_is_remote=False)
        ticket = uow.tickets.save(ticket)
        tickets[case] = {"id": ticket.ticket_id, "title": title, "user_ticket_id": ticket.user_ticket_id}
    return {
        "actors": actor_ids, "tickets": tickets,
        "roles": {"optional_admin": admin_role.role_id, "assigned_admin": assigned_role,
                  "assigned_user": user_role.role_id, "system_admin": system_role.role_id},
        "references": {"client": references.client, "user": references.requester,
                       "user_roles": references.other_contact, "department": references.department},
    }


def seed_ux(uow, refs, accounts, actor_ids):
    from src.domain.rbac.permissions import AdminPermission as Permission
    from src.domain.ticket import Ticket
    from src.domain.ticket_user import TicketUser

    seed_profiles(uow, {
        "ux_manager": ("Синтетический Исполнитель", {
            Permission.TICKET_VIEW, Permission.TICKET_OPERATION, Permission.TICKET_AT_WORK_REMOTE,
            Permission.TICKET_SET_REMOTE_RECOMMENDATION,
            Permission.CLIENT_VIEW, Permission.CLIENT_OPERATION, Permission.USER_VIEW, Permission.USER_OPERATION,
            Permission.ADMIN_VIEW, Permission.DEPARTMENT_VIEW, Permission.ROLE_ASSIGN, Permission.ROLE_USER_ASSIGN,
        }, refs.department),
        "ux_viewer": ("Синтетический Наблюдатель", {
            Permission.TICKET_VIEW, Permission.CLIENT_VIEW, Permission.USER_VIEW,
            Permission.ADMIN_VIEW, Permission.DEPARTMENT_VIEW,
        }, 0),
        "ux_write_only": ("Синтетический Регистратор", {Permission.CLIENT_VIEW, Permission.USER_OPERATION}, 0),
    }, accounts, actor_ids)

    title = "Проверка связи с заявителем"
    manager = actor_ids["ux_manager"]
    linked = TicketUser.create(client_id=refs.client, user_id=refs.requester, contact_user_id=refs.contact,
                               text_of_ticket=title)
    linked.mark_in_work(actor_employee_id=manager)
    request = uow.user_tickets.save(linked)
    ticket = Ticket.create_from_request_user(
        client_id=refs.client, admin_id=manager, user_id=refs.requester, user_ticket_id=request.ticket_user_id,
        contact_user_id=refs.contact, department_id=refs.department, text_of_ticket=title,
        description="Синтетическая заявка для проверки имён и связанных карточек",
        comment="Синтетическая заметка исполнителя",
    )
    ticket.accept(actor_employee_id=manager)
    ticket.assign(actor_employee_id=actor_ids["reader"], executor_id=manager)
    ticket_id = uow.tickets.save(ticket).ticket_id
    return {
        "references": asdict(refs), "actors": actor_ids, "ticket": {"id": ticket_id, "title": title},
    }


def seed_database(database, *, workflow=False, management=False, ux=False, nav=False):
    from src.adapters.uow.sqlite_unit_of_work import SQLiteUnitOfWork
    from src.domain.client import Client
    from src.domain.department import Department
    from src.domain.employee import User
    from src.domain.rbac.permissions import AdminPermission
    from src.domain.ticket import Ticket
    from src.domain.ticket_user import TicketUser
    from utils.db.connect import Connection

    with closing(sqlite3.connect(database)) as connection:
        connection.executescript(SCHEMA.read_text(encoding="utf-8"))

    accounts = {}
    with closing(Connection.create_connection(str(database), engine=sqlite3)) as connection:
        with SQLiteUnitOfWork(connection) as uow:
            profiles = {
                "reader": ("Тестовый Оператор", {AdminPermission.TICKET_VIEW}, 0),
                "restricted": ("Тестовый Автор", {AdminPermission.TICKET_CREATED}, 0),
                "creator": ("Тестовый Регистратор", {AdminPermission.TICKET_CREATED, AdminPermission.CLIENT_VIEW}, 0),
                "writer": ("Тестовый Диспетчер", {
                    AdminPermission.TICKET_VIEW,
                    AdminPermission.TICKET_OPERATION,
                    AdminPermission.CLIENT_VIEW,
                    AdminPermission.USER_VIEW,
                    AdminPermission.DEPARTMENT_VIEW,
                }, 0),
                "recommender": ("Тестовый Рекомендатель", {
                    AdminPermission.TICKET_VIEW,
                    AdminPermission.TICKET_SET_REMOTE_RECOMMENDATION,
                }, 0),
            }
            actor_ids = {}
            seed_profiles(uow, profiles, accounts, actor_ids)

            reader_id = actor_ids["reader"]
            client = uow.clients.save(Client.create(name="Тестовый клиент", created_by_admin_id=reader_id))
            other_client = uow.clients.save(Client.create(name="Резервный клиент", created_by_admin_id=reader_id))
            requester = uow.users.save(User.create(first_name="Анна", last_name="Заявитель", client_id=client.client_id))
            contact = uow.users.save(User.create(first_name="Борис", last_name="Контакт", client_id=client.client_id))
            other_contact = uow.users.save(User.create(first_name="Галина", last_name="Контакт", client_id=other_client.client_id))
            department = uow.departments.save(Department.create(name="Тестовый отдел"))
            archived = uow.departments.save(Department.create(name="Архивный отдел", enabled=False))
            references = References(
                client.client_id, other_client.client_id, requester.employee_id, contact.employee_id,
                other_contact.employee_id, department.department_id, archived.department_id,
            )
            ticket_ids = []
            samples = (
                ("Проверка печати", "accepted"),
                ("Очередь поддержки", "created"),
                ("Проверка архива", "rejected"),
            )
            for subject, status in samples:
                ticket_fields = {
                    "client_id": references.client,
                    "admin_id": reader_id,
                    "text_of_ticket": subject,
                    "description": "Синтетическая заявка для тестового стенда",
                    "comment": "Синтетический комментарий",
                }
                if status == "created":
                    request = uow.user_tickets.save(TicketUser.create(
                        client_id=references.client,
                        user_id=references.requester,
                        contact_user_id=references.contact,
                        text_of_ticket=subject,
                    ))
                    ticket = Ticket.create_from_request_user(
                        **ticket_fields,
                        user_id=references.requester,
                        user_ticket_id=request.ticket_user_id,
                        contact_user_id=references.contact,
                        department_id=references.department,
                    )
                else:
                    ticket = Ticket.create(**ticket_fields)
                if status == "accepted":
                    ticket.accept(actor_employee_id=reader_id)
                if status == "rejected":
                    ticket.reject(actor_employee_id=reader_id, comment="Синтетическая причина")
                ticket_ids.append(uow.tickets.save(ticket).ticket_id)
            workflow_data = seed_workflow(uow, references, accounts, actor_ids) if workflow else None
            management_data = seed_management(uow, references, accounts, actor_ids) if management else None
            ux_data = seed_ux(uow, references, accounts, actor_ids) if ux else None
            if nav:
                seed_profiles(uow, {
                    "nav_operator": ("Навигация Все права", set(AdminPermission), references.department),
                    "nav_other": ("Навигация Другой сотрудник", set(AdminPermission), references.department),
                    "nav_reader": ("Навигация Читатель", {AdminPermission.TICKET_VIEW, AdminPermission.CLIENT_VIEW,
                        AdminPermission.USER_VIEW, AdminPermission.ADMIN_VIEW, AdminPermission.DEPARTMENT_VIEW}, references.department),
                    "nav_ticket_create": ("Навигация Только заявка", {AdminPermission.TICKET_CREATED, AdminPermission.CLIENT_VIEW}, references.department),
                    "nav_client_create": ("Навигация Только клиент", {AdminPermission.CLIENT_CREATE}, references.department),
                    "nav_user_create": ("Навигация Только пользователь клиента", {AdminPermission.USER_OPERATION}, references.department),
                    "nav_admin_create": ("Навигация Только сотрудник", {AdminPermission.ADMIN_OPERATION}, references.department),
                    "nav_department_create": ("Навигация Только отдел", {AdminPermission.DEPARTMENT_OPERATION}, references.department),
                    "nav_none": ("Навигация Без прав", set(), references.department),
                }, accounts, actor_ids)
                for number in range(40):
                    row = Ticket.create(client_id=references.client, admin_id=actor_ids["nav_operator"],
                        text_of_ticket=f"Навигация синтетическая заявка {number + 1:02d}", department_id=references.department)
                    row.accept(actor_employee_id=actor_ids["nav_operator"])
                    uow.tickets.save(row)

    return accounts, tuple(ticket_ids), references, workflow_data, management_data, ux_data


@contextmanager
def isolated_application(*, workflow=False, management=False, ux=False, nav=False):
    if REPO is None or BACKEND_SHA is None:
        raise RuntimeError("A verified main snapshot must be selected before creating the fixture")
    # Change cwd before importing Settings so the checkout's .env is never read.
    with TemporaryDirectory(prefix=".qa-contract-", dir=FRONTEND) as temporary:
        directory = Path(temporary)
        database = directory / "test.sqlite3"
        accounts, ticket_ids, references, workflow_data, management_data, ux_data = seed_database(
            database, workflow=workflow, management=management, ux=ux, nav=nav,
        )
        previous_directory = Path.cwd()
        with patch.dict(os.environ, {"DATABASE_URL": str(database), "SECRET_KEY": secrets.token_hex(32)}):
            try:
                os.chdir(directory)
                from src.web.main import create_app
                import src.web.main as backend_module
                if not Path(backend_module.__file__).resolve().is_relative_to(REPO):
                    raise RuntimeError("Backend import did not come from the verified main snapshot")

                application = create_app()
                if application.state.settings.DATABASE_URL != str(database):
                    raise RuntimeError("FastAPI did not select the disposable database")
                yield Fixture(application, directory, accounts, ticket_ids, references, workflow_data, management_data, ux_data)
            finally:
                os.chdir(previous_directory)


class ContractCase(unittest.TestCase):
    def login(self, profile):
        response = self.api.post("/auth/admin/login", data=self.fixture.accounts[profile])
        self.assertEqual(response.status_code, 200, "Admin form login failed")
        tokens = response.json()
        self.assertEqual(tokens["token_type"], "bearer")
        self.assertGreater(tokens["expires_in"], 0)
        self.assertTrue(all(isinstance(tokens.get(key), str) and tokens[key] for key in ("access_token", "refresh_token")))
        return tokens

    @staticmethod
    def bearer(tokens):
        return {"Authorization": "Bearer " + tokens["access_token"]}


class BackendContract(ContractCase):
    @classmethod
    def setUpClass(cls):
        from fastapi.testclient import TestClient

        cls.fixture = cls.enterClassContext(isolated_application())
        cls.api = cls.enterClassContext(TestClient(cls.fixture.app, raise_server_exceptions=False))
    def test_health_and_form_login_contract(self):
        self.assertEqual(self.api.get("/health").json(), {"status": "ok"})
        wrong_content_type = self.api.post("/auth/admin/login", json=self.fixture.accounts["reader"])
        self.assertEqual(wrong_content_type.status_code, 422)
        self.login("reader")

    def test_refresh_rotation_and_logout_revocation(self):
        tokens = self.login("reader")
        old_refresh = {"refresh_token": tokens["refresh_token"]}
        refreshed = self.api.post("/auth/admin/refresh", json=old_refresh)
        self.assertEqual(refreshed.status_code, 200)
        new_tokens = refreshed.json()
        new_refresh = {"refresh_token": new_tokens["refresh_token"]}
        self.assertTrue(new_refresh != old_refresh, "Refresh did not rotate")
        self.assertEqual(self.api.post("/auth/admin/refresh", json=old_refresh).status_code, 401)
        self.assertEqual(self.api.get("/admin/admins/permissions", headers=self.bearer(new_tokens)).status_code, 200)
        self.assertEqual(self.api.post("/auth/admin/logout", json=new_refresh).status_code, 200)
        self.assertEqual(self.api.post("/auth/admin/refresh", json=new_refresh).status_code, 401)

    def test_permissions_and_read_denial(self):
        ticket_id = self.fixture.ticket_ids[0]
        reader = self.bearer(self.login("reader"))
        restricted = self.bearer(self.login("restricted"))
        for headers, expected in ((reader, "ticket.view"), (restricted, "ticket.created")):
            response = self.api.get("/admin/admins/permissions", headers=headers)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json(), {"permissions": [expected]})
        for path in ("/admin/tickets/", "/admin/tickets/open", "/admin/tickets/closed", f"/admin/tickets/{ticket_id}"):
            self.assertEqual(self.api.get(path).status_code, 401, path)
            self.assertEqual(self.api.get(path, headers=restricted).status_code, 403, path)

    def test_ticket_read_history_order_and_missing_detail(self):
        headers = self.bearer(self.login("reader"))
        ticket_ids = self.fixture.ticket_ids
        self.assertEqual(ticket_ids, tuple(sorted(ticket_ids)))
        for path, expected in (
            ("/admin/tickets/", ticket_ids),
            ("/admin/tickets/open", ticket_ids[:2]),
            ("/admin/tickets/closed", ticket_ids[2:]),
        ):
            response = self.api.get(path, headers=headers)
            self.assertEqual(response.status_code, 200, path)
            self.assertEqual(tuple(ticket["ticket_id"] for ticket in response.json()), expected)

        detail = self.api.get(f"/admin/tickets/{ticket_ids[0]}", headers=headers)
        self.assertEqual(detail.status_code, 200)
        ticket = detail.json()
        self.assertEqual(ticket["ticket_id"], ticket_ids[0])
        self.assertNotIn("current_status", ticket)
        self.assertNotIn("version", ticket)
        self.assertEqual([record["status"] for record in ticket["statuses"]], ["created", "accepted"])
        timestamps = [datetime.fromisoformat(record["date_created"]) for record in ticket["statuses"]]
        self.assertTrue(all(value.utcoffset() is not None for value in timestamps))
        self.assertEqual(timestamps, sorted(timestamps))
        self.assertEqual([record["comment"] for record in ticket["comments"]], ["Синтетический комментарий"])
        self.assertEqual(self.api.get(f"/admin/tickets/{max(ticket_ids) + 1}", headers=headers).status_code, 404)


class BackendWriteContract(ContractCase):
    def setUp(self):
        from fastapi.testclient import TestClient

        self.fixture = self.enterContext(isolated_application())
        self.api = self.enterContext(TestClient(self.fixture.app, raise_server_exceptions=False))

    def test_reader_cannot_create_edit_or_add_comments(self):
        headers = self.bearer(self.login("reader"))
        ticket = f"/admin/tickets/{self.fixture.ticket_ids[0]}"
        create = self.api.post("/admin/tickets/", headers=headers, json={
            "client_id": self.fixture.references.client, "text_of_ticket": "Недоступная новая заявка",
        })
        self.assertEqual(create.status_code, 403)
        edit = self.api.patch(f"{ticket}/description", headers=headers, json={"description": "Недоступное изменение"})
        self.assertEqual(edit.status_code, 403)
        comment = self.api.post(f"{ticket}/comments", headers=headers, json={"comment": "Недоступный комментарий"})
        self.assertEqual(comment.status_code, 403)

    def test_author_without_view_can_create_and_safely_repeat_creation(self):
        creator = self.bearer(self.login("creator"))
        reader = self.bearer(self.login("reader"))
        permissions = self.api.get("/admin/admins/permissions", headers=creator)
        self.assertEqual(permissions.status_code, 200)
        self.assertEqual(set(permissions.json()["permissions"]), {"ticket.created", "client.view"})
        self.assertEqual(self.api.get("/admin/clients/", headers=creator).status_code, 200)
        self.assertEqual(self.api.get("/admin/tickets/", headers=creator).status_code, 403)

        body = {"client_id": self.fixture.references.client, "text_of_ticket": "Синтетическая новая заявка"}
        headers = {**creator, "Idempotency-Key": secrets.token_hex(16)}
        created = self.api.post("/admin/tickets/", json=body, headers=headers)
        self.assertEqual(created.status_code, 201)
        ticket = created.json()
        self.assertEqual(ticket["statuses"][-1]["status"], "created")
        repeated = self.api.post("/admin/tickets/", json=body, headers=headers)
        self.assertEqual(repeated.status_code, 201)
        self.assertEqual(repeated.json(), ticket)
        conflict = self.api.post("/admin/tickets/", json={**body, "text_of_ticket": "Другая заявка"}, headers=headers)
        self.assertEqual(conflict.status_code, 409)
        path = f"/admin/tickets/{ticket['ticket_id']}"
        self.assertEqual(self.api.get(path, headers=creator).status_code, 403)
        all_tickets = self.api.get("/admin/tickets/", headers=reader)
        self.assertEqual(all_tickets.status_code, 200)
        self.assertEqual([item["ticket_id"] for item in all_tickets.json()], [*self.fixture.ticket_ids, ticket["ticket_id"]])

    def test_scoped_catalogs_and_linked_ticket(self):
        headers = self.bearer(self.login("writer"))
        refs = self.fixture.references
        ticket = self.api.get(f"/admin/tickets/{self.fixture.ticket_ids[1]}", headers=headers)
        self.assertEqual(ticket.status_code, 200)
        self.assertEqual((ticket.json()["client_id"], ticket.json()["user_id"], ticket.json()["contact_user_id"]),
                         (refs.client, refs.requester, refs.contact))
        client = self.api.get(f"/admin/clients/{refs.client}", headers=headers)
        self.assertEqual(client.status_code, 200)
        self.assertEqual(client.json()["name"], "Тестовый клиент")
        contact = self.api.get(f"/admin/users/{refs.contact}", headers=headers)
        self.assertEqual(contact.status_code, 200)
        self.assertEqual(contact.json()["client_id"], refs.client)
        for client_id, expected in ((refs.client, {refs.requester, refs.contact}), (refs.other_client, {refs.other_contact})):
            response = self.api.get(f"/admin/users/client/{client_id}", headers=headers)
            self.assertEqual(response.status_code, 200)
            self.assertEqual({user["employee_id"] for user in response.json()}, expected)
        departments = self.api.get("/admin/departments/", headers=headers)
        self.assertEqual(departments.status_code, 200)
        self.assertEqual({row["department_id"]: row["enabled"] for row in departments.json()},
                         {refs.department: True, refs.archived_department: False})

    def test_edits_and_schedule_follow_field_contracts(self):
        headers = self.bearer(self.login("writer"))
        refs = self.fixture.references
        ticket = f"/admin/tickets/{self.fixture.ticket_ids[0]}"
        for endpoint, field, value in (
            ("description", "description", "Изменённое синтетическое описание"),
            ("contact-user", "contact_user_id", refs.contact),
            ("department", "department_id", refs.department),
            ("urgency", "urgency", "urgent"),
        ):
            response = self.api.patch(f"{ticket}/{endpoint}", headers=headers, json={field: value})
            self.assertEqual(response.status_code, 200, endpoint)
            self.assertEqual(response.json()[field], value)
        wrong_client = self.api.patch(f"{ticket}/contact-user", headers=headers, json={"contact_user_id": refs.other_contact})
        self.assertEqual(wrong_client.status_code, 400)
        archived = self.api.patch(f"{ticket}/department", headers=headers, json={"department_id": refs.archived_department})
        self.assertEqual(archived.status_code, 400)
        for endpoint, field in (("contact-user", "contact_user_id"), ("department", "department_id")):
            cleared = self.api.patch(f"{ticket}/{endpoint}", headers=headers, json={field: 0})
            self.assertEqual(cleared.status_code, 200)
            self.assertEqual(cleared.json()[field], 0)

        planned = (datetime.now(timezone(timedelta(hours=3))) + timedelta(days=2)).replace(microsecond=0)
        invalid = self.api.patch(f"{ticket}/schedule", headers=headers, json={"planned_at": planned.replace(tzinfo=None).isoformat()})
        self.assertEqual(invalid.status_code, 422)
        self.assertEqual(invalid.json()["detail"][0]["loc"], ["body", "planned_at"])
        scheduled = self.api.patch(f"{ticket}/schedule", headers=headers, json={"planned_at": planned.isoformat()})
        self.assertEqual(scheduled.status_code, 200)
        self.assertEqual(datetime.fromisoformat(scheduled.json()["planned_at"]), planned)
        unscheduled = self.api.delete(f"{ticket}/schedule", headers=headers)
        self.assertEqual(unscheduled.status_code, 200)
        self.assertIsNone(unscheduled.json()["planned_at"])
        saved = self.api.get(ticket, headers=headers)
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(saved.json()["urgency"], "urgent")
        self.assertIsNone(saved.json()["planned_at"])

    def test_remote_recommendation_requires_its_own_permission(self):
        ordinary = self.bearer(self.login("writer"))
        allowed = self.bearer(self.login("recommender"))
        ticket = f"/admin/tickets/{self.fixture.ticket_ids[0]}"
        body = {"remote_work_recommended": True}
        create = self.api.post("/admin/tickets/", headers=ordinary, json={
            **body, "client_id": self.fixture.references.client, "text_of_ticket": "Новая заявка с рекомендацией",
        })
        self.assertEqual(create.status_code, 403)
        self.assertEqual(self.api.patch(f"{ticket}/remote-work-recommended", headers=ordinary, json=body).status_code, 403)
        changed = self.api.patch(f"{ticket}/remote-work-recommended", headers=allowed, json=body)
        self.assertEqual(changed.status_code, 200)
        self.assertIs(changed.json()["remote_work_recommended"], True)
        self.assertEqual(self.api.patch(f"{ticket}/description", headers=allowed, json={"description": "Текст"}).status_code, 403)

    def test_comment_replay_is_one_write_and_does_not_replace_fresh_data(self):
        writer = self.bearer(self.login("writer"))
        ticket = f"/admin/tickets/{self.fixture.ticket_ids[0]}"
        comments = f"{ticket}/comments"
        invalid = self.api.post(comments, headers=writer, json={"comment": " "})
        self.assertEqual(invalid.status_code, 422)
        self.assertEqual(invalid.json()["detail"][0]["loc"], ["body", "comment"])
        closed = f"/admin/tickets/{self.fixture.ticket_ids[-1]}/comments"
        self.assertEqual(self.api.post(closed, headers=writer, json={"comment": "Закрытая заявка"}).status_code, 400)

        headers = {**writer, "Idempotency-Key": secrets.token_hex(16)}
        body = {"comment": "Опубликованный синтетический комментарий"}
        created = self.api.post(comments, headers=headers, json=body)
        self.assertEqual(created.status_code, 200)
        description = "Описание изменено после комментария"
        updated = self.api.patch(f"{ticket}/description", headers=writer, json={"description": description})
        self.assertEqual(updated.status_code, 200)
        replay = self.api.post(comments, headers=headers, json=body)
        self.assertEqual(replay.status_code, 200)
        self.assertEqual(replay.json(), created.json())
        current = self.api.get(ticket, headers=writer)
        self.assertEqual(current.status_code, 200)
        self.assertEqual(current.json()["description"], description)
        self.assertEqual([row["comment"] for row in current.json()["comments"]].count(body["comment"]), 1)
        self.assertEqual(self.api.post(comments, headers=headers, json={"comment": "Другое намерение"}).status_code, 409)


class BackendWorkflowContract(ContractCase):
    @classmethod
    def setUpClass(cls):
        from fastapi.testclient import TestClient

        cls.fixture = cls.enterClassContext(isolated_application(workflow=True))
        cls.api = cls.enterClassContext(TestClient(cls.fixture.app, raise_server_exceptions=False))
        cls.actors = cls.fixture.workflow["actors"]
        cls.tickets = cls.fixture.workflow["tickets"]

    def headers(self, profile):
        return self.bearer(self.login(profile))

    def ticket_path(self, scenario):
        return f"/admin/tickets/{self.tickets[scenario]['id']}"

    def transition(self, path, action, headers, data, status=200):
        result = self.api.patch(f"{path}/{action}", headers=headers, json=data)
        self.assertEqual(result.status_code, status, f"{action}: {result.text}")
        return result.json()

    def read_ticket(self, path, headers):
        result = self.api.get(path, headers=headers)
        self.assertEqual(result.status_code, 200)
        return result.json()

    def assert_timeline(self, ticket, statuses):
        records = ticket["statuses"]
        self.assertEqual([item["status"] for item in records], statuses)
        ids = [item["id"] for item in records]
        self.assertEqual(ids, sorted(set(ids)))

    def assert_persisted(self, path, headers, transition_response):
        # SQLite exposes a default false for new non-work records returned as null by PATCH.
        records = [
            {**record, "work_is_remote": False}
            if record["status"] != "at_work" and record["work_is_remote"] is None
            else record
            for record in transition_response["statuses"]
        ]
        self.assertEqual(self.read_ticket(path, headers), {**transition_response, "statuses": records})

    def test_accept_assign_work_and_administrative_review(self):
        path = self.ticket_path("lifecycle")
        dispatcher = self.headers("dispatcher")
        worker = self.headers("worker")
        peer = self.headers("peer_worker")
        reviewer = self.headers("reviewer")
        self.transition(path, "accept", worker, {}, status=403)
        self.transition(path, "execute", reviewer, {}, status=400)
        accepted = self.transition(path, "accept", dispatcher, {})
        self.assert_timeline(accepted, ["created", "accepted"])
        for profile, expected in (("outside_hotline", 400), ("disabled_worker", 400)):
            with self.subTest(executor=profile):
                self.transition(path, "executor", dispatcher, {"executor_id": self.actors[profile]}, status=expected)
        worker_id = self.actors["worker"]
        assigned = self.transition(path, "executor", dispatcher, {"executor_id": worker_id})
        self.assertEqual(assigned["current_executor_id"], worker_id)
        self.assertEqual(assigned["statuses"][-1]["actor_id"], self.actors["dispatcher"])
        self.transition(path, "start-work", peer, {}, status=400)
        working = self.transition(path, "start-work", worker, {"work_is_remote": False})
        self.assertIs(working["statuses"][-1]["work_is_remote"], False)
        self.transition(path, "pause-work", worker, {"comment": "Ожидание проверки"})
        self.transition(path, "resume-work", worker, {"work_is_remote": False})
        submitted = self.transition(path, "finish-work", worker, {"comment": "Работа выполнена"})
        timeline = ["created", "accepted", "assigned", "at_work", "paused", "at_work", "ready_for_review"]
        self.assert_timeline(submitted, timeline)
        self.assertFalse(submitted["is_closed"])
        self.transition(path, "execute", worker, {}, status=403)
        self.assert_persisted(path, reviewer, submitted)
        complete = self.transition(path, "execute", reviewer, {})
        self.assert_timeline(complete, [*timeline, "executed"])
        self.assertTrue(complete["is_closed"])
        self.assertEqual(complete["statuses"][-1]["actor_id"], self.actors["reviewer"])
        self.assert_persisted(path, reviewer, complete)

    def test_ordinary_current_employee_assignment_is_not_hotline_start(self):
        path = self.ticket_path("ordinary_current")
        headers = self.headers("assigner")
        actor_id = self.actors["assigner"]
        with closing(sqlite3.connect(self.fixture.directory / "test.sqlite3")) as database:
            account_id = database.execute("SELECT account_id FROM accounts WHERE login = ?",
                                          (self.fixture.accounts["assigner"]["username"],)).fetchone()[0]
        self.assertNotEqual(account_id, actor_id)
        self.transition(path, "executor", self.headers("reader"), {"executor_id": actor_id}, status=403)
        self.transition(path, "executor", self.headers("remote_only_catalog"), {"executor_id": self.actors["remote_only_catalog"]}, status=403)
        self.transition(path, "executor", headers, {"executor_id": self.actors["outside_hotline"]}, status=400)
        self.transition(path, "executor", headers, {"executor_id": self.actors["disabled_worker"]}, status=400)
        self.transition(path, "executor", headers, {"executor_id": "not-an-id"}, status=422)
        result = self.transition(path, "executor", headers, {"executor_id": actor_id})
        self.assert_timeline(result, ["created", "accepted", "assigned"])
        self.assertEqual(result["current_executor_id"], actor_id)
        self.assertEqual(result["last_executor_id"], actor_id)
        self.assertTrue(result["remote_work_recommended"])
        self.assert_persisted(path, headers, result)
        other = self.transition(self.ticket_path("ordinary_other"), "executor", headers, {"executor_id": self.actors["worker"]})
        self.assertEqual(other["statuses"][-1]["status"], "assigned")
        self.assertEqual(other["current_executor_id"], self.actors["worker"])

    def assert_assignment(self, path, headers, selected, recommended):
        before = self.read_ticket(path, headers)
        result = self.transition(path, "executor", headers, {"executor_id": selected, "comment": "Обычное назначение"})
        self.assertEqual(result["statuses"][:-1], before["statuses"])
        self.assertEqual(len(result["statuses"]), len(before["statuses"]) + 1)
        self.assertEqual(result["statuses"][-1]["status"], "assigned")
        self.assertEqual(result["statuses"][-1]["executor_id"], selected)
        self.assertEqual(result["current_executor_id"], selected)
        self.assertEqual(result["last_executor_id"], selected)
        self.assertEqual(result["remote_work_recommended"], recommended)
        self.assert_persisted(path, headers, result)
        return result

    def test_assignment_matrix_a1_a4_uses_eight_independent_tickets(self):
        for case in ("a1", "a2", "a3", "a4"):
            profile = "dispatcher" if case in ("a1", "a2") else "remote_dispatcher"
            headers = self.headers(profile)
            for target in ("self", "other"):
                with self.subTest(case=case, target=target):
                    path = self.ticket_path(f"matrix_{case}_{target}")
                    selected = self.actors[profile if target == "self" else "worker"]
                    self.assert_assignment(path, headers, selected, case in ("a2", "a4"))
                    if target == "self":
                        self.transition(path, "start-work", headers, {}, status=403)
                        if case in ("a1", "a2"):
                            self.transition(path, "start-remote-work", headers, {}, status=403)

    def test_reassignment_and_common_state_rules_are_identical_for_self_and_colleague(self):
        headers = self.headers("dispatcher")
        for state in ("assigned", "ready_for_review"):
            for recommended in (False, True):
                for target in ("self", "other"):
                    with self.subTest(state=state, recommended=recommended, target=target):
                        selected = self.actors["dispatcher" if target == "self" else "peer_worker"]
                        self.assert_assignment(self.ticket_path(f"reassign_{state}_{int(recommended)}_{target}"),
                                               headers, selected, recommended)
        for state in ("deferred", "paused", "at_work_other", "at_work_current", "closed"):
            for target in ("self", "other"):
                with self.subTest(state=state, target=target):
                    path = self.ticket_path(f"state_{state}_{target}")
                    selected = self.actors["dispatcher" if target == "self" else "peer_worker"]
                    if state in ("closed", "at_work_current"):
                        before = self.read_ticket(path, headers)
                        self.transition(path, "executor", headers, {"executor_id": selected}, status=400)
                        self.assertEqual(self.read_ticket(path, headers), before)
                    else:
                        self.assert_assignment(path, headers, selected, False)

    def test_assignment_and_hotline_remain_independent_with_remote_only_catalog_access(self):
        remote_headers = self.headers("remote_only_catalog")
        path = self.ticket_path("remote_only_ordinary")
        for candidate in ("remote_only_catalog", "worker"):
            self.transition(path, "executor", remote_headers, {"executor_id": self.actors[candidate]}, status=403)
        result = self.transition(path, "start-remote-work", remote_headers, {})
        self.assertEqual(result["statuses"][-1]["status"], "at_work")
        other = self.ticket_path("hotline_other_assigned")
        self.transition(other, "start-remote-work", self.headers("remote_dispatcher"), {}, status=400)
        self.assert_assignment(other, self.headers("dispatcher"), self.actors["dispatcher"], True)
        path = self.ticket_path("matrix_a4_then_hotline")
        headers = self.headers("remote_dispatcher")
        assigned = self.assert_assignment(path, headers, self.actors["remote_dispatcher"], True)
        assigned = self.read_ticket(path, headers)
        started = self.transition(path, "start-remote-work", headers, {})
        self.assertEqual(started["statuses"][:-1], assigned["statuses"])
        self.assertEqual(len(started["statuses"]), len(assigned["statuses"]) + 1)
        self.assertEqual(started["statuses"][-1]["status"], "at_work")
        self.assertTrue(started["statuses"][-1]["work_is_remote"])

    def test_rejection_and_deferral_require_reasons(self):
        path = self.ticket_path("reject")
        dispatcher = self.headers("dispatcher")
        reader = self.headers("reader")
        self.transition(path, "reject", dispatcher, {}, status=422)
        self.transition(path, "reject", reader, {"comment": "Нет прав"}, status=403)
        self.assert_timeline(self.read_ticket(path, reader), ["created"])
        rejected = self.transition(path, "reject", dispatcher, {"comment": "Синтетическая причина отклонения"})
        self.assert_timeline(rejected, ["created", "rejected"])
        self.assertEqual(rejected["statuses"][-1]["comment"], "Синтетическая причина отклонения")
        path = self.ticket_path("defer")
        self.transition(path, "defer", dispatcher, {"comment": ""}, status=422)
        deferred = self.transition(path, "defer", dispatcher, {"comment": "Синтетическая причина переноса"})
        self.assert_timeline(deferred, ["created", "accepted", "deferred"])
        self.assertEqual(deferred["statuses"][-1]["comment"], "Синтетическая причина переноса")

    def test_hotline_required_body_permissions_and_atomic_start(self):
        path = self.ticket_path("hotline")
        hotline = self.headers("hotline")
        outside = self.headers("outside_hotline")
        reader = self.headers("reader")
        initial = self.read_ticket(path, reader)
        self.assertEqual(self.api.patch(f"{path}/start-remote-work", headers=hotline).status_code, 422)
        self.transition(path, "start-remote-work", hotline, {"work_is_remote": True}, status=422)
        self.transition(path, "start-remote-work", reader, {}, status=403)
        self.transition(path, "start-remote-work", outside, {}, status=400)
        self.transition(path, "executor", hotline, {"executor_id": self.actors["worker"]}, status=403)
        self.assertEqual(self.read_ticket(path, reader), initial)
        unapproved = self.ticket_path("not_recommended")
        self.transition(unapproved, "start-remote-work", hotline, {}, status=400)
        self.assert_timeline(self.read_ticket(unapproved, hotline), ["created", "accepted"])

        started = self.transition(path, "start-remote-work", hotline, {})
        self.assert_hotline_start(started, self.actors["hotline"])
        self.assert_persisted(path, reader, started)
        self.transition(path, "pause-work", self.headers("peer_hotline"), {}, status=400)
        self.transition(path, "pause-work", hotline, {})
        self.transition(path, "resume-work", hotline, {"work_is_remote": False}, status=403)
        self.transition(path, "resume-work", hotline, {"work_is_remote": True})
        submitted = self.transition(path, "finish-work", hotline, {})
        self.assert_timeline(submitted, ["created", "accepted", "assigned", "at_work", "paused", "at_work",
                                         "ready_for_review"])

    def assert_hotline_start(self, ticket, actor):
        self.assert_timeline(ticket, ["created", "accepted", "assigned", "at_work"])
        assigned, working = ticket["statuses"][-2:]
        self.assertEqual(assigned["executor_id"], actor)
        self.assertEqual(assigned["actor_id"], actor)
        self.assertEqual(working["actor_id"], actor)
        self.assertEqual(working["date_created"], assigned["date_created"])
        self.assertIs(working["work_is_remote"], True)
        self.assertEqual(ticket["current_executor_id"], actor)

    def test_hotline_assigned_only_current_actor_and_no_duplicate_assignment(self):
        path = self.ticket_path("hotline_assigned")
        hotline = self.headers("hotline")
        initial = self.read_ticket(path, hotline)
        self.transition(path, "start-remote-work", self.headers("peer_hotline"), {}, status=400)
        started = self.transition(path, "start-remote-work", hotline, {"comment": "Наблюдение И3"})
        self.assert_timeline(started, ["created", "accepted", "assigned", "at_work"])
        self.assertEqual(started["statuses"][:-1], initial["statuses"])
        self.assertEqual(started["statuses"][-1]["comment"], "Наблюдение И3")
        self.assertIs(started["statuses"][-1]["work_is_remote"], True)

    def test_two_hotline_operators_have_one_persisted_winner(self):
        path = self.ticket_path("hotline_race")
        profiles = ("hotline", "peer_hotline")
        headers = {profile: self.headers(profile) for profile in profiles}
        barrier = Barrier(2)

        def start(profile):
            barrier.wait(timeout=10)
            return self.api.patch(f"{path}/start-remote-work", headers=headers[profile], json={})

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = dict(zip(profiles, pool.map(start, profiles), strict=True))
        winners = [profile for profile, result in responses.items() if result.status_code == 200]
        self.assertEqual(len(winners), 1, {profile: result.status_code for profile, result in responses.items()})
        winner = winners[0]
        loser = next(profile for profile in profiles if profile != winner)
        self.assertIn(responses[loser].status_code, (400, 409, 503))
        actual = self.read_ticket(path, headers[loser])
        self.assert_hotline_start(actual, self.actors[winner])
        self.assert_persisted(path, headers[loser], responses[winner].json())

    def test_retroactive_duration_and_interval_with_separate_permission(self):
        recorder = self.headers("recorder")
        worker = self.headers("worker")
        interval = {"actual_started_at": "2020-01-01T10:00:00Z", "actual_finished_at": "2020-01-01T10:40:00Z"}
        action = "complete-work-retroactively"
        path = self.ticket_path("retrospective")
        self.transition(path, action, worker, {"duration": "PT40M"}, status=403)
        for body in ({}, {**interval, "duration": "PT40M"}, {"actual_started_at": interval["actual_started_at"]}):
            with self.subTest(body=body):
                self.transition(path, action, recorder, body, status=400)
        self.assert_timeline(self.read_ticket(path, recorder), ["created", "accepted", "assigned"])
        for case, body in (("retrospective", {"duration": "PT40M"}), ("retrospective_interval", interval)):
            with self.subTest(case=case):
                result = self.transition(self.ticket_path(case), action, recorder, {**body, "work_is_remote": True})
                self.assert_timeline(result, ["created", "accepted", "assigned", "at_work", "ready_for_review"])
                recorded, submitted = result["statuses"][-2:]
                self.assertEqual(recorded["actor_id"], self.actors["recorder"])
                self.assertEqual(recorded["date_created"], submitted["date_created"])
                self.assertIs(recorded["work_is_remote"], True)
                for key, value in body.items():
                    self.assertEqual(recorded[key], value)


class BackendManagementContract(ContractCase):
    @classmethod
    def setUpClass(cls):
        from fastapi.testclient import TestClient

        cls.fixture = cls.enterClassContext(isolated_application(management=True))
        cls.api = cls.enterClassContext(TestClient(cls.fixture.app, raise_server_exceptions=False))
        cls.actors = cls.fixture.management["actors"]
        cls.roles = cls.fixture.management["roles"]
        cls.refs = cls.fixture.management["references"]
        cls.tickets = cls.fixture.management["tickets"]

    def send(self, method, endpoint, headers, status=200, body=None):
        result = self.api.request(method, "/admin/" + endpoint, headers=headers, json=body)
        self.assertEqual(result.status_code, status, f"{method} {endpoint}")
        if status == 204:
            self.assertEqual(result.content, b"")
            return None
        return result.json()

    def authorized(self, profile):
        return self.bearer(self.login(profile))

    def test_client_view_create_operation_and_decision_are_separate(self):
        reader = self.authorized("catalog_reader")
        operator = self.authorized("catalog_operator")
        create = self.authorized("client_create")
        decide = self.authorized("client_decide")
        self.assertTrue(self.send("GET", "clients/", reader))
        self.send("GET", "clients/", create, 403)
        self.send("POST", "clients/", reader, 403, {"name": "Клиент отказ"})
        client = self.send("POST", "clients/", create, 201, {"name": "Новый клиент И4"})
        path = f"clients/{client['client_id']}"
        fields = {
            "name": "Клиент после изменения И4", "email": "i4@example.invalid",
            "phone": "", "address": "Тестовый адрес", "description": "Синтетическая запись",
        }
        self.send("PUT", path + "/contact", create, 403, fields)
        self.send("PUT", path + "/contact", decide, 403, fields)
        self.send("PATCH", path + "/disable", create, 403)
        updated = self.send("PUT", path + "/contact", operator, body=fields)
        self.assertEqual({key: updated[key] for key in fields}, fields)
        self.assertFalse(self.send("PATCH", path + "/disable", decide)["enabled"])
        self.assertTrue(self.send("PATCH", path + "/enable", decide)["enabled"])
        self.assertEqual(self.send("GET", path, reader)["name"], fields["name"])
        self.send("DELETE", path, decide, 403)
        self.send("DELETE", path, operator, 204)
        self.send("GET", path, reader, 404)

    def test_user_admin_and_department_create_edit_enable_disable_and_delete(self):
        operator = self.authorized("catalog_operator")
        reader = self.authorized("catalog_reader")
        department = self.send("POST", "departments/", operator, 201, {"name": "Отдел И4"})
        department_id = department["department_id"]
        definitions = (
            ("departments", "department_id", {"name": "Запрещённый отдел"}, {"name": "Обновлённый отдел"}, department),
            ("users", "employee_id", {"first_name": "Запрещённый", "client_id": self.refs["client"]},
             {"first_name": "Обновлённый", "last_name": "Контакт И4", "phone": "", "email": ""},
             self.send("POST", "users/", operator, 201, {"first_name": "Новый контакт", "client_id": self.refs["client"]})),
            ("admins", "employee_id", {"first_name": "Запрещённый"},
             {"first_name": "Обновлённый", "last_name": "Сотрудник И4", "phone": "", "email": "",
              "job_title": "Сотрудник QA", "department_id": self.refs["department"]},
             self.send("POST", "admins/", operator, 201, {"first_name": "Новый сотрудник", "department_id": department_id})),
        )
        # Release the synthetic department reference before testing its deletion.
        admin_path = f"admins/{definitions[-1][-1]['employee_id']}"
        self.assertEqual(self.send("DELETE", admin_path + "/department", operator)["department_id"], 0)
        self.assertEqual(self.send("PATCH", admin_path + "/department", operator,
                                   body={"department_id": department_id})["department_id"], department_id)
        self.send("DELETE", admin_path + "/department", operator)
        for realm, id_key, create, update, created in definitions:
            with self.subTest(resource=realm):
                path = f"{realm}/{created[id_key]}"
                self.assertIn(created[id_key], [row[id_key] for row in self.send("GET", realm + "/", reader)])
                self.send("GET", realm + "/", self.authorized("reader"), 403)
                self.send("POST", realm + "/", reader, 403, create)
                self.send("PUT", path, reader, 403, update)
                self.send("PATCH", path + "/disable", reader, 403)
                changed = self.send("PUT", path, operator, body=update)
                self.assertEqual({key: changed[key] for key in update}, update)
                self.assertFalse(self.send("PATCH", path + "/disable", operator)["enabled"])
                self.assertTrue(self.send("PATCH", path + "/enable", operator)["enabled"])
                self.assertTrue(self.send("GET", path, reader)["enabled"])
                self.send("DELETE", path, reader, 403)
                self.send("DELETE", path, operator, 204)
                self.send("GET", path, reader, 404)

    def test_admin_and_user_accounts_are_managed_independently_from_employee_profile(self):
        operator = self.authorized("catalog_operator")
        reader = self.authorized("catalog_reader")
        for realm, identity, scope in (
            ("admins", {"first_name": "Тестовая учётная запись И4"}, "admin"),
            ("users", {"first_name": "Тестовая учётная запись И4", "client_id": self.refs["client"]}, "user"),
        ):
            with self.subTest(resource=realm):
                employee = self.send("POST", realm + "/", operator, 201, identity)
                path = f"{realm}/{employee['employee_id']}"
                account = {"login": "qa" + secrets.token_hex(6), "password": "Aa1!" + secrets.token_hex(12)}
                self.send("POST", path + "/account", reader, 403, account)
                attached = self.send("POST", path + "/account", operator, body=account)
                self.assertEqual(attached["login"], account["login"])
                self.assertTrue(attached["enabled_login"])
                self.assertNotIn("password", attached)
                form = {"username": account["login"], "password": account["password"]}
                auth_path = f"/auth/{scope}/login"
                self.assertEqual(self.api.post(auth_path, data=form).status_code, 200)
                disabled = self.send("PATCH", path + "/account/disable", operator)
                self.assertFalse(disabled["enabled_login"])
                self.assertTrue(disabled["enabled"])
                self.assertIn(self.api.post(auth_path, data=form).status_code, (401, 403))
                self.assertTrue(self.send("PATCH", path + "/account/enable", operator)["enabled_login"])
                new_password = "Aa1!" + secrets.token_hex(12)
                self.assertNotIn("password", self.send("PATCH", path + "/password", operator,
                                                       body={"password": new_password}))
                self.assertEqual(self.api.post(auth_path, data=form).status_code, 401)
                self.assertEqual(self.api.post(auth_path, data={**form, "password": new_password}).status_code, 200)
                detached = self.send("DELETE", path + "/account", operator)
                self.assertFalse(detached["enabled_login"])
                self.assertEqual(detached["login"], "")
                self.assertTrue(self.send("GET", path, reader)["enabled"])

    def test_referenced_catalog_records_and_system_or_assigned_roles_cannot_be_deleted(self):
        operator = self.authorized("catalog_operator")
        for path in (
            f"clients/{self.refs['client']}", f"users/{self.refs['user']}",
            f"admins/{self.actors['reader']}", f"departments/{self.refs['department']}",
            f"roles/admin/{self.roles['system_admin']}", f"roles/admin/{self.roles['assigned_admin']}",
            f"roles/user/{self.roles['assigned_user']}",
        ):
            with self.subTest(resource=path):
                before = self.send("GET", path, operator)
                self.send("DELETE", path, operator, 400)
                self.assertEqual(self.send("GET", path, operator), before)
        own = f"admins/{self.actors['catalog_operator']}"
        self.send("PATCH", own + "/account/disable", operator, 400)
        self.send("PATCH", own + "/disable", operator, 400)
        self.send("DELETE", own + "/account", operator, 400)

    def test_role_realms_are_separate_and_crud_has_no_definition_put(self):
        admin = self.authorized("admin_role_operator")
        user = self.authorized("user_role_operator")
        reader = self.authorized("catalog_reader")
        definitions = (
            ("admin", admin, user, "client.view", "ticket.view.all"),
            ("user", user, admin, "ticket.view.all", "client.view"),
        )
        for realm, authorized, denied, permission, wrong_permission in definitions:
            with self.subTest(realm=realm):
                path = "roles/" + realm
                self.assertIn(permission, self.send("GET", path + "/permissions", reader))
                self.send("GET", path, denied, 403)
                role = {"name": f"Свободная роль И4 {realm}", "permissions": [permission]}
                self.send("POST", path, denied, 403, role)
                self.send("POST", path, authorized, 422, {**role, "permissions": [wrong_permission]})
                created = self.send("POST", path, authorized, 201, role)
                detail = f"{path}/{created['role_id']}"
                self.assertEqual(self.send("GET", detail, authorized)["permissions"], [permission])
                self.send("PUT", detail, authorized, 405, role)
                self.send("DELETE", detail, authorized, 204)
                self.send("GET", detail, authorized, 404)

    def test_grant_and_revoke_are_separate_and_current_rights_change_with_existing_access(self):
        admin = self.authorized("admin_role_operator")
        user = self.authorized("user_role_operator")
        own = f"admins/{self.actors['admin_role_operator']}"
        permission_path = "admins/permissions"
        optional = self.roles["optional_admin"]
        role_body = {"roles": [optional]}
        self.assertNotIn("client.view", self.send("GET", permission_path, admin)["permissions"])
        self.send("PUT", own, admin, 403, {"first_name": "Нельзя править профиль"})
        self.send("POST", own + "/roles", user, 403, role_body)
        self.assertIn(optional, self.send("POST", own + "/roles", admin, body=role_body)["roles"])
        self.assertIn("client.view", self.send("GET", permission_path, admin)["permissions"])
        self.assertTrue(self.send("GET", "clients/", admin))
        self.send("DELETE", own + "/roles", admin, 404, {"roles": [999999]})
        self.assertIn(optional, self.send("GET", own, admin)["roles"])
        self.assertNotIn(optional, self.send("DELETE", own + "/roles", admin, body=role_body)["roles"])
        self.assertNotIn("client.view", self.send("GET", permission_path, admin)["permissions"])
        self.send("GET", "clients/", admin, 403)

        target = f"users/{self.refs['user']}"
        user_role = self.roles["assigned_user"]
        user_body = {"roles": [user_role]}
        self.send("PUT", target, user, 403, {"first_name": "Нельзя править профиль"})
        self.send("POST", target + "/roles", admin, 403, user_body)
        self.assertIn(user_role, self.send("POST", target + "/roles", user, body=user_body)["roles"])
        self.assertNotIn(user_role, self.send("DELETE", target + "/roles", user, body=user_body)["roles"])

    def linked_rows(self, ticket):
        ticket_id = ticket["id"]
        user_id = ticket["user_ticket_id"]
        with closing(sqlite3.connect(self.fixture.directory / "test.sqlite3")) as database:
            tables = (
                ("tickets", "ticket_id", ticket_id), ("user_tickets", "user_ticket_id", user_id),
                ("ticket_status_records", "ticket_id", ticket_id), ("user_tickets_status_record", "user_ticket_id", user_id),
                ("ticket_comments", "ticket_id", ticket_id), ("user_tickets_comment", "user_ticket_id", user_id),
            )
            return {
                table: database.execute(f"SELECT * FROM {table} WHERE {column} = ? ORDER BY 1", (record_id,)).fetchall()
                for table, column, record_id in tables
            }

    def test_cancel_is_permission_and_state_gated_and_preserves_both_histories(self):
        cancel = self.authorized("cancel_operator")
        delete = self.authorized("delete_operator")
        ticket = self.tickets["cancel"]
        path = f"tickets/{ticket['id']}"
        before = self.linked_rows(ticket)
        self.assertTrue(all(before.values()))
        self.send("DELETE", path, cancel, 403)
        self.send("PATCH", path + "/cancel", cancel, 422, {"comment": ""})
        self.send("PATCH", path + "/cancel", delete, 403, {"comment": "Не разрешено"})
        in_work = self.tickets["cancel_at_work"]["id"]
        self.send("PATCH", f"tickets/{in_work}/cancel", cancel, 400, {"comment": "Текущий исполнитель"})
        self.assertEqual(self.linked_rows(ticket), before)
        result = self.send("PATCH", path + "/cancel", cancel, body={"comment": "Синтетическая причина отмены"})
        self.assertEqual(result["statuses"][-1]["status"], "cancelled")
        self.assertEqual(result["statuses"][-1]["comment"], "Синтетическая причина отмены")
        self.assertTrue(result["is_closed"])
        self.send("PATCH", path + "/cancel", cancel, 400, {"comment": "Повтор отмены"})
        after = self.linked_rows(ticket)
        self.assertTrue(all(after.values()))
        for table in ("ticket_status_records", "user_tickets_status_record"):
            self.assertEqual(after[table][:-1], before[table])
        for table in ("ticket_comments", "user_tickets_comment"):
            self.assertEqual(after[table], before[table])

    def test_delete_is_distinct_and_removes_linked_user_ticket_and_both_histories(self):
        delete = self.authorized("delete_operator")
        reader = self.authorized("catalog_reader")
        ticket = self.tickets["delete_linked"]
        path = f"tickets/{ticket['id']}"
        self.assertFalse(self.send("GET", path, reader)["is_closed"])
        self.assertTrue(all(self.linked_rows(ticket).values()))
        self.send("DELETE", path, reader, 403)
        self.send("DELETE", path, delete, 204)
        self.send("GET", path, reader, 404)
        self.assertFalse(any(self.linked_rows(ticket).values()))
        self.assertTrue(self.send("GET", f"users/{self.refs['user']}", reader))


def serve_fixture(*, workflow=False, management=False, ux=False, nav=False, port=18080):
    import uvicorn

    with isolated_application(workflow=workflow, management=management, ux=ux, nav=nav) as fixture:
        credentials = fixture.directory / "credentials.json"
        fd = os.open(credentials, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            data = dict(fixture.accounts)
            data["backend"] = {"root": str(REPO), "sha": BACKEND_SHA}
            if workflow:
                data["workflow"] = fixture.workflow
            if management:
                data["management"] = fixture.management
            if ux:
                data["ux"] = fixture.ux
            if nav:
                data["navigation"] = {"actors": fixture.workflow["actors"], "references": fixture.ux["references"]}
            json.dump(data, output, ensure_ascii=False)
        print(f"Loopback fixture on 127.0.0.1:{port}; private credentials file: {credentials}", flush=True)
        uvicorn.run(fixture.app, host="127.0.0.1", port=port, access_log=False, log_level="warning")


def main():
    global REPO, SCHEMA, BACKEND_SHA
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--serve", action="store_true", help="Run the I1/I2 loopback API fixture")
    mode.add_argument("--serve-i3", action="store_true", help="Run the loopback API fixture with workflow cases")
    mode.add_argument("--serve-i4", action="store_true", help="Run the loopback API fixture with management cases")
    mode.add_argument("--serve-ux", action="store_true", help="Run the loopback API fixture for targeted UX cases")
    mode.add_argument("--serve-nav", action="store_true", help="Run all synthetic fixtures plus NAV permission profiles")
    parser.add_argument("--port", type=int, default=18080, choices=(18080, 18081),
                        help="Loopback API fixture port")
    parser.add_argument("--backend-root", type=Path, default=os.environ.get("BACKEND_ROOT"),
                        help="Read backend code and schema from this checkout; fixture stays inside frontend v3")
    parser.add_argument("--backend-sha", default=os.environ.get("BACKEND_SHA"), help="Expected full SHA of the pinned main snapshot")
    args = parser.parse_args()
    if not args.backend_root or not args.backend_sha:
        parser.error("BACKEND_ROOT and BACKEND_SHA (or explicit flags) are required; no local backend fallback")
    REPO = args.backend_root.resolve()
    if REPO == FRONTEND.parent or not Path(args.backend_root).is_absolute():
        parser.error("use a separate absolute-path main snapshot, never the frontend checkout backend")
    def git(*arguments):
        return subprocess.check_output(["git", "-C", str(REPO), *arguments], text=True).strip()
    try:
        BACKEND_SHA = git("rev-parse", "HEAD")
        if BACKEND_SHA != args.backend_sha or len(BACKEND_SHA) != 40:
            parser.error("main snapshot SHA does not match BACKEND_SHA")
        subprocess.run(["git", "-C", str(REPO), "merge-base", "--is-ancestor", BACKEND_SHA, "origin/main"], check=True)
        if git("status", "--porcelain"):
            parser.error("main snapshot must have a clean working tree")
    except (OSError, subprocess.CalledProcessError):
        parser.error("cannot verify main snapshot provenance")
    SCHEMA = REPO / "db" / "schema.sql"
    if not SCHEMA.is_file() or not (REPO / "src" / "web" / "main.py").is_file():
        parser.error("backend-root must contain the backend and its schema")
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(REPO))
    if args.serve or args.serve_i3 or args.serve_i4 or args.serve_ux or args.serve_nav:
        serve_fixture(workflow=args.serve_i3 or args.serve_nav, management=args.serve_i4 or args.serve_nav,
                      ux=args.serve_ux or args.serve_nav, nav=args.serve_nav, port=args.port)
        return 0
    cases = (BackendContract, BackendWriteContract, BackendWorkflowContract, BackendManagementContract)
    tests = unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromTestCase(case) for case in cases)
    return 0 if unittest.TextTestRunner(verbosity=2).run(tests).wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
