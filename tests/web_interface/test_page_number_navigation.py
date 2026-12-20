"""Accès direct à une page de liste en tapant son numéro (`?page=`)."""

import re

import pytest

from backend.features.import_runs import service as import_runs_service
from backend.features.source_logs import service as source_logs_service
from tests.synthetic_data import build_synthetic_new_source_log, store_synthetic_source_log
from web_interface.page_number_navigation import compute_page_offset


def test_requested_page_number_takes_priority_over_offset() -> None:
    assert compute_page_offset(None, 50, 25) == 50
    assert compute_page_offset(1, 50, 25) == 0
    assert compute_page_offset(4, 0, 25) == 75


def test_typed_page_number_opens_that_page_of_the_group_and_keeps_filters(web_client, database_session) -> None:
    for index in range(52):
        store_synthetic_source_log(database_session, identifier_suffix=f"vpn-{index:02}", event_type="vpn & co")
    database_session.rollback()

    page = web_client.get("/alertes", params={"groupe": "vpn & co", "criticite": "critique", "page": 3}).text

    assert '<details class="alert-type-group" data-alert-type-group open>' in page
    assert page.count('class="incident-title"') == 2
    form = re.search(r'<form class="page-number-form".*?</form>', page, re.S).group(0)
    assert 'name="groupe" value="vpn &amp; co"' in form and 'name="criticite" value="critique"' in form
    assert 'max="3" value="3"' in form


@pytest.mark.parametrize("page_url", ["/alertes", "/incidents", "/journaux", "/parametres/journal-audit"])
def test_every_paginated_page_accepts_a_page_number(web_client, page_url) -> None:
    assert web_client.get(f"{page_url}?page=2").status_code == 200
    for invalid_page_number in ("0", "-1", "abc", "99999999999999999999"):
        assert web_client.get(f"{page_url}?page={invalid_page_number}").status_code == 422


def test_import_runs_page_number_skips_previous_pages(web_client, database_session) -> None:
    for _ in range(27):
        import_runs_service.start_import_run(database_session)
    database_session.rollback()

    assert "Affichage de <strong>2</strong> sur <strong>27</strong>" in web_client.get("/journaux?page=2").text


def test_alert_row_says_what_the_log_is_about(web_client, database_session) -> None:
    import_run = import_runs_service.start_import_run(database_session)
    source_log = build_synthetic_new_source_log(import_run.id, event_type="vpn").model_copy(
        update={"donnees_brutes": {"logdesc": "SSL VPN login fail", "reason": "<b>bad_password</b>"}}
    )
    source_logs_service.store_source_log_if_new(database_session, source_log)
    database_session.rollback()

    page = web_client.get("/alertes").text

    assert '<div class="incident-title">SSL VPN login fail</div>' in page
    assert "Raison : <strong>&lt;b&gt;bad_password&lt;/b&gt;</strong>" in page
