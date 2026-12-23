"""Browser workflow checks against the loopback preview and a fresh --serve-i3 fixture."""

import argparse
import os
import json
from pathlib import Path
import re
import unittest
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright


ROOT = Path(__file__).resolve().parents[1]
ORIGIN = "http://127.0.0.1:5174"
API = f"{ORIGIN}/api/admin"
HOTLINE = "Взято в работу на горячей линии"
EXECUTOR_FIELDS = ("Отдел", "Текущий исполнитель", "Последний назначенный исполнитель")
ACCOUNTS = None


class BrowserI3(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        playwright = cls.enterClassContext(sync_playwright())
        cls.browser = playwright.chromium.launch(executable_path="/usr/bin/chromium", headless=True)
        cls.addClassCleanup(cls.browser.close)

    def page_for(self, profile, scenario, *, timezone="UTC", requests=None):
        context = self.browser.new_context(viewport={"width": 1440, "height": 900}, timezone_id=timezone)
        self.addCleanup(context.close)
        errors = []
        self.addCleanup(lambda: self.assertEqual(errors, [], "Browser emitted uncaught JavaScript errors"))
        page = context.new_page()
        page.on("pageerror", lambda _: errors.append("uncaught page error"))
        if requests is not None:
            page.on("request", lambda request: requests.append(urlsplit(request.url).path))
        ticket = ACCOUNTS["workflow"]["tickets"][scenario]
        page.goto(f"{ORIGIN}/tickets/{ticket['id']}")
        page.get_by_label("Логин", exact=True).fill(ACCOUNTS[profile]["username"])
        password = page.get_by_label("Пароль", exact=True)
        password.fill(ACCOUNTS[profile]["password"])
        with page.expect_response(f"{API}/admins/permissions") as permissions:
            password.press("Enter")
        self.assertEqual(permissions.value.status, 200)
        expect(page.get_by_role("heading", level=1, name=f"Заявка № {ticket['id']}", exact=True)).to_be_visible()
        expect(page.get_by_role("region", name="Описание", exact=True)
               .get_by_text(ticket["title"], exact=True)).to_be_visible()
        return page, f"{API}/tickets/{ticket['id']}"

    @staticmethod
    def panel(page):
        return page.get_by_role("region", name="Обработка заявки")

    def action(self, page, title):
        return self.panel(page).get_by_role("button", name=title, exact=True)

    def form(self, page, title):
        action = self.action(page, title)
        action.focus()
        action.press("Enter")
        form = self.panel(page).get_by_role("form", name=title)
        expect(form).to_be_visible()
        expect(form.get_by_role("heading", level=3, name=title)).to_be_focused()
        return form

    def patch_from(self, page, endpoint, submit):
        with page.expect_response(lambda response: response.url == endpoint and response.request.method == "PATCH") as received:
            submit.click()
        self.assertEqual(received.value.status, 200)
        return received.value.json()

    def confirm(self, page, form, endpoint):
        result = self.patch_from(page, endpoint, form.get_by_role("button", name="Подтвердить", exact=True))
        expect(self.panel(page).get_by_role("status").filter(has_text="Исполнитель назначен" if endpoint.endswith("/executor") else "Действие выполнено.")).to_be_visible()
        return result

    @staticmethod
    def expect_status(page, status, label):
        expect(page.locator(f'.badge[data-status="{status}"]')).to_have_text(label)

    @staticmethod
    def assert_executor_card(page, values):
        metadata = page.get_by_role("region", name="Связанные лица и реквизиты", exact=True)
        for field, value in zip(EXECUTOR_FIELDS, values, strict=True):
            definition = metadata.get_by_role("term").filter(has_text=re.compile(rf"^{re.escape(field)}$"))
            expect(definition.locator("..").get_by_role("definition")).to_have_text(value)

    @staticmethod
    def assert_executor_row(page, ticket_id, values):
        search = page.get_by_role("searchbox", name="Поиск заявок", exact=True)
        search.fill(f"№ {ticket_id}")
        search.press("Enter")
        queue = page.get_by_role("table", name="Заявки", exact=True)
        link = page.get_by_role("link", name=f"№ {ticket_id}", exact=True)
        row = queue.get_by_role("row").filter(has=link)
        for field, value in zip(EXECUTOR_FIELDS, values, strict=True):
            header = queue.get_by_role("columnheader", name=field, exact=True)
            expect(header).to_be_visible()
            column = header.evaluate("cell => cell.cellIndex")
            expect(row.get_by_role("cell").nth(column)).to_have_text(value)

    def test_executor_columns_keep_last_assignment_after_deferral(self):
        scenario = "executor_labels"
        ticket_id = ACCOUNTS["workflow"]["tickets"][scenario]["id"]
        peer_id = ACCOUNTS["workflow"]["actors"]["peer_worker"]
        department = "Тестовый отдел"
        worker = "Исполнитель И3"
        peer = "Сменщик И3"
        missing = "—"
        calls = []
        page, endpoint = self.page_for("dispatcher", scenario, requests=calls)
        self.assert_executor_card(page, (department, worker, worker))
        page.get_by_role("link", name="К списку заявок", exact=True).click()
        self.assert_executor_row(page, ticket_id, (department, worker, worker))
        page.get_by_role("table", name="Заявки").get_by_role("link", name=f"№ {ticket_id}", exact=True).click()

        assign = self.form(page, "Назначить исполнителя")
        assign.get_by_role("combobox", name="Исполнитель", exact=True).select_option(str(peer_id))
        changed = self.confirm(page, assign, endpoint + "/executor")
        self.assertEqual((changed["current_executor_id"], changed["last_executor_id"]), (peer_id, peer_id))
        self.assert_executor_card(page, (department, peer, peer))

        defer = self.form(page, "Отложить заявку")
        defer.get_by_role("textbox", name="Причина", exact=True).fill("Синтетическая проверка последнего назначения")
        changed = self.confirm(page, defer, endpoint + "/defer")
        self.assertEqual((changed["current_executor_id"], changed["last_executor_id"]), (0, peer_id))
        self.assert_executor_card(page, (department, missing, peer))
        page.get_by_role("link", name="К списку заявок", exact=True).click()
        self.assert_executor_row(page, ticket_id, (department, missing, peer))
        self.assert_executor_row(page, 1, (missing, missing, missing))
        page.get_by_role("table", name="Заявки").get_by_role("link", name="№ 1", exact=True).click()
        self.assert_executor_card(page, (missing, missing, missing))
        self.assertTrue(set(calls).isdisjoint({"/api/admin/departments/0", "/api/admin/admins/0"}))

        restricted_calls = []
        restricted, _ = self.page_for("reader", scenario, requests=restricted_calls)
        unavailable = tuple(f"№ {identifier} · нет доступа к сведениям"
                            for identifier in (changed["department_id"], peer_id))
        values = (unavailable[0], missing, unavailable[1])
        self.assert_executor_card(restricted, values)
        restricted.get_by_role("link", name="К списку заявок", exact=True).click()
        self.assert_executor_row(restricted, ticket_id, values)
        self.assertFalse(any(path.startswith(("/api/admin/departments", "/api/admin/admins")) and
                             path != "/api/admin/admins/permissions" for path in restricted_calls))

    def ordinary_assignment(self, profile, scenario, target, recommended, start_hotline=False):
        page, endpoint = self.page_for(profile, scenario)
        writes = []
        page.on("request", lambda request: writes.append((request.url, request.post_data_json))
                if request.method == "PATCH" else None)
        snapshots = []
        page.on("response", lambda response: snapshots.append(response.json())
                if response.url == endpoint and response.request.method == "GET" and response.status == 200 else None)
        expect(page).to_have_title(re.compile("Простые заявки$"))
        if profile == "remote_dispatcher" and scenario.startswith("matrix_a4"):
            expect(self.action(page, HOTLINE)).to_be_visible()
            expect(self.action(page, "Назначить исполнителя")).to_be_visible()
        form = self.form(page, "Назначить исполнителя")
        select = form.get_by_role("combobox", name="Исполнитель", exact=True)
        expect(select).to_have_value("")
        expect(form.get_by_role("option", name=re.compile(r"\(вы\)$"))).to_have_count(1)
        options = select.locator("option").evaluate_all("rows => rows.filter(row => row.value).map(row => [row.value, row.textContent])")
        selected_id = ACCOUNTS["workflow"]["actors"][profile if target == "self" else "peer_worker"]
        select.select_option(str(selected_id))
        form.get_by_role("textbox", name="Комментарий к переходу").fill("Обычное назначение")
        result = self.confirm(page, form, endpoint + "/executor")
        self.assertEqual(writes, [(endpoint + "/executor", {"comment": "Обычное назначение", "executor_id": selected_id})])
        self.assertEqual(result["current_executor_id"], selected_id)
        self.assertEqual(result["remote_work_recommended"], recommended)
        self.assertEqual(result["statuses"][-1]["status"], "assigned")
        self.assertTrue(snapshots, "fresh preflight/readback GET must be observed")
        previous = snapshots[0]
        self.assertEqual(len(result["statuses"]), len(previous["statuses"]) + 1)
        self.assertEqual([row["id"] for row in result["statuses"][:-1]], [row["id"] for row in previous["statuses"]])
        self.expect_status(page, "assigned", "Назначено")
        page.reload()
        expect(page.get_by_role("heading", level=1, name=f"Заявка № {result['ticket_id']}", exact=True)).to_be_visible()
        self.expect_status(page, "assigned", "Назначено")
        if start_hotline:
            result = self.patch_from(page, endpoint + "/start-remote-work", self.action(page, HOTLINE))
            self.assertEqual(writes[-1], (endpoint + "/start-remote-work", {}))
            self.assertEqual(len(writes), 2)
            self.assertEqual(result["statuses"][-1]["status"], "at_work")
            self.assertTrue(result["statuses"][-1]["work_is_remote"])
            self.assertEqual(result["statuses"][-2]["status"], "assigned")
            self.assertEqual(len(result["statuses"]), len(previous["statuses"]) + 2)
        return options

    def test_assignment_matrix_a1_a4(self):
        options = {}
        for case in ("a1", "a2", "a3", "a4"):
            profile = "dispatcher" if case in ("a1", "a2") else "remote_dispatcher"
            for target in ("self", "other"):
                with self.subTest(case=case, target=target):
                    options[(case, target)] = self.ordinary_assignment(profile, f"matrix_{case}_{target}", target, case in ("a2", "a4"))
        for target in ("self", "other"):
            self.assertEqual(options[("a1", target)], options[("a2", target)])
            self.assertEqual(options[("a3", target)], options[("a4", target)])

    def test_reassign_from_colleague_and_common_state_rules(self):
        for state in ("assigned", "ready_for_review"):
            for recommended in (False, True):
                for target in ("self", "other"):
                    with self.subTest(state=state, recommended=recommended, target=target):
                        self.ordinary_assignment("dispatcher", f"reassign_{state}_{int(recommended)}_{target}", target, recommended)
        for state in ("deferred", "paused", "at_work_other"):
            for target in ("self", "other"):
                self.ordinary_assignment("dispatcher", f"state_{state}_{target}", target, False)
        for state in ("at_work_current", "closed"):
            page, _ = self.page_for("dispatcher", f"state_{state}_self")
            expect(self.action(page, "Назначить исполнителя")).to_have_count(0)

    def test_explicit_hotline_after_ordinary_assignment_and_reload(self):
        self.ordinary_assignment("remote_dispatcher", "matrix_a4_then_hotline", "self", True, start_hotline=True)

    def test_remote_right_with_catalog_does_not_grant_ordinary_assignment(self):
        page, endpoint = self.page_for("remote_only_catalog", "remote_only_ordinary")
        expect(self.action(page, "Назначить исполнителя")).to_have_count(0)
        writes = []
        page.on("request", lambda request: writes.append(request.url) if request.method == "PATCH" else None)
        result = self.patch_from(page, endpoint + "/start-remote-work", self.action(page, HOTLINE))
        self.assertEqual(writes, [endpoint + "/start-remote-work"])
        self.assertEqual(result["statuses"][-1]["status"], "at_work")

    def test_ordinary_assignment_rechecks_employee_before_mutation(self):
        calls = []
        page, endpoint = self.page_for("assigner", "ordinary_stale", requests=calls)
        form = self.form(page, "Назначить исполнителя")
        current_id = ACCOUNTS["workflow"]["actors"]["assigner"]
        form.get_by_role("combobox", name="Исполнитель", exact=True).select_option(str(current_id))
        form.get_by_role("textbox", name="Комментарий к переходу").fill("Комментарий сохраняется")
        mutations = []
        page.on("request", lambda request: mutations.append(request.url) if request.method == "PATCH" else None)

        def changed_catalog(route):
            response = route.fetch()
            rows = response.json()
            for row in rows:
                if row["employee_id"] == current_id:
                    row["enabled"] = False
            route.fulfill(response=response, json=rows)

        page.route("**/api/admin/admins/", changed_catalog)
        form.get_by_role("button", name="Подтвердить", exact=True).click()
        expect(self.panel(page).get_by_text(re.compile("Выбранный сотрудник больше недоступен"))).to_be_visible()
        self.assertEqual(mutations, [])
        self.assertNotIn(endpoint.replace(ORIGIN, "") + "/start-remote-work", calls)
        select = form.get_by_role("combobox", name="Исполнитель", exact=True)
        expect(select.locator(f'option[value="{current_id}"]')).to_be_disabled()
        expect(form.get_by_role("textbox", name="Комментарий к переходу")).to_have_value("Комментарий сохраняется")
        self.panel(page).get_by_role("button", name="Проверить состояние", exact=True).click()
        expect(self.panel(page).get_by_role("status")).to_be_visible()
        select.select_option(str(ACCOUNTS["workflow"]["actors"]["peer_worker"]))
        self.confirm(page, form, endpoint + "/executor")
        self.assertEqual(mutations, [endpoint + "/executor"])

    def test_ordinary_lost_response_is_confirmed_from_new_history_without_replay(self):
        page, endpoint = self.page_for("dispatcher", "ordinary_lost")
        form = self.form(page, "Назначить исполнителя")
        form.get_by_role("combobox", name="Исполнитель", exact=True).select_option(str(ACCOUNTS["workflow"]["actors"]["dispatcher"]))
        form.get_by_role("textbox", name="Комментарий к переходу").fill("Сохранённое назначение")
        calls = []

        def lose_response(route):
            calls.append(route.request.url)
            response = route.fetch()
            self.assertEqual(response.status, 200)
            route.abort("failed")

        page.route(endpoint + "/executor", lose_response)
        form.get_by_role("button", name="Подтвердить", exact=True).click()
        expect(self.panel(page).get_by_role("alert")).to_contain_text("Не удалось подтвердить")
        expect(form.get_by_role("textbox", name="Комментарий к переходу")).to_have_value("Сохранённое назначение")
        self.panel(page).get_by_role("button", name="Проверить состояние", exact=True).click()
        expect(self.panel(page).get_by_role("status")).to_have_text("Исполнитель назначен")
        self.expect_status(page, "assigned", "Назначено")
        self.assertEqual(calls, [endpoint + "/executor"])

    def test_changed_ticket_blocks_stale_assignment_and_preserves_comment(self):
        page, endpoint = self.page_for("dispatcher", "ordinary_ticket_changed")
        form = self.form(page, "Назначить исполнителя")
        form.get_by_role("combobox", name="Исполнитель", exact=True).select_option(str(ACCOUNTS["workflow"]["actors"]["dispatcher"]))
        form.get_by_role("textbox", name="Комментарий к переходу").fill("Не терять комментарий")
        self.ordinary_assignment("assigner", "ordinary_ticket_changed", "other", False)
        writes = []
        page.on("request", lambda request: writes.append(request.url) if request.method == "PATCH" else None)
        form.get_by_role("button", name="Подтвердить", exact=True).click()
        expect(self.panel(page).get_by_role("alert")).to_contain_text("Состояние заявки изменилось")
        expect(form.get_by_role("textbox", name="Комментарий к переходу")).to_have_value("Не терять комментарий")
        self.assertEqual(writes, [])

    def test_ordinary_assignment_preserves_form_on_denial_and_network_failure(self):
        page, endpoint = self.page_for("assigner", "ordinary_errors")
        form = self.form(page, "Назначить исполнителя")
        actor_id = ACCOUNTS["workflow"]["actors"]["assigner"]
        form.get_by_role("combobox", name="Исполнитель", exact=True).select_option(str(actor_id))
        patches = []

        def denied(route):
            patches.append(route.request.url)
            route.fulfill(status=403, json={"detail": "Synthetic permission denial"})

        page.route(endpoint + "/executor", denied)
        form.get_by_role("button", name="Подтвердить", exact=True).click()
        expect(self.panel(page).get_by_role("alert").filter(has_text=re.compile("Нет права"))).to_be_visible()
        expect(form.get_by_role("combobox", name="Исполнитель", exact=True)).to_have_value(str(actor_id))
        page.unroute(endpoint + "/executor", denied)

        def disconnected(route):
            patches.append(route.request.url)
            route.abort("failed")

        page.route(endpoint + "/executor", disconnected)
        form.get_by_role("button", name="Подтвердить", exact=True).click()
        expect(self.panel(page).get_by_role("alert").filter(has_text=re.compile("неизвест|Не удалось подтвердить"))).to_be_visible()
        expect(form.get_by_role("combobox", name="Исполнитель", exact=True)).to_have_value(str(actor_id))
        self.assertEqual(patches, [endpoint + "/executor", endpoint + "/executor"])

    def test_assigned_worker_finishes_and_reviewer_completes(self):
        dispatcher, endpoint = self.page_for("dispatcher", "lifecycle")
        self.expect_status(dispatcher, "created", "Создана")
        self.confirm(dispatcher, self.form(dispatcher, "Принять заявку"), endpoint + "/accept")
        self.expect_status(dispatcher, "accepted", "Принято")
        form = self.form(dispatcher, "Назначить исполнителя")
        field = form.get_by_role("combobox", name="Исполнитель", exact=True)
        worker_id = ACCOUNTS["workflow"]["actors"]["worker"]
        expect(field.get_by_role("option", name="Исполнитель И3", exact=True)).to_be_attached()
        expect(field.get_by_role("option", name="Внешний Оператор", exact=False)).to_have_count(0)
        expect(field.get_by_role("option", name="Отключённый Исполнитель", exact=False)).to_have_count(0)
        expect(field.get_by_role("option", name="Диспетчер И3 (вы)", exact=True)).to_have_count(1)
        field.select_option(str(worker_id))
        assigned = self.confirm(dispatcher, form, endpoint + "/executor")
        self.assertEqual(assigned["current_executor_id"], worker_id)
        self.expect_status(dispatcher, "assigned", "Назначено")

        peer, _ = self.page_for("peer_worker", "lifecycle")
        expect(self.action(peer, "Начать работу")).to_have_count(0)
        worker, _ = self.page_for("worker", "lifecycle")
        started = self.confirm(worker, self.form(worker, "Начать работу"), endpoint + "/start-work")
        self.assertIs(started["statuses"][-1]["work_is_remote"], False)
        self.expect_status(worker, "at_work", "В работе")
        self.confirm(worker, self.form(worker, "Приостановить работу"), endpoint + "/pause-work")
        self.expect_status(worker, "paused", "Работа приостановлена")
        self.confirm(worker, self.form(worker, "Продолжить работу"), endpoint + "/resume-work")
        self.expect_status(worker, "at_work", "В работе")
        submitted = self.confirm(worker, self.form(worker, "Завершить работу"), endpoint + "/finish-work")
        self.expect_status(worker, "ready_for_review", "Ожидает проверки")
        self.assertFalse(submitted["is_closed"])
        expect(self.action(worker, "Завершить проверку")).to_have_count(0)

        reviewer, _ = self.page_for("reviewer", "lifecycle")
        completed = self.confirm(reviewer, self.form(reviewer, "Завершить проверку"), endpoint + "/execute")
        self.expect_status(reviewer, "executed", "Выполнено")
        self.assertTrue(completed["is_closed"])
        self.assertEqual(completed["statuses"][-1]["actor_id"], ACCOUNTS["workflow"]["actors"]["reviewer"])

    def test_denied_actions_and_required_reason(self):
        reader, _ = self.page_for("reader", "reject")
        expect(self.action(reader, "Отклонить заявку")).to_have_count(0)
        expect(self.action(reader, "Принять заявку")).to_have_count(0)
        hotline, _ = self.page_for("hotline", "not_recommended")
        expect(self.action(hotline, HOTLINE)).to_have_count(0)
        expect(self.action(hotline, "Назначить исполнителя")).to_have_count(0)
        dispatcher, endpoint = self.page_for("dispatcher", "reject")
        form = self.form(dispatcher, "Отклонить заявку")
        reason = form.get_by_role("textbox", name="Причина", exact=True)
        writes = []
        dispatcher.on("request", lambda request: writes.append(request) if request.method == "PATCH" else None)
        form.get_by_role("button", name="Подтвердить", exact=True).click()
        expect(reason).to_be_focused()
        expect(reason).to_have_attribute("aria-invalid", "true")
        self.assertEqual(writes, [])
        reason.fill("Синтетическая причина проверки")
        rejected = self.confirm(dispatcher, form, endpoint + "/reject")
        self.assertEqual(rejected["statuses"][-1]["comment"], "Синтетическая причина проверки")
        self.assertEqual(len(writes), 1)

    def test_hotline_action_availability_and_queue_membership_are_independent(self):
        scenarios = ACCOUNTS["workflow"]["tickets"]
        operator, _ = self.page_for("hotline", "hotline")
        expect(self.action(operator, HOTLINE)).to_be_visible()
        operator.goto(ORIGIN + "/tickets?queue=hotline")
        queue = operator.get_by_role("table", name="Заявки")
        expect(queue).to_be_visible()
        for scenario in ("hotline", "hotline_assigned", "hotline_no_department"):
            expect(queue.get_by_role("cell", name=scenarios[scenario]["title"], exact=True)).to_be_visible()
        for scenario in ("not_recommended", "hotline_closed"):
            expect(queue.get_by_role("cell", name=scenarios[scenario]["title"], exact=True)).to_have_count(0)
        expect(queue.get_by_text("Рекомендовано для горячей линии", exact=True)).to_have_count(0)

        for profile, scenario, allowed in (
            ("hotline", "hotline_assigned", True),
            ("hotline", "hotline_no_department", False),
            ("peer_hotline", "hotline_assigned", False),
            ("hotline", "hotline_closed", False),
        ):
            with self.subTest(profile=profile, scenario=scenario):
                card, _ = self.page_for(profile, scenario)
                expect(self.action(card, HOTLINE)).to_have_count(int(allowed))
                expect(card.get_by_role("article").get_by_text(
                    "Рекомендовано для горячей линии", exact=True
                )).to_have_count(0)

        outsider, endpoint = self.page_for("outside_hotline", "hotline")
        with outsider.expect_response(lambda response: response.url == endpoint + "/start-remote-work" and
                                      response.request.method == "PATCH") as refused:
            self.action(outsider, HOTLINE).click()
        self.assertEqual(refused.value.status, 400)
        self.expect_status(outsider, "accepted", "Принято")

    def test_hotline_lost_response_is_reconciled_without_replay(self):
        page, endpoint = self.page_for("hotline", "hotline")
        page.get_by_role("link", name="Заявки", exact=True).click()
        page.get_by_role("link", name="Горячая линия", exact=True).click()
        ticket = ACCOUNTS["workflow"]["tickets"]["hotline"]
        row = page.get_by_role("row").filter(has_text=ticket["title"])
        expect(row).to_be_visible()
        expect(row.get_by_text("Рекомендовано для горячей линии", exact=True)).to_have_count(0)
        unapproved = ACCOUNTS["workflow"]["tickets"]["not_recommended"]["title"]
        expect(page.get_by_role("row").filter(has_text=unapproved)).to_have_count(0)
        row.get_by_role("link", name=f"№ {ticket['id']}", exact=True).click()
        action = self.action(page, HOTLINE)
        expect(action).to_be_visible()
        expect(self.action(page, "Назначить исполнителя")).to_have_count(0)
        completed = []
        methods = []
        page.on("request", lambda request: methods.append((request.method, request.url)))

        def lose_patch_response(route):
            response = route.fetch()
            try:
                completed.append((response.status, route.request.post_data_json, response.json()))
            finally:
                response.dispose()
            route.abort()

        page.route(endpoint + "/start-remote-work", lose_patch_response)
        action.click()
        expect(self.panel(page).get_by_role("alert")).to_contain_text("Не удалось подтвердить результат")
        review = self.action(page, "Проверить состояние")
        expect(review).to_be_visible()
        with page.expect_response(lambda response: response.url == endpoint and response.request.method == "GET"):
            review.click()
        self.expect_status(page, "at_work", "В работе")
        expect(review).to_have_count(0)
        expect(self.panel(page).get_by_role("status").filter(
            has_text="В истории найден переход с указанными параметрами."
        )).to_be_visible()
        self.assertEqual(len(completed), 1)
        status, body, ticket = completed[0]
        self.assertEqual((status, body), (200, {}))
        self.assertEqual(ticket["current_executor_id"], ACCOUNTS["workflow"]["actors"]["hotline"])
        self.assertEqual([row["status"] for row in ticket["statuses"]], ["created", "accepted", "assigned", "at_work"])
        self.assertIs(ticket["statuses"][-1]["work_is_remote"], True)
        self.assertEqual([(method, url) for method, url in methods if method == "PATCH"],
                         [("PATCH", endpoint + "/start-remote-work")])
        expect(action).to_have_count(0)
        page.get_by_role("link", name="К списку заявок", exact=True).click()
        expect(row).to_be_visible()

    def test_unchanged_or_unrelated_history_cannot_confirm_an_uncertain_write(self):
        page, endpoint = self.page_for("dispatcher", "unknown_unchanged")
        form = self.form(page, "Отложить заявку")
        reason = form.get_by_role("textbox", name="Причина", exact=True)
        reason.fill("Синтетическая причина отложенного перехода")
        requests = []

        def drop_request(route):
            requests.append(route.request.post_data_json)
            route.abort()

        page.route(endpoint + "/defer", drop_request)
        form.get_by_role("button", name="Подтвердить", exact=True).click()
        feedback = self.panel(page).get_by_role("alert").filter(has_text="Не удалось подтвердить результат")
        expect(feedback).to_be_visible()
        with page.expect_response(lambda response: response.url == endpoint and response.request.method == "GET"):
            self.action(page, "Проверить состояние").click()
        self.expect_status(page, "accepted", "Принято")
        expect(self.action(page, "Проверить состояние")).to_be_visible()
        expect(form.get_by_role("button", name="Подтвердить", exact=True)).to_be_disabled()
        expect(reason).to_have_value("Синтетическая причина отложенного перехода")

        login = page.request.post(f"{ORIGIN}/api/auth/admin/login", form=ACCOUNTS["dispatcher"])
        self.assertEqual(login.status, 200)
        headers = {"Authorization": "Bearer " + login.json()["access_token"]}
        assigned = page.request.patch(endpoint + "/executor", headers=headers,
                                      data={"executor_id": ACCOUNTS["workflow"]["actors"]["worker"]})
        self.assertEqual(assigned.status, 200)
        with page.expect_response(lambda response: response.url == endpoint and response.request.method == "GET"):
            self.action(page, "Проверить состояние").click()
        self.expect_status(page, "assigned", "Назначено")
        expect(self.panel(page).get_by_role("alert").filter(
            has_text="В истории есть другое изменение."
        )).to_be_visible()
        expect(self.action(page, "Проверить состояние")).to_be_visible()
        expect(form.get_by_role("button", name="Подтвердить", exact=True)).to_be_disabled()
        expect(reason).to_have_value("Синтетическая причина отложенного перехода")
        self.assertEqual(requests, [{"comment": "Синтетическая причина отложенного перехода"}])

    def test_two_open_hotline_cards_do_not_overwrite_winner(self):
        first, endpoint = self.page_for("hotline", "hotline_race")
        second, _ = self.page_for("peer_hotline", "hotline_race")
        first_action = self.action(first, HOTLINE)
        second_action = self.action(second, HOTLINE)
        expect(second_action).to_be_visible()
        writes = []
        second.on("request", lambda request: writes.append(request.url) if request.method == "PATCH" else None)
        winner = self.patch_from(first, endpoint + "/start-remote-work", first_action)
        self.assertEqual(winner["current_executor_id"], ACCOUNTS["workflow"]["actors"]["hotline"])
        self.expect_status(first, "at_work", "В работе")
        second_action.click()
        expect(self.panel(second).get_by_role("alert")).to_contain_text("Состояние заявки изменилось")
        expect(self.action(second, "Проверить состояние")).to_be_visible()
        self.action(second, "Проверить состояние").click()
        self.expect_status(second, "at_work", "В работе")
        expect(second_action).to_have_count(0)
        self.assertEqual(writes, [], "A known stale card must not send a second workflow PATCH")

    def test_retrospective_duration_moves_assigned_ticket_to_review(self):
        page, endpoint = self.page_for("recorder", "retrospective")
        form = self.form(page, "Зарегистрировать выполненную работу")
        form.get_by_role("radio", name="Длительность", exact=True).check()
        form.get_by_role("spinbutton", name="Минуты", exact=True).fill("40")
        completed = self.confirm(page, form, endpoint + "/complete-work-retroactively")
        self.expect_status(page, "ready_for_review", "Ожидает проверки")
        work = completed["statuses"][-2]
        self.assertEqual((work["status"], work["duration"]), ("at_work", "PT40M"))
        self.assertEqual(work["actor_id"], ACCOUNTS["workflow"]["actors"]["recorder"])

    def test_retrospective_interval_rejects_clock_gap_and_preserves_entered_times(self):
        page, endpoint = self.page_for("recorder", "retrospective_interval", timezone="America/New_York")
        form = self.form(page, "Зарегистрировать выполненную работу")
        start = form.get_by_label("Начало")
        finish = form.get_by_label("Окончание")
        start.fill("2020-03-08T02:15")
        finish.fill("2020-03-08T03:40")
        writes = []
        page.on("request", lambda request: writes.append(request.url) if request.method == "PATCH" else None)
        form.get_by_role("button", name="Подтвердить", exact=True).click()
        expect(start).to_be_focused()
        expect(start).to_have_attribute("aria-invalid", "true")
        self.assertEqual(writes, [])
        start.fill("2020-03-08T01:45")
        completed = self.confirm(page, form, endpoint + "/complete-work-retroactively")
        self.expect_status(page, "ready_for_review", "Ожидает проверки")
        work = completed["statuses"][-2]
        self.assertEqual(work["actual_started_at"], "2020-03-08T06:45:00Z")
        self.assertEqual(work["actual_finished_at"], "2020-03-08T07:40:00Z")
        self.assertEqual(writes, [endpoint + "/complete-work-retroactively"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("credentials", type=Path, help="private credentials file printed by --serve-i3")
    parser.add_argument("tests", nargs="*", help="optional unittest names")
    options = parser.parse_args()
    credentials = options.credentials.resolve()
    if (credentials.parent.parent != ROOT or not credentials.parent.name.startswith(".qa-contract-") or
            not (credentials.parent / "test.sqlite3").is_file() or credentials.name != "credentials.json"):
        parser.error("use the disposable loopback fixture credentials")
    ACCOUNTS = json.loads(credentials.read_text(encoding="utf-8"))
    if (not os.environ.get("BACKEND_ROOT") or not os.environ.get("BACKEND_SHA") or
            ACCOUNTS.get("backend") != {"root": str(Path(os.environ["BACKEND_ROOT"]).resolve()), "sha": os.environ["BACKEND_SHA"]}):
        parser.error("fixture must match explicit BACKEND_ROOT and BACKEND_SHA")
    if not isinstance(ACCOUNTS.get("workflow"), dict):
        parser.error("use credentials from --serve-i3")
    unittest.main(argv=[__file__, *options.tests], verbosity=2)
