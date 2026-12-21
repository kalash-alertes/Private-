"""Vérifie le thème commun, les contrastes et les pages responsives sur données synthétiques, sans réseau réel."""

import os
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from backend.features.incidents import service as incidents_service
from backend.features.incidents.schemas import IncidentCreationRequest
from backend.features.playbooks import service as playbooks_service
from tests.synthetic_data import build_synthetic_playbook_request, store_synthetic_source_log

playwright_api = pytest.importorskip("playwright.sync_api")


@pytest.fixture(scope="module")
def theme_browser():
    """Ouvre Chromium ou le canal installé demandé ; ignore les tests si Chromium n'est pas disponible."""
    with playwright_api.sync_playwright() as playwright:
        channel = os.environ.get("PLAYWRIGHT_BROWSER_CHANNEL")
        if not channel and not Path(playwright.chromium.executable_path).exists():
            pytest.skip("Chromium Playwright non installé")
        browser = playwright.chromium.launch(channel=channel)
        yield browser
        browser.close()


@pytest.mark.parametrize("width", [1440, 390, 320])
@pytest.mark.parametrize("theme", ["light", "dark"])
def test_common_theme_keeps_pages_readable_and_controls_accessible(
    theme_browser, web_client, database_session, width, theme,
) -> None:
    storage = store_synthetic_source_log(database_session)
    incident = incidents_service.create_incident_from_source_log(
        database_session, IncidentCreationRequest(log_id=storage.source_log_id)
    )
    playbook = playbooks_service.create_playbook(database_session, build_synthetic_playbook_request())
    database_session.rollback()
    paths = [
        "/", "/alertes", f"/alertes/{storage.source_log_id}", "/incidents", f"/incidents/{incident.id}",
        "/logs-bruts", "/journaux", "/parametres/reponse-incidents", "/parametres/playbooks",
        "/parametres/playbooks/nouveau", f"/parametres/playbooks/{playbook.id}/modifier",
        "/parametres/journal-audit", "/parametres/clients", "/parametres/utilisateurs", "/page-inconnue",
    ]
    page = theme_browser.new_page(viewport={"width": width, "height": 900}, reduced_motion="reduce")
    page.add_init_script(f"localStorage.setItem('fAnalyzerInterfaceTheme', '{theme}');")

    def serve_test_response(route):
        address = urlsplit(route.request.url)
        if address.netloc != "theme.test":
            route.abort()
            return
        response = web_client.get(address.path + (f"?{address.query}" if address.query else ""))
        route.fulfill(status=response.status_code, content_type=response.headers["content-type"], body=response.content)

    page.route("**/*", serve_test_response)
    try:
        for path in paths:
            response = page.goto(f"http://theme.test{path}")
            assert response.status == (404 if path == "/page-inconnue" else 200), path
            measurements = page.evaluate("""() => {
              const sample = selector => {
                const element = document.querySelector(selector);
                return element ? getComputedStyle(element) : null;
              };
              return {
                overflow: document.documentElement.scrollWidth - document.documentElement.clientWidth,
                bodyFont: parseFloat(sample('body').fontSize),
                textFont: parseFloat(sample('.page-heading p, .error-card p').fontSize),
                buttons: [...document.querySelectorAll('.button')].filter(element => element.getClientRects().length)
                  .map(element => ({height: element.getBoundingClientRect().height,
                    font: parseFloat(getComputedStyle(element).fontSize)})),
                primary: sample('.button-primary') ? {
                  text: sample('.button-primary').color, background: sample('.button-primary').backgroundColor
                } : null
              };
            }""")
            assert measurements["overflow"] <= 1, (width, path, measurements)
            assert measurements["bodyFont"] >= 15 and measurements["textFont"] >= 15, path
            assert page.locator("html").get_attribute("data-theme") == theme
            assert all(button["height"] >= 36 and button["font"] >= 13 for button in measurements["buttons"]), path
            if measurements["primary"]:
                assert contrast_ratio(
                    measurements["primary"]["text"], measurements["primary"]["background"]
                ) >= 4.5, path
            if path == "/":
                icon_contrasts = page.locator(".stat-icon").evaluate_all("""elements => elements.map(element => ({
                  text: getComputedStyle(element.querySelector('svg')).color,
                  background: getComputedStyle(element).backgroundColor
                }))""")
                assert all(contrast_ratio(icon["text"], icon["background"]) >= 3 for icon in icon_contrasts)
            if path == "/" and width > 900:
                # Grand écran : ni croix de fermeture du menu, ni bouton ☰ (réservés au menu escamotable).
                assert page.locator(".sidebar-close").is_hidden() and page.locator(".mobile-menu").is_hidden()
            if path == "/" and width <= 390:
                assert page.locator(".global-search").is_visible()
                page.locator(".mobile-menu").click()
                assert page.locator("#sidebar-toggle").is_checked()
                page.locator('.sidebar .nav-item[href="/alertes"]').click()
                assert page.url == "http://theme.test/alertes"
    finally:
        page.close()


@pytest.mark.parametrize("width", [320, 1440])
@pytest.mark.parametrize("theme", ["light", "dark"])
def test_alert_type_dropdowns_work_without_javascript(theme_browser, web_client, database_session, width, theme) -> None:
    for index, event_type in enumerate(["vpn", "vpn", "forward"]):
        store_synthetic_source_log(
            database_session, identifier_suffix=f"group-{index}", event_type=event_type,
        )
    database_session.rollback()
    page = theme_browser.new_page(viewport={"width": width, "height": 900}, java_script_enabled=False)

    def serve_group_page(route):
        address = urlsplit(route.request.url)
        if address.netloc != "groups.test":
            route.abort()
            return
        response = web_client.get(address.path)
        route.fulfill(status=response.status_code, content_type=response.headers["content-type"], body=response.content)

    page.route("**/*", serve_group_page)
    try:
        page.goto("http://groups.test/alertes")
        page.locator("html").evaluate("(element, theme) => element.dataset.theme = theme", theme)
        vpn_group = page.locator(".alert-type-group").filter(has=page.locator(".alert-type-name", has_text="vpn"))
        assert page.locator(".alert-type-group").count() == 2
        assert not vpn_group.locator("table").is_visible()
        vpn_group.locator("summary").focus()
        page.keyboard.press("Enter")
        assert vpn_group.locator("table").is_visible()
        assert vpn_group.locator("tbody tr").count() == 2
        assert vpn_group.locator('a[href^="/alertes/"]').count() == 2
        assert vpn_group.locator('form[action="/incidents"]').count() == 2
        hierarchy = vpn_group.evaluate("""group => {
          const header = getComputedStyle(group.querySelector('summary'));
          const title = getComputedStyle(group.querySelector('.alert-type-name'));
          const log = getComputedStyle(group.querySelector('.incident-title'));
          return {
            titleFont: parseFloat(title.fontSize), logFont: parseFloat(log.fontSize),
            titleWeight: Number(title.fontWeight), logWeight: Number(log.fontWeight),
            headerBackground: header.backgroundColor, contentBackground: getComputedStyle(group).backgroundColor,
            separation: parseFloat(getComputedStyle(group).marginBottom),
            indentation: parseFloat(getComputedStyle(group.querySelector('.table-scroll')).marginLeft)
          };
        }""")
        assert hierarchy["titleFont"] >= hierarchy["logFont"] + 4
        assert hierarchy["titleWeight"] > hierarchy["logWeight"]
        assert hierarchy["headerBackground"] != hierarchy["contentBackground"]
        assert hierarchy["separation"] >= 12 and hierarchy["indentation"] >= 12
        forward_group = page.locator(".alert-type-group").filter(
            has=page.locator(".alert-type-name", has_text="forward"),
        )
        assert not forward_group.locator("table").is_visible()
        assert page.evaluate(
            "document.documentElement.scrollWidth - document.documentElement.clientWidth"
        ) <= 1
        vpn_group.locator("summary").click()
        assert not vpn_group.locator("table").is_visible()
    finally:
        page.close()


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_sidebar_is_navy_with_a_readable_orange_active_item(theme_browser, web_client, theme) -> None:
    """Charte Intell_Fanalyzer : menu bleu nuit dans les deux modes, élément actif orange lisible, cartes opaques."""
    page = theme_browser.new_page()
    page.add_init_script(f"localStorage.setItem('fAnalyzerInterfaceTheme', '{theme}');")

    def serve_local_file(route):
        address = urlsplit(route.request.url)
        if address.netloc != "theme.test":
            route.abort()
            return
        result = web_client.get(address.path)
        route.fulfill(status=result.status_code, content_type=result.headers["content-type"], body=result.content)

    page.route("**/*", serve_local_file)
    try:
        page.goto("http://theme.test/")
        styles = page.evaluate("""() => {
          const sidebar = getComputedStyle(document.querySelector('.sidebar'));
          const item = getComputedStyle(document.querySelector('.sidebar .nav-item:not(.active)'));
          const active = getComputedStyle(document.querySelector('.sidebar .nav-item.active'));
          const card = getComputedStyle(document.querySelector('.stat-card'));
          return {sidebar: sidebar.backgroundColor, itemText: item.color, activeText: active.color,
                  activeImage: active.backgroundImage, cardBackground: card.backgroundColor, cardText: card.color,
                  footer: document.querySelectorAll('.page-footer').length};
        }""")
        assert styles["sidebar"] == "rgb(15, 22, 35)"
        assert contrast_ratio(styles["itemText"], styles["sidebar"]) >= 4.5
        assert "linear-gradient" in styles["activeImage"] and styles["activeText"] == "rgb(255, 255, 255)"
        assert contrast_ratio(styles["cardText"], styles["cardBackground"]) >= 4.5
        assert styles["footer"] == 0
    finally:
        page.close()


def contrast_ratio(text_color: str, background_color: str) -> float:
    """Calcule le contraste WCAG de deux couleurs CSS rgb opaques."""
    def luminance(css_color: str) -> float:
        channels = [int(channel.strip()) / 255 for channel in css_color.removeprefix("rgb(").removesuffix(")").split(",")]
        linear_channels = [channel / 12.92 if channel <= .04045 else ((channel + .055) / 1.055) ** 2.4 for channel in channels]
        return sum(channel * weight for channel, weight in zip(linear_channels, [.2126, .7152, .0722]))

    first, second = sorted((luminance(text_color), luminance(background_color)))
    return (second + .05) / (first + .05)


def test_theme_toggle_persists_across_pages_and_works_without_storage(theme_browser, web_client) -> None:
    page = theme_browser.new_page()

    def serve_theme_page(route):
        address = urlsplit(route.request.url)
        if address.netloc != "theme.test":
            route.abort()
            return
        response = web_client.get(address.path)
        route.fulfill(status=response.status_code, content_type=response.headers["content-type"], body=response.content)

    page.route("**/*", serve_theme_page)
    try:
        page.goto("http://theme.test/")
        light_background = page.locator("body").evaluate("(element) => getComputedStyle(element).backgroundColor")
        toggle = page.get_by_role("button", name="Activer le mode sombre")
        toggle.focus()
        page.keyboard.press("Enter")
        assert page.locator("html").get_attribute("data-theme") == "dark"
        assert page.locator("body").evaluate("(element) => getComputedStyle(element).backgroundColor") != light_background
        assert page.get_by_role("button", name="Activer le mode clair").get_attribute("aria-pressed") == "true"
        page.goto("http://theme.test/alertes")
        assert page.locator("html").get_attribute("data-theme") == "dark"
        page.reload()
        assert page.locator("html").get_attribute("data-theme") == "dark"
        page.goto("http://theme.test/page-inconnue")
        page.get_by_role("button", name="Activer le mode clair").click()
        assert page.locator("html").get_attribute("data-theme") == "light"
        assert page.evaluate("localStorage.getItem('fAnalyzerInterfaceTheme')") == "light"
        page.evaluate("""() => {
          Storage.prototype.setItem = () => { throw new Error('Stockage bloqué pour le test'); };
        }""")
        page.get_by_role("button", name="Activer le mode sombre").click()
        assert page.locator("html").get_attribute("data-theme") == "dark"
        assert "non mémorisé" in page.locator("#application-theme-toggle").get_attribute("title")
    finally:
        page.close()


def test_theme_button_is_hidden_without_javascript(theme_browser, web_client) -> None:
    page = theme_browser.new_page(java_script_enabled=False)
    page.route("**/*", lambda route: route.fulfill(
        content_type="text/html", body=web_client.get("/").text,
    ) if route.request.url == "http://theme.test/" else route.abort())
    try:
        page.goto("http://theme.test/")
        assert page.locator("#application-theme-toggle").is_hidden()
        assert page.locator(".page-heading h1").is_visible()
    finally:
        page.close()
