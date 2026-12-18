"""Description d'un log à partir de ses champs. Formes de logs reprises de FortiGate, valeurs anonymisées."""

import pytest

from backend.features.source_logs.source_log_event_description import describe_source_log_event


def read_details(raw_fields) -> dict[str, str]:
    return {detail.libelle: detail.valeur for detail in describe_source_log_event(raw_fields).precisions}


def test_vpn_error_is_named_by_logdesc_with_its_status_and_reason() -> None:
    raw_fields = {
        "type": "event", "subtype": "vpn", "logdesc": "IPsec phase 1 error", "msg": "IPsec phase 1 error",
        "action": "negotiate", "status": "negotiate_error", "reason": "peer SA proposal not match local policy",
        "user": "N/A", "remip": "192.0.2.10", "locip": "198.51.100.1",
    }

    assert describe_source_log_event(raw_fields).titre == "IPsec phase 1 error"
    # `msg` identique au titre et utilisateur « N/A » : non répétés.
    assert read_details(raw_fields) == {
        "Statut": "negotiate_error",
        "Raison": "peer SA proposal not match local policy",
        "Action": "negotiate",
        "Source": "192.0.2.10",
        "Destination": "198.51.100.1",
    }


@pytest.mark.parametrize("raw_fields, expected_title", [
    ({"action": "deny", "policyid": 0}, "Trafic refusé par la politique (policy violation)"),
    ({"action": "ip-conn"}, "Échec de connexion IP"),
    ({"action": "client-rst"}, "Action : client-rst"),
    ({"attack": "Test.Signature", "msg": "detail", "action": "dropped"}, "Test.Signature"),
    ({"msg": "Fichier bloqué"}, "Fichier bloqué"),
    ({"logdesc": " ", "msg": "N/A"}, None),
    ({}, None),
    (None, None),
])
def test_title_uses_the_first_field_that_names_the_event(raw_fields, expected_title) -> None:
    assert describe_source_log_event(raw_fields).titre == expected_title


def test_nested_or_numeric_values_do_not_break_the_description() -> None:
    assert describe_source_log_event({"logdesc": {"a": 1}, "msg": ["b"], "action": 7}).titre == "Action : 7"
