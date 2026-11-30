"""Targeted acceptance checks on the v3 build and the disposable --serve-ux API."""

import argparse
from collections import Counter
import json
from pathlib import Path
import re
from secrets import token_hex
import unittest
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright


ROOT = Path(__file__).resolve().parents[1]
ORIGIN = "http://127.0.0.1:5174"
ACCOUNTS = None
CAPTURE = False
CAPTURE_ROOT = ROOT / ".qa-visual" / "client-workspace"
CLIENT = "Тестовый клиент"
REQUESTER = "Анна Заявитель"
CONTACT = "Борис Контакт"
EXECUTOR = "Синтетический Исполнитель"
DEPARTMENT = "Тестовый отдел"
RECOMMENDED = "Рекомендовано для горячей линии"
CATALOG = re.compile(r"^/api/admin/(?:clients|users|admins|departments|roles)(?:/|$)")


class BrowserUX(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        playwright = cls.enterClassContext(sync_playwright())
        cls.browser = playwright.chromium.launch(executable_path="/usr/bin/chromium", headless=True)
        cls.addClassCleanup(cls.browser.close)
        cls.data = ACCOUNTS["ux"]
        cls.references = cls.data["references"]
        cls.ticket = cls.data["ticket"]

    def page(self, *, width=1440):
        context = self.browser.new_context(viewport={"width": width, "height": 900}, timezone_id="UTC")
        self.addCleanup(context.close)
        errors = []
        self.addCleanup(lambda: self.assertEqual(errors, [], "Browser emitted an uncaught JavaScript error"))
        page = context.new_page()
        page.on("pageerror", lambda _: errors.append("uncaught page error"))
        return page

    @staticmethod
    def heading(page, name):
        return page.get_by_role("heading", level=1, name=name, exact=True)

    @staticmethod
    def button(page, name):
        return page.get_by_role("button", name=name, exact=True)

    def login(self, page, profile, path):
        page.goto(ORIGIN + path)
        self.sign_in(page, profile)

    def sign_in(self, page, profile):
        page.get_by_label("Логин", exact=True).fill(ACCOUNTS[profile]["username"])
        password = page.get_by_label("Пароль", exact=True)
        password.fill(ACCOUNTS[profile]["password"])
        with page.expect_response("**/api/admin/admins/permissions") as permissions:
            password.press("Enter")
        self.assertEqual(permissions.value.status, 200)

    def capture(self, page, filename):
        if CAPTURE:
            page.screenshot(path=str(CAPTURE_ROOT / filename), animations="disabled", full_page=True)

    @staticmethod
    def requests(page):
        paths = []
        page.on("request", lambda request: paths.append((request.method, urlsplit(request.url).path)))
        return paths

    @staticmethod
    def catalogs(calls):
        return [
            path for method, path in calls
            if method == "GET" and CATALOG.match(path) and path != "/api/admin/admins/permissions"
        ]

    @staticmethod
    def response(page, method, endpoint, invoke, status=200):
        with page.expect_response(lambda response: response.request.method == method and
                                  urlsplit(response.url).path == endpoint) as received:
            invoke()
        result = received.value
        if result.status != status:
            raise AssertionError(f"{method} {endpoint}: expected {status}, got {result.status}")
        return result

    @property
    def ticket_path(self):
        return f"/tickets/{self.ticket['id']}"

    @property
    def employees(self):
        return f"/clients/{self.references['client']}/employees"

    def assert_seeded_ticket(self, page):
        expect(self.heading(page, f"Заявка № {self.ticket['id']}")).to_be_visible()
        expect(page.get_by_role("region", name="Описание", exact=True)
               .get_by_text(self.ticket["title"], exact=True)).to_be_visible()

    def test_ticket_name_links_comments_and_department(self):
        page = self.page()
        self.login(page, "ux_manager", self.ticket_path)
        self.assert_seeded_ticket(page)
        article = page.get_by_role("article")
        for name in (CLIENT, REQUESTER, CONTACT):
            expect(article.get_by_role("link", name=re.compile(re.escape(name))).first).to_be_visible()
        expect(article.get_by_text(DEPARTMENT, exact=True).first).to_be_visible()
        expect(article.get_by_text(EXECUTOR, exact=True).first).to_be_visible()
        expect(article.get_by_text("Синтетическая заметка исполнителя", exact=True)).to_be_visible()
        self.capture(page, "01-ticket-names.png")
        self.button(article, "История").click()
        expect(article.get_by_text("Тестовый Оператор", exact=True)).to_be_visible()
        expect(article.get_by_text(f"Исполнитель — {EXECUTOR}", exact=True)).to_be_visible()

    def test_names_are_not_leaked_after_sign_in_with_less_access(self):
        page = self.page()
        self.login(page, "ux_manager", self.ticket_path)
        expect(page.get_by_role("link", name=re.compile(CLIENT))).to_be_visible()
        self.button(page, "Выйти").click()
        expect(self.heading(page, "Вход сотрудника")).to_be_visible()
        calls = self.requests(page)
        self.sign_in(page, "reader")
        self.assert_seeded_ticket(page)
        for name in (CLIENT, REQUESTER, CONTACT, EXECUTOR, DEPARTMENT):
            expect(page.get_by_text(name, exact=True)).to_have_count(0)
        self.assertEqual(self.catalogs(calls), [])

    def test_name_lookup_failures_preserve_the_open_ticket(self):
        for status in (403, 404, 503):
            with self.subTest(status=status):
                page = self.page()
                intercepted = []

                def deny_catalog(route):
                    path = urlsplit(route.request.url).path
                    if route.request.method == "GET" and path != "/api/admin/admins/permissions":
                        intercepted.append(path)
                        route.fulfill(status=status, json={})
                    else:
                        route.continue_()

                page.route(re.compile(r"/api/admin/(?:clients|users|admins|departments)(?:/|$)"), deny_catalog)
                self.login(page, "ux_viewer", self.ticket_path)
                self.assert_seeded_ticket(page)
                expect(page.get_by_role("article").get_by_text("Синтетическая заметка исполнителя")).to_be_visible()
                fallback = {403: "нет доступа к сведениям", 404: "сведения недоступны", 503: "не удалось загрузить имя"}
                display = f"№ {self.references['client']} · {fallback[status]}"
                client = page.get_by_role("term").filter(has_text=re.compile(r"^Клиент$")).locator("..")
                expect(client.get_by_role("definition")).to_have_text(display)
                if status == 403:
                    expect(client.get_by_role("link")).to_have_count(0)
                else:
                    expect(client.get_by_role("link", name=display, exact=True)).to_be_visible()
                expect(page.get_by_text(CLIENT, exact=True)).to_have_count(0)
                expect(page.get_by_text(REQUESTER, exact=True)).to_have_count(0)
                expect(page.get_by_text(re.compile("удал[её]н", re.IGNORECASE))).to_have_count(0)
                self.assertTrue(intercepted, "the named record was never requested")
                page.wait_for_timeout(300)
                self.assertLessEqual(max(Counter(intercepted).values()), 1, Counter(intercepted))

    def test_client_name_updates_in_an_open_ticket_after_rename(self):
        page = self.page()
        created_name = "Проверка имени " + token_hex(4)
        updated_name = created_name + " — изменено"
        api = f"{ORIGIN}/api/admin"
        signed_in = page.request.post(f"{ORIGIN}/api/auth/admin/login", form=ACCOUNTS["ux_manager"])
        self.assertEqual(signed_in.status, 200)
        auth = {"Authorization": "Bearer " + signed_in.json()["access_token"]}
        client = page.request.post(api + "/clients/", headers=auth, data={"name": created_name})
        self.assertEqual(client.status, 201)
        created_ticket = page.request.post(api + "/tickets/", headers=auth, data={
            "client_id": client.json()["client_id"], "text_of_ticket": "Проверка обновления названия",
        })
        self.assertEqual(created_ticket.status, 201)
        path = f"/tickets/{created_ticket.json()['ticket_id']}"
        self.login(page, "ux_manager", path)
        old_link = page.get_by_role("link", name=re.compile(rf"^{re.escape(created_name)}$"))
        expect(old_link).to_be_visible()
        page.get_by_role("link", name="Клиенты", exact=True).click()
        page.get_by_role("link", name=created_name, exact=True).click()
        page.get_by_role("link", name="Редактировать", exact=True).click()
        editor = page.get_by_role("form", name="Редактирование записи")
        editor.get_by_role("textbox", name="Название", exact=True).fill(updated_name)
        self.response(page, "PUT", f"/api/admin/clients/{client.json()['client_id']}/contact",
                      self.button(editor, "Сохранить изменения").click)
        expect(self.heading(page, updated_name)).to_be_visible()
        page.get_by_role("navigation", name="Открытые заявки").locator(f'a[href="{path}"]').click()
        expect(page.get_by_role("link", name=re.compile(re.escape(updated_name))).first).to_be_visible()
        expect(old_link).to_have_count(0)

    def test_queue_requests_are_bounded_for_100_and_5000_similar_rows(self):
        expected = Counter({
            f"/api/admin/clients/{self.references['client']}": 1,
            f"/api/admin/admins/{self.data['actors']['ux_manager']}": 1,
            f"/api/admin/departments/{self.references['department']}": 1,
        })
        for count in (100, 5000):
            with self.subTest(rows=count):
                page = self.page()
                calls = self.requests(page)

                def large_queue(route):
                    response = route.fetch()
                    first = next(ticket for ticket in response.json() if ticket["ticket_id"] == self.ticket["id"])
                    route.fulfill(status=200, json=[{**first, "ticket_id": self.ticket["id"] + index}
                                                     for index in range(count)])

                page.route("**/api/admin/tickets/open", large_queue)
                self.login(page, "ux_viewer", "/tickets?queue=open")
                table = page.get_by_role("table", name="Заявки")
                expect(table.get_by_role("row")).to_have_count(26)
                expect(table.get_by_role("cell", name=CLIENT, exact=True).first).to_be_visible()
                expect(table.get_by_role("cell", name=DEPARTMENT, exact=True).first).to_be_visible()
                expect(table.locator("tbody tr").first.get_by_role("cell", name=EXECUTOR, exact=True)).to_have_count(2)
                self.button(page, "Далее").click()
                expect(table.get_by_role("cell", name=CLIENT, exact=True).first).to_be_visible()
                self.assertEqual(Counter(self.catalogs(calls)), expected)

    def test_many_distinct_related_names_use_catalogs_instead_of_row_requests(self):
        page = self.page()
        calls = self.requests(page)
        size = 5000

        def queue(route):
            response = route.fetch()
            template = next(ticket for ticket in response.json() if ticket["ticket_id"] == self.ticket["id"])
            route.fulfill(status=200, json=[
                {**template, "ticket_id": self.ticket["id"] + index, "client_id": 10000 + index,
                 "current_executor_id": 20000 + index, "department_id": 30000 + index,
                 "last_executor_id": 40000 + index}
                for index in range(size)
            ])

        def clients(route):
            template = route.fetch().json()[0]
            route.fulfill(status=200, json=[{**template, "client_id": 10000 + index, "name": f"Клиент нагрузки {index}"}
                                            for index in range(size)])

        def staff(route):
            template = route.fetch().json()[0]
            route.fulfill(status=200, json=[
                {**template, "employee_id": offset + index, "first_name": "Оператор", "last_name": f"{kind} {index}"}
                for offset, kind in ((20000, "Текущий"), (40000, "Последний"))
                for index in range(size)
            ])

        def departments(route):
            template = route.fetch().json()[0]
            route.fulfill(status=200, json=[
                {**template, "department_id": 30000 + index, "name": f"Отдел нагрузки {index}"}
                for index in range(size)
            ])

        page.route("**/api/admin/tickets/open", queue)
        page.route("**/api/admin/clients/", clients)
        page.route("**/api/admin/admins/", staff)
        page.route("**/api/admin/departments/", departments)
        self.login(page, "ux_viewer", "/tickets?queue=open")
        table = page.get_by_role("table", name="Заявки")
        expect(table.get_by_role("row")).to_have_count(26)
        expect(table.get_by_role("cell", name="Клиент нагрузки 4999", exact=True)).to_be_visible()
        expect(table.get_by_role("cell", name="Оператор Текущий 4999", exact=True)).to_be_visible()
        expect(table.get_by_role("cell", name="Оператор Последний 4999", exact=True)).to_be_visible()
        expect(table.get_by_role("cell", name="Отдел нагрузки 4999", exact=True)).to_be_visible()
        self.button(page, "Далее").click()
        expect(table.get_by_role("cell", name="Клиент нагрузки 4974", exact=True)).to_be_visible()
        self.assertEqual(Counter(self.catalogs(calls)), Counter({
            "/api/admin/clients/": 1, "/api/admin/admins/": 1, "/api/admin/departments/": 1,
        }))

    def test_recommendation_default_reset_and_saved_false(self):
        page = self.page()
        calls = self.requests(page)
        self.login(page, "ux_manager", "/tickets/new")
        form = page.get_by_role("form", name="Новая заявка")
        recommendation = form.get_by_role("checkbox", name=RECOMMENDED, exact=True)
        expect(recommendation).to_be_checked()
        expect(recommendation).to_be_in_viewport()
        self.assertTrue(page.evaluate("window.dispatchEvent(new Event('beforeunload', { cancelable: true }))"))
        planned = form.get_by_label("Запланировано", exact=True)
        self.assertTrue(recommendation.evaluate("(value, later) => Boolean(value.compareDocumentPosition(later) & Node.DOCUMENT_POSITION_FOLLOWING)",
                                                planned.element_handle()))
        self.capture(page, "02-hotline-default.png")
        subject = form.get_by_role("textbox", name="Тема заявки", exact=True)
        tickets = {}
        for value in (True, False):
            if not value:
                page.get_by_role("button", name="Создать ещё одну", exact=True).click()
                expect(recommendation).to_be_checked()
                recommendation.uncheck()
            self.choose_client(form)
            subject.fill(f"Проверка рекомендации {token_hex(4)}")
            saved = self.response(page, "POST", "/api/admin/tickets/", self.button(form, "Создать заявку").click, 201)
            self.assertIs(saved.request.post_data_json["remote_work_recommended"], value)
            tickets[value] = saved.json()
            self.assertIs(tickets[value]["remote_work_recommended"], value)
        ticket_id = tickets[False]["ticket_id"]
        page.get_by_role("link", name=re.compile(r"^Открыть заявку")).click()
        expect(page).to_have_url(re.compile(rf"/tickets/{ticket_id}$"))
        self.button(page, "Редактировать заявку").click()
        edit = page.get_by_role("form", name="Изменение заявки")
        expect(edit.get_by_role("checkbox", name=RECOMMENDED, exact=True)).not_to_be_checked()
        page.reload()
        self.button(page, "Редактировать заявку").click()
        expect(edit.get_by_role("checkbox", name=RECOMMENDED, exact=True)).not_to_be_checked()
        self.assertFalse(any(method == "PATCH" for method, _ in calls), "opening a saved record wrote to the API")

        page.get_by_role("link", name="Заявки", exact=True).click()
        page.get_by_role("link", name="Горячая линия", exact=True).click()
        table = page.get_by_role("table", name="Заявки", exact=True)
        recommended = tickets[True]
        recommended_id = recommended["ticket_id"]
        heading = f"Заявка № {recommended_id}"
        row = table.get_by_role("row").filter(has_text=recommended["text_of_ticket"])
        row_link = row.get_by_role("link", name=f"№ {recommended_id}", exact=True)
        expect(row_link).to_be_visible()
        expect(table.get_by_text(tickets[False]["text_of_ticket"], exact=True)).to_have_count(0)
        expect(table.get_by_text(RECOMMENDED, exact=True)).to_have_count(0)
        self.assertEqual(recommended["department_id"], 0)
        self.assertEqual(recommended["statuses"][-1]["status"], "created")

        row_link.click()
        expect(self.heading(page, heading)).to_be_visible()
        expect(page.get_by_role("article").get_by_text(RECOMMENDED, exact=True)).to_have_count(0)
        expect(self.button(page, "Взято в работу на горячей линии")).to_have_count(0)
        endpoint = f"/api/admin/tickets/{recommended_id}/remote-work-recommended"
        check = edit.get_by_role("checkbox", name=RECOMMENDED, exact=True)
        for value in (False, True):
            self.button(page, "Редактировать заявку").click()
            expect(check).to_be_checked(checked=not value)
            check.set_checked(value)
            updated = self.response(page, "PATCH", endpoint, self.button(edit, "Сохранить изменения").click)
            self.assertIs(updated.json()["remote_work_recommended"], value)
            expect(page.get_by_text("Изменения сохранены.", exact=True)).to_be_visible()
            page.get_by_role("link", name="К списку заявок", exact=True).click()
            expect(page).to_have_url(re.compile(r"/tickets\?queue=hotline(?:&|$)"))
            if not value:
                expect(page.get_by_role("heading", name="В этой очереди пока нет заявок")).to_be_visible()
                expect(row_link).to_have_count(0)
                tabs = page.get_by_role("navigation", name="Открытые заявки", exact=True)
                tabs.get_by_role("link", name=re.compile(rf"^№ {recommended_id}\b")).click()
                expect(self.heading(page, heading)).to_be_visible()
            else:
                expect(row_link).to_be_visible()

    @staticmethod
    def choose_client(form):
        client = form.get_by_role("combobox", name="Клиент", exact=True)
        client.fill(CLIENT)
        form.get_by_role("option", name=CLIENT, exact=True).click()

    def test_long_subject_is_plain_text_and_wraps_at_320_px(self):
        page = self.page(width=320)
        self.login(page, "ux_manager", "/tickets/new")
        form = page.get_by_role("form", name="Новая заявка")
        self.choose_client(form)
        form.get_by_role("checkbox", name=RECOMMENDED, exact=True).uncheck()
        title = "ДлиннаяТемаБезПробелов" * 40
        description = "Самостоятельное описание заявки"
        form.get_by_role("textbox", name="Тема заявки", exact=True).fill(title)
        form.get_by_role("textbox", name="Описание", exact=True).fill(description)
        created = self.response(page, "POST", "/api/admin/tickets/", self.button(form, "Создать заявку").click, 201)
        ticket_id = created.json()["ticket_id"]
        page.get_by_role("link", name=re.compile(r"^Открыть заявку")).click()
        expect(self.heading(page, f"Заявка № {ticket_id}")).to_be_visible()
        expect(page).to_have_title(f"Заявка № {ticket_id} · Simple Tickets")
        region = page.get_by_role("region", name="Описание", exact=True)
        subject = region.get_by_text(title, exact=True)
        expect(subject).to_be_visible()
        expect(region.get_by_text(description, exact=True)).to_be_visible()
        expect(page.get_by_role("heading", name=title, exact=True)).to_have_count(0)
        layout = subject.evaluate("""element => {
          const range = document.createRange();
          range.selectNodeContents(element);
          return {
            tag: element.tagName,
            lines: [...range.getClientRects()].map(rect => rect.right),
            width: document.documentElement.clientWidth,
            scroll: document.documentElement.scrollWidth
          };
        }""")
        self.assertEqual(layout["tag"], "P")
        self.assertGreater(len(layout["lines"]), 1)
        self.assertLessEqual(max(layout["lines"]), layout["width"] + 1)
        self.assertLessEqual(layout["scroll"], layout["width"])

    def open_employee_list(self, page):
        link = page.get_by_role("link", name="Сотрудники", exact=True).and_(page.locator(f'a[href="{self.employees}"]'))
        link.click()
        expect(page).to_have_url(ORIGIN + self.employees)

    def show_employee_row(self, page, name):
        row = page.get_by_role("row").filter(has_text=name)
        expect(row).to_be_visible()
        return row

    def test_client_employees_from_ticket_returns_to_the_same_draft(self):
        page = self.page()
        self.login(page, "ux_manager", self.ticket_path)
        composer = page.get_by_role("form", name="Добавить комментарий", exact=True)
        comment = composer.get_by_label("Комментарий", exact=True)
        comment.fill("Черновик сохраняется при переходе к сотрудникам")
        client_link = page.get_by_role("link", name=CLIENT, exact=True)
        client_link.click()
        expect(self.heading(page, CLIENT)).to_be_visible()
        self.open_employee_list(page)
        self.show_employee_row(page, REQUESTER)
        ticket_id = self.ticket["id"]
        page.get_by_role("link", name=f"К карточке клиента в заявке № {ticket_id}", exact=True).click()
        expect(self.heading(page, CLIENT)).to_be_visible()
        page.get_by_role("link", name=f"К заявке № {ticket_id}", exact=True).click()
        expect(client_link).to_be_focused()
        expect(comment).to_have_value("Черновик сохраняется при переходе к сотрудникам")

    def test_scoped_client_employee_lifecycle_and_retained_search(self):
        page = self.page()
        calls = self.requests(page)
        client_id = self.references["client"]
        self.login(page, "ux_manager", f"/clients/{client_id}")
        expect(self.heading(page, CLIENT)).to_be_visible()
        self.open_employee_list(page)
        self.show_employee_row(page, REQUESTER)
        self.show_employee_row(page, CONTACT)
        expect(page.get_by_role("row").filter(has_text="Галина Контакт")).to_have_count(0)
        self.capture(page, "03-client-employees.png")
        page.get_by_role("link", name="Добавить сотрудника", exact=True).click()
        expect(page).to_have_url(ORIGIN + self.employees + "/new")
        add = page.get_by_role("form", name="Добавить сотрудника")
        expect(add.get_by_text(CLIENT, exact=True)).to_be_visible()
        expect(add.get_by_role("combobox", name="Клиент", exact=True)).to_have_count(0)
        self.capture(page, "04-client-employee-new.png")
        given = f"Проверочный {token_hex(4)}"
        add.get_by_role("textbox", name="Имя", exact=True).fill(given)
        add.get_by_role("textbox", name="Фамилия", exact=True).fill("Сотрудник")
        expected_add = self.response(page, "POST", "/api/admin/users/", self.button(add, "Создать").dblclick, 201)
        employee = expected_add.json()
        self.assertEqual(expected_add.request.post_data_json["client_id"], client_id)
        self.assertEqual(employee["client_id"], client_id)
        target = self.employees + f"/{employee['employee_id']}"
        expect(page).to_have_url(ORIGIN + target)
        self.assertEqual(calls.count(("POST", "/api/admin/users/")), 1)
        page.get_by_role("link", name="К сотрудникам клиента", exact=True).click()
        self.show_employee_row(page, f"{given} Сотрудник")
        search = page.get_by_role("searchbox", name="Поиск в справочнике")
        search.fill(given)
        search.press("Enter")
        row = self.show_employee_row(page, f"{given} Сотрудник")
        row.get_by_role("link", name=f"{given} Сотрудник", exact=True).click()
        page.get_by_role("link", name="Редактировать", exact=True).click()
        expect(page).to_have_url(ORIGIN + target + "/edit")
        edit = page.get_by_role("form", name=re.compile("Редактирование"))
        expect(edit.get_by_role("textbox", name="Имя", exact=True)).to_have_value(given)
        expect(edit.get_by_role("combobox", name="Клиент", exact=True)).to_have_count(0)
        edit.get_by_role("textbox", name="Фамилия", exact=True).fill("Обновлённый")
        employee_api = f"/api/admin/users/{employee['employee_id']}"
        updated = self.response(page, "PUT", employee_api, self.button(edit, "Сохранить изменения").click)
        self.assertNotIn("client_id", updated.request.post_data_json)
        self.assertEqual(updated.json()["client_id"], client_id)
        expect(page).to_have_url(ORIGIN + target)
        page.get_by_role("link", name="К сотрудникам клиента", exact=True).click()
        expect(search).to_have_value(given)
        row = self.show_employee_row(page, f"{given} Обновлённый")
        row.get_by_role("link", name=f"{given} Обновлённый", exact=True).click()

        for action, endpoint, enabled in (("Отключить запись", "/disable", False), ("Включить запись", "/enable", True)):
            self.button(page, action).click()
            dialog = page.get_by_role("dialog", name=action)
            expect(dialog.get_by_text(re.compile(re.escape(given)))).to_be_visible()
            changed = self.response(page, "PATCH", employee_api + endpoint, self.button(dialog, "Подтвердить").click)
            self.assertIs(changed.json()["enabled"], enabled)
        self.button(page, "Удалить запись").click()
        dialog = page.get_by_role("dialog", name="Удалить запись")
        expect(dialog.get_by_text(re.compile(re.escape(given)))).to_be_visible()
        expect(self.button(dialog, "Отмена")).to_be_focused()
        self.response(page, "DELETE", employee_api, self.button(dialog, "Удалить без восстановления").click, 204)
        expect(page).to_have_url(ORIGIN + self.employees)
        expect(page.get_by_role("row").filter(has_text=given)).to_have_count(0)
        expect(search).to_have_value(given)

    def test_scoped_read_only_wrong_client_and_write_without_read(self):
        read_only = self.page()
        calls = self.requests(read_only)
        self.login(read_only, "ux_viewer", self.employees)
        expect(read_only.get_by_role("row").filter(has_text=REQUESTER)).to_be_visible()
        self.assertIn(("GET", f"/api/admin/users/client/{self.references['client']}"), calls)
        self.assertNotIn(("GET", "/api/admin/users/"), calls)
        expect(read_only.get_by_role("link", name="Добавить сотрудника", exact=True)).to_have_count(0)
        foreign = self.references["other_contact"]
        read_only.goto(ORIGIN + self.employees + f"/{foreign}")
        expect(read_only.get_by_role("alert").first).to_be_visible()
        expect(read_only.get_by_text("Галина Контакт", exact=True)).to_have_count(0)
        expect(read_only.get_by_role("link", name="Редактировать", exact=True)).to_have_count(0)

        manager = self.page()
        manager_calls = self.requests(manager)
        self.login(manager, "ux_manager", self.employees + f"/{foreign}/edit")
        expect(manager.get_by_role("alert").first).to_be_visible()
        expect(manager.get_by_role("form", name="Редактирование сотрудника")).to_have_count(0)
        expect(manager.get_by_text("Галина Контакт", exact=True)).to_have_count(0)
        self.assertFalse(any(method in {"PUT", "PATCH", "DELETE"} for method, _ in manager_calls))

        creator = self.page()
        creation_calls = self.requests(creator)
        self.login(creator, "ux_write_only", self.employees + "/new")
        form = creator.get_by_role("form", name="Добавить сотрудника")
        expect(form.get_by_text(CLIENT, exact=True)).to_be_visible()
        form.get_by_role("textbox", name="Имя", exact=True).fill("Операция с правом создания")
        created = self.response(creator, "POST", "/api/admin/users/", self.button(form, "Создать").click, 201)
        self.assertEqual(created.json()["client_id"], self.references["client"])
        self.assertFalse(any(method == "GET" and path.startswith("/api/admin/users") for method, path in creation_calls))

    def test_scoped_linked_employee_delete_is_denied_without_losing_context(self):
        page = self.page()
        requester = self.references["requester"]
        path = self.employees + f"/{requester}"
        self.login(page, "ux_manager", path)
        expect(self.heading(page, REQUESTER)).to_be_visible()
        if CAPTURE:
            page.get_by_role("link", name="Редактировать", exact=True).click()
            form = page.get_by_role("form", name="Редактирование сотрудника", exact=True)
            expect(form.get_by_role("textbox", name="Имя", exact=True)).to_have_value("Анна")
            expect(form.get_by_role("textbox", name="Фамилия", exact=True)).to_have_value("Заявитель")
            self.capture(page, "05-client-employee-edit.png")
            page.go_back()
            expect(self.heading(page, REQUESTER)).to_be_visible()
        self.button(page, "Удалить запись").click()
        dialog = page.get_by_role("dialog", name="Удалить запись")
        expect(dialog.get_by_text(re.compile(REQUESTER))).to_be_visible()
        self.response(page, "DELETE", f"/api/admin/users/{requester}",
                      self.button(dialog, "Удалить без восстановления").click, 400)
        expect(page.get_by_role("alert").first).to_be_visible()
        expect(page).to_have_url(ORIGIN + path)
        expect(self.heading(page, REQUESTER)).to_be_visible()
        page.get_by_role("link", name="К сотрудникам клиента", exact=True).click()
        self.show_employee_row(page, REQUESTER)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("credentials", type=Path, help="private credentials file printed by --serve-ux")
    parser.add_argument("--screenshots", action="store_true", help="capture five synthetic screens into .qa-visual")
    parser.add_argument("tests", nargs="*", help="optional unittest names")
    args = parser.parse_args()
    credentials = args.credentials.resolve()
    if (credentials.parent.parent != ROOT or not credentials.parent.name.startswith(".qa-contract-") or
            credentials.name != "credentials.json" or not (credentials.parent / "test.sqlite3").is_file()):
        parser.error("use credentials from the disposable --serve-ux fixture")
    ACCOUNTS = json.loads(credentials.read_text(encoding="utf-8"))
    if not isinstance(ACCOUNTS.get("ux"), dict):
        parser.error("use credentials produced with --serve-ux")
    CAPTURE = args.screenshots
    if CAPTURE:
        CAPTURE_ROOT.mkdir(parents=True, exist_ok=True)
    unittest.main(argv=[__file__, *args.tests], verbosity=2)
