"""Page Alertes sans rechargement : fragments d'une rubrique et du log original, compteurs lus dans le backend."""

import re
from uuid import uuid4

from backend.core.settings import get_application_settings
from backend.features.import_runs import service as import_runs_service
from backend.features.source_logs import service as source_logs_service
from tests.synthetic_data import build_synthetic_new_source_log, store_synthetic_source_log
from web_interface import backend_gateway


def test_group_fragment_returns_only_the_requested_page_of_that_type(web_client, database_session) -> None:
    for index in range(27):
        store_synthetic_source_log(database_session, identifier_suffix=f"vpn-{index:02}", event_type="vpn & co")
    store_synthetic_source_log(database_session, identifier_suffix="autre", event_type="forward")
    database_session.rollback()

    fragment = web_client.get("/alertes/groupe", params={"groupe": "vpn & co", "page": 2}).text

    # Uniquement le contenu de la rubrique : ni mise en page, ni autre type.
    assert "<html" not in fragment and "sidebar" not in fragment
    assert fragment.count('class="incident-title"') == 2
    assert "Affichage de <strong>2</strong> sur <strong>27</strong>" in fragment
    assert 'href="/alertes?groupe=vpn+%26+co&offset=0"' in fragment
    form = re.search(r'<form class="page-number-form".*?</form>', fragment, re.S).group(0)
    assert 'name="groupe" value="vpn &amp; co"' in form and 'value="2"' in form


def test_group_fragment_validates_its_parameters(web_client) -> None:
    assert web_client.get("/alertes/groupe").status_code == 422
    assert web_client.get("/alertes/groupe?groupe=vpn&offset=-1").status_code == 422
    assert web_client.get("/alertes/groupe?groupe=vpn&criticite=inconnue").status_code == 422
    assert "Aucune alerte sur cette page." in web_client.get("/alertes/groupe?groupe=absent").text


def test_original_log_link_opens_the_side_panel_fragment(web_client, database_session) -> None:
    import_run = import_runs_service.start_import_run(database_session)
    storage = source_logs_service.store_source_log_if_new(
        database_session,
        build_synthetic_new_source_log(import_run.id, event_type="vpn").model_copy(
            update={"donnees_brutes": {"logdesc": "SSL VPN login fail", "user": "<script>x</script>"}}
        ),
    )
    database_session.rollback()
    preview_url = f"/alertes/{storage.source_log_id}/apercu"

    page = web_client.get("/alertes").text
    preview = web_client.get(preview_url).text

    assert f'data-log-preview-url="{preview_url}"' in page and 'id="alert-log-drawer"' in page
    assert "alerts_page.js" in page
    assert "<html" not in preview and 'data-drawer-title="SSL VPN login fail"' in preview
    assert f'href="/alertes/{storage.source_log_id}"' in preview
    assert "<script>x</script>" not in preview and "&lt;script&gt;" in preview
    assert web_client.get(f"/alertes/{uuid4()}/apercu").status_code == 404


def test_alert_counters_come_from_the_backend_process(web_client, monkeypatch) -> None:
    from backend.features.raw_syslog_feed import service as raw_feed_service

    monkeypatch.setenv("APP_IS_IN_DEMO", "false")
    get_application_settings.cache_clear()
    backend_statistics = raw_feed_service.read_raw_syslog_statistics(get_application_settings())
    backend_statistics.est_a_l_ecoute = True
    calls = []
    monkeypatch.setattr(backend_gateway, "read_raw_syslog_statistics", lambda: calls.append(1) or backend_statistics)
    try:
        page = web_client.get("/alertes").text
    finally:
        get_application_settings.cache_clear()

    assert calls and "les compteurs ne progressent pas" not in page


def test_backend_exposes_reception_statistics(api_client) -> None:
    response = api_client.get("/logs-bruts/statistiques")

    assert response.status_code == 200
    assert {"est_a_l_ecoute", "nb_messages_lisibles", "repartition_par_niveau"} <= response.json().keys()


def test_static_files_are_revalidated_so_updates_show_up(web_client) -> None:
    response = web_client.get("/static/js/alerts_page.js")

    assert response.status_code == 200 and response.headers["cache-control"] == "no-cache"
    assert web_client.get(
        "/static/js/alerts_page.js", headers={"If-None-Match": response.headers["etag"]}
    ).status_code == 304
