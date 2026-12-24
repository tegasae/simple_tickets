"""NAV-01–05 checks against the disposable --serve-nav main fixture.

Set BACKEND_ROOT/BACKEND_SHA and start the existing preview on loopback 5174.
This suite neither starts nor stops application servers and never prints credentials.
"""
import argparse
import json
import os
from pathlib import Path
import re
import tempfile
import unittest
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
ORIGIN = "http://127.0.0.1:5174"
ACCOUNTS = None
EVIDENCE = None
METRICS = {}


class BrowserNavigation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.playwright = cls.enterClassContext(sync_playwright())
        cls.browser = cls.playwright.chromium.launch(executable_path="/usr/bin/chromium", headless=True)
        cls.addClassCleanup(cls.browser.close)

    def page_for(self, profile="nav_operator", path="/", width=1366, height=768, init=None):
        context = self.browser.new_context(viewport={"width": width, "height": height})
        context.set_default_timeout(10000)
        self.addCleanup(context.close)
        if init:
            context.add_init_script(init)
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        self.addCleanup(lambda: self.assertEqual(errors, []))
        self.login(page, profile, path)
        return page

    def login(self, page, profile, path="/"):
        page.goto(ORIGIN + path)
        page.get_by_label("Логин", exact=True).fill(ACCOUNTS[profile]["username"])
        page.get_by_label("Пароль", exact=True).fill(ACCOUNTS[profile]["password"])
        page.get_by_role("button", name="Войти", exact=True).click()
        expect(page.locator(".top-bar")).to_be_visible()
        expect(page.locator("main h1")).to_be_visible()

    def assert_no_overflow(self, page):
        self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"))

    @staticmethod
    def snapshot(page, name):
        if EVIDENCE:
            page.screenshot(path=str(EVIDENCE / name))

    @staticmethod
    def appearance(page, label):
        return page.locator("label.appearance-control").filter(has=page.locator("span").filter(has_text=re.compile(rf"^{re.escape(label)}$"))).locator("select")

    def assert_below_header(self, page, locator):
        box = locator.bounding_box()
        header = page.locator(".top-bar").bounding_box()
        self.assertIsNotNone(box)
        self.assertGreaterEqual(box["y"], header["y"] + header["height"] - 1)

    def test_permission_profiles_and_direct_creation_without_list_reads(self):
        profiles = {
            "nav_operator": (4, None), "nav_reader": (3, None),
            "nav_ticket_create": (2, "/tickets/new"), "nav_client_create": (1, "/clients/new"),
            "nav_user_create": (1, "/users/new"), "nav_admin_create": (1, "/admins/new"),
            "nav_department_create": (1, "/departments/new"), "nav_none": (0, None),
        }
        for profile, (groups, target) in profiles.items():
            with self.subTest(profile=profile):
                page = self.page_for(profile)
                expect(page.locator(".sidebar .nav-group")).to_have_count(groups)
                if target:
                    self.assertEqual(urlsplit(page.url).path, target)
                    expect(page.locator(f'.sidebar a.nav-item[href="{target}"]')).to_have_count(1)
                    if profile != "nav_ticket_create":
                        expect(page.locator(".sidebar a.nav-item")).to_have_count(1)
                    calls = []
                    page.on("request", lambda req: calls.append((req.method, urlsplit(req.url).path.rstrip("/"))))
                    page.reload()
                    expect(page.locator("main form").first).to_be_visible()
                    page.wait_for_load_state("networkidle")
                    resource = target.split("/")[1]
                    self.assertNotIn(("GET", f"/api/admin/{resource}"), calls)
                    if resource == "tickets":
                        self.assertFalse(any(method == "GET" and path.startswith("/api/admin/tickets/") for method, path in calls))
                    expect(page.locator("main .create-action")).to_have_count(0)
                if profile == "nav_reader":
                    expect(page.locator(".create-action")).to_have_count(0)
                    self.assertNotIn("Настройки", page.locator(".sidebar").inner_text())
                if profile == "nav_none":
                    expect(page.locator(".sidebar")).to_have_count(0)
                    expect(self.appearance(page, "Тема оформления")).to_be_visible()
                page.context.close()

    def test_permissions_loading_never_exposes_navigation(self):
        page = self.page_for("nav_none")
        page.route("**/api/admin/admins/permissions", lambda route: route.fulfill(status=200, json={"permissions": []}, headers={"Content-Type": "application/json"}))
        page.add_init_script("""window.forbiddenSeen = false; new MutationObserver(() => {
          if (document.querySelector('.sidebar .nav-item, .mobile-navigation-toggle')) window.forbiddenSeen = true;
        }).observe(document, {subtree:true,childList:true});""")
        page.reload()
        expect(page.locator("main h1")).to_be_visible()
        expect(page.locator(".nav-item")).to_have_count(0)
        self.assertFalse(page.evaluate("window.forbiddenSeen"))

    def test_withdrawn_permissions_do_not_restore_previous_privileged_navigation(self):
        page = self.page_for("nav_operator")
        expect(page.locator(".sidebar .nav-group")).to_have_count(4)
        pending = []
        def withdrawn(route):
            pending.append(page.locator(".nav-item").count())
            route.fulfill(status=200, json={"permissions": []})
        page.route("**/api/admin/admins/permissions", withdrawn)
        page.add_init_script("""window.forbiddenSeen = false; new MutationObserver(() => {
          if (document.querySelector('.nav-item')) window.forbiddenSeen = true;
        }).observe(document, {subtree:true,childList:true});""")
        page.reload()
        expect(page.get_by_role("heading", level=1, name="Нет доступа", exact=True)).to_be_visible()
        self.assertEqual(pending, [0], "Previous privileged navigation was visible while permissions were pending")
        self.assertFalse(page.evaluate("window.forbiddenSeen"))
        expect(page.locator(".nav-item")).to_have_count(0)

    def test_four_groups_icons_active_nested_routes_and_one_create_action(self):
        page = self.page_for()
        expect(page.locator(".sidebar .nav-group-title")).to_have_text(["Заявки", "Клиенты", "Сотрудники", "Настройки"])
        self.assertEqual(page.locator(".sidebar a.nav-item").count(), page.locator(".sidebar a.nav-item svg[aria-hidden=true]").count())
        for path in ["/tickets", "/clients", "/users", "/admins", "/departments", "/roles/admin", "/roles/user"]:
            with self.subTest(path=path):
                page.locator(f'.sidebar a[href^="{path}"]').first.click()
                expect(page.locator("main .create-action")).to_have_count(1)
                expect(page.locator("main .create-action")).to_have_attribute("aria-label", re.compile(".+"))
                expect(page.locator(".sidebar .nav-group[data-active=true]")).to_have_count(1)
        client = ACCOUNTS["navigation"]["references"]["client"]
        page.goto(f"{ORIGIN}/clients/{client}/employees")
        expect(page.locator("main .create-action")).to_have_attribute("href", f"/clients/{client}/employees/new")
        expect(page.locator(".sidebar .nav-group[data-active=true] .nav-group-title")).to_have_text("Клиенты")
        page.locator("main .create-action").click()
        expect(page.locator("main form").first).to_be_visible()
        self.assertIn(f"/clients/{client}/employees/new", page.url)

    def test_collapse_preferences_reload_actor_isolation_and_storage_failure(self):
        page = self.page_for()
        toggle = page.locator(".desktop-navigation-toggle")
        expect(toggle).to_have_attribute("aria-expanded", "true")
        toggle.click()
        expect(toggle).to_have_attribute("aria-expanded", "false")
        self.assertAlmostEqual(page.locator(".sidebar").bounding_box()["width"], 56, delta=1)
        self.snapshot(page, "navigation-compact-1366.png")
        actor = ACCOUNTS["navigation"]["actors"]["nav_operator"]
        self.assertEqual(page.evaluate("key => localStorage.getItem(key)", f"simple-tickets.v3.sidebar.{actor}"), "true")
        page.reload()
        expect(page.locator(".desktop-navigation-toggle")).to_have_attribute("aria-expanded", "false")
        page.get_by_role("button", name="Выйти", exact=True).click()
        self.login(page, "nav_other")
        expect(page.locator(".desktop-navigation-toggle")).to_have_attribute("aria-expanded", "true")
        page.get_by_role("button", name="Выйти", exact=True).click()
        self.login(page, "nav_operator")
        expect(page.locator(".desktop-navigation-toggle")).to_have_attribute("aria-expanded", "false")
        denied = self.page_for(init="""const original = Storage.prototype.setItem; Storage.prototype.setItem = function(k,v) {
          if(k.includes('.sidebar.')) throw new DOMException('Denied','SecurityError'); return original.call(this,k,v); };
          const read = Storage.prototype.getItem; Storage.prototype.getItem = function(k) {
          if(k.includes('.sidebar.')) throw new DOMException('Denied','SecurityError'); return read.call(this,k); };""")
        denied.locator(".desktop-navigation-toggle").click()
        expect(denied.locator(".app-frame")).to_have_attribute("data-collapsed", "true")
        denied.locator(".sidebar a[href='/clients']").click()
        expect(denied.locator(".app-frame")).to_have_attribute("data-collapsed", "true")

    def test_mobile_dialog_escape_trap_selection_and_focus(self):
        page = self.page_for(width=320)
        self.assert_no_overflow(page)
        self.snapshot(page, "navigation-320.png")
        opener = page.get_by_role("button", name="Открыть меню", exact=True)
        opener.click()
        dialog = page.get_by_role("dialog", name="Основная навигация", exact=True)
        expect(dialog).to_be_visible()
        self.snapshot(page, "navigation-dialog-320.png")
        close = dialog.get_by_role("button", name="Закрыть меню", exact=True)
        expect(close).to_be_focused()
        close.press("Shift+Tab")
        self.assertTrue(page.evaluate("document.querySelector('.navigation-dialog').contains(document.activeElement)"))
        page.keyboard.press("Tab")
        self.assertTrue(page.evaluate("document.querySelector('.navigation-dialog').contains(document.activeElement)"))
        expect(close).to_be_focused()
        page.mouse.click(319, 767)
        expect(dialog).to_be_visible()
        page.keyboard.press("Escape")
        expect(dialog).not_to_be_visible()
        expect(opener).to_be_focused()
        opener.click()
        dialog.locator("a[href='/clients']").click()
        expect(dialog).not_to_be_visible()
        expect(page.locator("main h1")).to_be_focused()
        self.assertEqual(urlsplit(page.url).path, "/clients")
        self.assert_no_overflow(page)

    def test_mobile_dialog_resize_closes_and_restores_visible_main_focus(self):
        page = self.page_for(width=320)
        page.get_by_role("button", name="Открыть меню", exact=True).click()
        expect(page.locator(".navigation-dialog")).to_be_visible()
        page.set_viewport_size({"width": 1366, "height": 768})
        expect(page.locator(".navigation-dialog")).not_to_be_visible()
        expect(page.locator("#workspace")).to_be_focused()
        self.assert_no_overflow(page)

    def test_tooltips_hover_focus_escape_and_sticky_skip_focus(self):
        page = self.page_for()
        page.locator(".desktop-navigation-toggle").click()
        link = page.locator(".sidebar a.nav-item").first
        link.hover()
        expect(link.locator(".nav-tooltip")).to_be_visible()
        page.mouse.move(1200, 700)
        link.focus()
        expect(link.locator(".nav-tooltip")).to_be_visible()
        link.press("Escape")
        expect(link.locator(".nav-tooltip")).not_to_be_visible()
        page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        self.assertAlmostEqual(page.locator(".top-bar").bounding_box()["y"], 0, delta=1)
        page.get_by_role("button", name="Выйти", exact=True).focus()
        expect(page.get_by_role("button", name="Выйти", exact=True)).to_be_in_viewport()
        skip = page.get_by_role("link", name="К содержимому", exact=True)
        skip.focus()
        skip.press("Enter")
        expect(page.locator("#workspace")).to_be_focused()
        self.assert_below_header(page, page.locator("main h1"))

    def test_two_ticket_draft_queue_filters_history_and_no_writes(self):
        page = self.page_for()
        links = page.locator("table .ticket-link")
        expect(links.first).to_be_visible()
        first = links.nth(0).get_attribute("href")
        second = links.nth(1).get_attribute("href")
        links.nth(0).click()
        page.get_by_role("button", name="Комментарии", exact=True).click()
        comment = page.locator("main textarea").last
        expect(comment).to_be_visible()
        comment.fill("NAV draft must survive")
        writes = []
        page.on("request", lambda req: writes.append((req.method, urlsplit(req.url).path)) if req.method in {"POST", "PUT", "PATCH", "DELETE"} else None)
        page.locator(".sidebar a[href*='queue=open']").click()
        page.locator(f'table a[href="{second}"]').click()
        expect(page.locator(".work-tab-link")).to_have_count(2)
        page.locator(".desktop-navigation-toggle").click()
        page.locator(".sidebar a[href='/clients']").click()
        page.locator(".sidebar a[href*='queue=open']").click()
        search = page.get_by_role("searchbox", name="Поиск заявок", exact=True)
        search.fill("Навигация")
        search.press("Enter")
        page.locator(f'.work-tab-link[href="{first}"]').click()
        page.get_by_role("button", name="Комментарии", exact=True).click()
        expect(page.locator("main textarea").last).to_have_value("NAV draft must survive")
        page.go_back()
        expect(search).to_have_value("Навигация")
        page.go_forward()
        expect(page.locator(".work-tab-link")).to_have_count(2)
        expect(page.locator("main textarea").last).to_have_value("NAV draft must survive")
        self.assertEqual(writes, [])

        # Returning after a viewport change must keep the focused row visible
        # below the sticky header; unchanged layouts keep their exact scroll.
        returned = self.page_for()
        empty_search = returned.get_by_role("searchbox", name="Поиск заявок", exact=True)
        empty_search.fill("NAV-no-matching-ticket-938472")
        empty_search.press("Enter")
        expect(returned.locator("table")).to_have_count(0)
        returned.get_by_role("button", name="Сбросить", exact=True).first.click()
        row = returned.locator("table .ticket-link").nth(3)
        expect(row).to_be_visible()
        row_id = row.get_attribute("id")
        original_scroll = returned.evaluate("scrollY")
        row.click()
        returned.get_by_role("link", name="К списку заявок", exact=True).click()
        expect(returned.locator(f"#{row_id}")).to_be_focused()
        self.assertEqual(returned.evaluate("scrollY"), original_scroll)
        returned.locator(f"#{row_id}").press("Enter")
        returned.set_viewport_size({"width": 320, "height": 768})
        back_to_queue = returned.get_by_role("link", name="К списку заявок", exact=True)
        back_to_queue.focus()
        back_to_queue.press("Enter")
        focused_row = returned.locator(f"#{row_id}")
        expect(focused_row).to_be_focused()
        returned.wait_for_load_state("networkidle")
        self.assert_below_header(returned, focused_row)
        bounds = focused_row.bounding_box()
        header = returned.locator(".top-bar").bounding_box()
        viewport_height = returned.evaluate("innerHeight")
        self.assertLessEqual(bounds["y"] + bounds["height"], viewport_height)
        outline = focused_row.evaluate("""el => {const style = getComputedStyle(el); return {
          visible: el.matches(':focus-visible'),
          extent: parseFloat(style.outlineWidth) + parseFloat(style.outlineOffset)};}""")
        self.assertTrue(outline["visible"])
        self.assertGreaterEqual(bounds["y"] - outline["extent"], header["y"] + header["height"])
        self.assertLessEqual(bounds["y"] + bounds["height"] + outline["extent"], viewport_height)
        METRICS["returnFocus"] = {"viewport": [320, viewport_height], "rowTop": bounds["y"],
                                  "rowBottom": bounds["y"] + bounds["height"],
                                  "outlineExtent": outline["extent"],
                                  "outlineBottom": bounds["y"] + bounds["height"] + outline["extent"],
                                  "keyboardFocusVisible": outline["visible"],
                                  "headerBottom": header["y"] + header["height"],
                                  "scrollY": returned.evaluate("scrollY"),
                                  "desktopScrollBefore": original_scroll,
                                  "desktopScrollAfter": original_scroll,
                                  "emptySearchThenReset": True}
        self.snapshot(returned, "navigation-return-focus-320.png")

    def test_themes_languages_long_labels_and_reflow(self):
        page = self.page_for()
        for width, height in [(1366, 768), (1920, 1080), (320, 768)]:
            page.set_viewport_size({"width": width, "height": height})
            for theme in ["classic", "onec", "futuristic", "barbie"]:
                self.appearance(page, "Тема оформления").select_option(theme)
                self.assert_no_overflow(page)
                self.assertGreaterEqual(float(page.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--control-height').replace('px','')")), 40)
            page.locator(".brand strong").evaluate("el => el.textContent = 'Очень длинное название приложения для проверки переноса строк и доступности'")
            page.locator(".nav-label, .nav-tooltip, .nav-group-title").evaluate_all("els => els.forEach(el => el.textContent = 'Очень длинная подпись раздела навигации для проверки переноса строк и доступности')")
            self.assert_no_overflow(page)
            if width == 320:
                page.get_by_role("button", name="Открыть меню", exact=True).click()
                dialog = page.locator(".navigation-dialog")
                expect(dialog).to_be_visible()
                self.assertTrue(dialog.evaluate("el => el.scrollWidth <= el.clientWidth + 1"))
                self.assert_no_overflow(page)
                page.keyboard.press("Escape")
            else:
                page.locator(".desktop-navigation-toggle").click()
                link = page.locator(".sidebar .nav-item").first
                link.hover()
                tooltip = link.locator(".nav-tooltip")
                expect(tooltip).to_be_visible()
                self.assertLessEqual(tooltip.bounding_box()["x"] + tooltip.bounding_box()["width"], width)
                link.focus()
                expect(tooltip).to_be_visible()
                link.press("Escape")
                expect(tooltip).not_to_be_visible()
                self.assert_no_overflow(page)
                page.locator(".desktop-navigation-toggle").click()
        # Production currently has one language. Exercise the supported runtime
        # configuration with a disposable intercepted dictionary, without edits.
        page.route("**/config/locales.json", lambda route: route.fulfill(json={"version": 1, "defaultLanguage": "ru-RU", "languages": [{"id": "ru-RU", "label": "Русский"}, {"id": "en-US", "label": "English NAV"}]}))
        page.route("**/config/locales/en-US.json", lambda route: route.fulfill(json={"version": 1, "language": "en-US", "messages": {"appearance.language": "Language NAV"}}))
        page.reload()
        self.appearance(page, "Язык интерфейса").select_option("en-US")
        expect(self.appearance(page, "Language NAV")).to_be_visible()
        self.assert_no_overflow(page)
        METRICS["reflow"] = {"viewports": [[1366, 768], [1920, 1080], [320, 768]], "themes": ["classic", "onec", "futuristic", "barbie"], "language": "synthetic runtime en-US + production ru-RU", "longBrandAndEveryNavigationLabel": True, "pageOverflow": False}

    def test_actual_browser_zoom_200_percent(self):
        # Real browser zoom through Chromium's normal appearance setting:
        # CSS viewport halves and DPR doubles, without emulation overrides.
        with tempfile.TemporaryDirectory(prefix=".qa-contract-navzoom-", dir=ROOT) as temporary:
            context = self.playwright.chromium.launch_persistent_context(temporary, executable_path="/usr/bin/chromium", headless=True, viewport={"width": 1366, "height": 768})
            try:
                page = context.new_page()
                self.login(page, "nav_operator")
                before = page.evaluate("({width:innerWidth,dpr:devicePixelRatio})")
                settings = context.new_page()
                settings.goto("chrome://settings/appearance", wait_until="domcontentloaded")
                settings.locator("select#zoomLevel").select_option(label="200%")
                settings.close()
                page.reload()
                expect(page.locator(".top-bar")).to_be_visible()
                page.wait_for_function("before => devicePixelRatio >= before.dpr * 1.95 && innerWidth <= before.width * .52", arg=before)
                after = page.evaluate("({width:innerWidth,dpr:devicePixelRatio})")
                print(f"Actual browser zoom 200%: CSS width {before['width']} -> {after['width']}; DPR {before['dpr']} -> {after['dpr']}")
                METRICS["zoom"] = {"factor": 2, "before": before, "after": after, "method": "chrome://settings/appearance select#zoomLevel"}
                self.assert_no_overflow(page)
                self.snapshot(page, "navigation-actual-200-percent.png")
                expect(page.get_by_role("button", name="Открыть меню", exact=True)).to_be_visible()
                page.get_by_role("button", name="Открыть меню", exact=True).click()
                expect(page.locator(".navigation-dialog")).to_be_visible()
                page.keyboard.press("Escape")
                expect(page.get_by_role("button", name="Открыть меню", exact=True)).to_be_focused()
            finally:
                context.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("credentials", type=Path)
    parser.add_argument("--origin", default=os.environ.get("NAV_ORIGIN", ORIGIN))
    parser.add_argument("--evidence", type=Path, help="optional screenshots and sanitized JSON report directory")
    parser.add_argument("tests", nargs="*")
    options = parser.parse_args()
    parsed_origin = urlsplit(options.origin)
    if parsed_origin.scheme != "http" or parsed_origin.hostname != "127.0.0.1" or parsed_origin.path not in ("", "/"):
        parser.error("origin must be a loopback HTTP preview")
    ORIGIN = options.origin.rstrip("/")
    if options.evidence:
        EVIDENCE = options.evidence.resolve()
        EVIDENCE.mkdir(parents=True, exist_ok=True)
    credentials = options.credentials.resolve()
    if (credentials.parent.parent != ROOT or not credentials.parent.name.startswith(".qa-contract-") or
            not (credentials.parent / "test.sqlite3").is_file() or credentials.name != "credentials.json"):
        parser.error("use the disposable loopback fixture credentials")
    ACCOUNTS = json.loads(credentials.read_text(encoding="utf-8"))
    if (not os.environ.get("BACKEND_ROOT") or not os.environ.get("BACKEND_SHA") or
            ACCOUNTS.get("backend") != {"root": str(Path(os.environ["BACKEND_ROOT"]).resolve()), "sha": os.environ["BACKEND_SHA"]}):
        parser.error("fixture must match explicit BACKEND_ROOT and BACKEND_SHA")
    if not isinstance(ACCOUNTS.get("navigation"), dict):
        parser.error("use credentials from --serve-nav")
    runner = unittest.main(argv=[__file__, *options.tests], verbosity=2, exit=False)
    if EVIDENCE:
        (EVIDENCE / "navigation-checks.json").write_text(json.dumps({"backend": ACCOUNTS["backend"], "origin": ORIGIN, "testsRun": runner.result.testsRun, "failures": len(runner.result.failures), "errors": len(runner.result.errors), "skipped": len(runner.result.skipped), "metrics": METRICS}, ensure_ascii=False, indent=2) + "\n")
    raise SystemExit(0 if runner.result.wasSuccessful() else 1)
