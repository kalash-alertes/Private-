"""Résume en clair l'événement décrit par un log FortiGate, à partir de ses seuls champs d'origine.

Champs retenus après lecture de vrais logs de l'équipe :
- logs `event` (vpn, system, user...) : `logdesc` nomme l'événement (« IPsec phase 1 error », « SSL VPN login fail ») ;
- logs `utm` : `attack` (signature IPS) ou `virus` nomme la menace, sinon `msg` ;
- logs `traffic` : aucun champ ne nomme l'événement, seul `action` dit ce qui s'est passé.

Rien n'est déduit ni corrélé : un log d'échec de connexion reste un échec de connexion, il n'est jamais déclaré
« brute force » ici.
"""

from typing import Any

from backend.features.source_logs.schemas import SourceLogEventDescription, SourceLogEventDetail

EVENT_TITLE_FIELDS = ("logdesc", "attack", "virus", "msg")

# Valeurs de `action` illisibles ou trop courtes pour servir de titre ; les autres sont affichées telles quelles.
TRAFFIC_ACTION_TITLES = {
    "deny": "Trafic refusé par la politique (policy violation)",
    "ip-conn": "Échec de connexion IP",
}

# (champ du log, libellé affiché), dans l'ordre d'affichage.
EVENT_DETAIL_FIELDS = (
    ("status", "Statut"),
    ("reason", "Raison"),
    ("action", "Action"),
    ("msg", "Message"),
    ("user", "Utilisateur"),
    ("policyname", "Politique"),
    ("service", "Service"),
)
# Les logs VPN utilisent `remip` / `locip` au lieu de `srcip` / `dstip`.
SOURCE_ADDRESS_FIELDS = ("srcip", "remip")
DESTINATION_ADDRESS_FIELDS = ("dstip", "locip")

# FortiGate remplit les champs sans objet avec ces valeurs.
MEANINGLESS_FIELD_VALUES = {"", "n/a", "none", "undefined", "not-applicable"}


def describe_source_log_event(raw_fields: dict[str, Any] | None) -> SourceLogEventDescription:
    """Retourne le titre de l'événement (None si aucun champ ne le nomme) et ses précisions, sans répétition."""
    raw_fields = raw_fields or {}
    title = _read_first_meaningful_field(raw_fields, EVENT_TITLE_FIELDS)
    displayed_values = {title.casefold()} if title else set()
    if title is None:
        action = _read_meaningful_field(raw_fields, "action")
        if action is not None:
            title = TRAFFIC_ACTION_TITLES.get(action.casefold(), f"Action : {action}")
            # Sans traduction, l'action est déjà visible dans le titre.
            if action.casefold() not in TRAFFIC_ACTION_TITLES:
                displayed_values.add(action.casefold())

    details = []
    for field_name, label in EVENT_DETAIL_FIELDS:
        value = _read_meaningful_field(raw_fields, field_name)
        # `msg` répète souvent `logdesc` à la casse près.
        if value is None or value.casefold() in displayed_values:
            continue
        displayed_values.add(value.casefold())
        details.append(SourceLogEventDetail(libelle=label, valeur=value))
    for field_names, label in ((SOURCE_ADDRESS_FIELDS, "Source"), (DESTINATION_ADDRESS_FIELDS, "Destination")):
        address = _read_first_meaningful_field(raw_fields, field_names)
        if address is not None:
            details.append(SourceLogEventDetail(libelle=label, valeur=address))
    return SourceLogEventDescription(titre=title, precisions=details)


def _read_first_meaningful_field(raw_fields: dict[str, Any], field_names: tuple[str, ...]) -> str | None:
    for field_name in field_names:
        value = _read_meaningful_field(raw_fields, field_name)
        if value is not None:
            return value
    return None


def _read_meaningful_field(raw_fields: dict[str, Any], field_name: str) -> str | None:
    value = raw_fields.get(field_name)
    if value is None or isinstance(value, (dict, list)):
        return None
    text = str(value).strip()
    return None if text.casefold() in MEANINGLESS_FIELD_VALUES else text
