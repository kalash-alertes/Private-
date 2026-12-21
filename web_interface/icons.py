"""Rendu des icônes SVG en ligne dans les gabarits : `{{ icon("shield_alert", 18) }}`.

Les formes viennent de `icon_shapes.py` (généré depuis la maquette) ; quelques icônes absentes de la maquette sont
déclarées ici. Le rendu est fait côté serveur : aucune bibliothèque JavaScript d'icônes n'est nécessaire.
"""

from html import escape

from markupsafe import Markup

from web_interface.icon_shapes import ICON_SHAPES_BY_NAME

# Icônes du jeu lucide (licence ISC) non utilisées par la maquette, nécessaires à cette interface.
ADDITIONAL_ICON_SHAPES_BY_NAME: dict[str, list[tuple[str, dict[str, str]]]] = {
    "settings": [
        (
            "path",
            {
                "d": "M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73"
                "l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73"
                "l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44"
                "a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39"
                "a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73"
                "l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z"
            },
        ),
        ("circle", {"cx": "12", "cy": "12", "r": "3"}),
    ],
    "arrow_left": [("path", {"d": "m12 19-7-7 7-7"}), ("path", {"d": "M19 12H5"})],
    # Assistant IA (lucide « sparkles », « send », « bot », « message-square-plus »).
    "sparkles": [
        (
            "path",
            {
                "d": "M9.937 15.5A2 2 0 0 0 8.5 14.063l-6.135-1.582a.5.5 0 0 1 0-.962L8.5 9.936A2 2 0 0 0 9.937 8.5"
                "l1.582-6.135a.5.5 0 0 1 .963 0L14.063 8.5A2 2 0 0 0 15.5 9.937l6.135 1.581a.5.5 0 0 1 0 .964"
                "L15.5 14.063a2 2 0 0 0-1.437 1.437l-1.582 6.135a.5.5 0 0 1-.963 0z"
            },
        ),
        ("path", {"d": "M20 3v4"}),
        ("path", {"d": "M22 5h-4"}),
        ("path", {"d": "M4 17v2"}),
        ("path", {"d": "M5 18H3"}),
    ],
    "send": [
        (
            "path",
            {
                "d": "M14.536 21.686a.5.5 0 0 0 .937-.024l6.5-19a.496.496 0 0 0-.635-.635l-19 6.5a.5.5 0 0 0-.024.937"
                "l7.93 3.18a2 2 0 0 1 1.112 1.11z"
            },
        ),
        ("path", {"d": "m21.854 2.147-10.94 10.939"}),
    ],
    "bot": [
        ("path", {"d": "M12 8V4H8"}),
        ("rect", {"width": "16", "height": "12", "x": "4", "y": "8", "rx": "2"}),
        ("path", {"d": "M2 14h2"}),
        ("path", {"d": "M20 14h2"}),
        ("path", {"d": "M15 13v2"}),
        ("path", {"d": "M9 13v2"}),
    ],
    "message_square_plus": [
        ("path", {"d": "M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"}),
        ("path", {"d": "M12 7v6"}),
        ("path", {"d": "M9 10h6"}),
    ],
    # Sous-menu « Historique » de l'assistant et bouton d'envoi rond (lucide « history », « arrow-up »).
    "history": [
        ("path", {"d": "M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"}),
        ("path", {"d": "M3 3v5h5"}),
        ("path", {"d": "M12 7v5l4 2"}),
    ],
    "arrow_up": [("path", {"d": "m5 12 7-7 7 7"}), ("path", {"d": "M12 19V5"})],
    # lucide « log-out » et « key-round » : déconnexion, changement de mot de passe.
    "log_out": [
        ("path", {"d": "M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"}),
        ("polyline", {"points": "16 17 21 12 16 7"}),
        ("line", {"x1": "21", "x2": "9", "y1": "12", "y2": "12"}),
    ],
    "key_round": [
        ("path", {"d": "M2.586 17.414A2 2 0 0 0 2 18.828V21a1 1 0 0 0 1 1h3a1 1 0 0 0 1-1v-1a1 1 0 0 1 1-1h1a1 1 0 0 0 1-1v-1a1 1 0 0 1 1-1h.172a2 2 0 0 0 1.414-.586l.814-.814a6.5 6.5 0 1 0-4-4z"}),
        ("circle", {"cx": "16.5", "cy": "7.5", "r": ".5", "fill": "currentColor"}),
    ],
    "user_plus": [
        ("path", {"d": "M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"}),
        ("circle", {"cx": "9", "cy": "7", "r": "4"}),
        ("line", {"x1": "19", "x2": "19", "y1": "8", "y2": "14"}),
        ("line", {"x1": "22", "x2": "16", "y1": "11", "y2": "11"}),
    ],
}

ALL_ICON_SHAPES_BY_NAME = {**ICON_SHAPES_BY_NAME, **ADDITIONAL_ICON_SHAPES_BY_NAME}


def render_icon(icon_name: str, size: int = 16, stroke_width: float = 2, css_class: str = "") -> Markup:
    """Retourne le SVG de l'icône. Lève KeyError si l'icône est inconnue (erreur de gabarit à corriger)."""
    shape_elements = "".join(
        f"<{tag} " + " ".join(f'{name}="{escape(value)}"' for name, value in attributes.items()) + " />"
        for tag, attributes in ALL_ICON_SHAPES_BY_NAME[icon_name]
    )
    class_attribute = f' class="{escape(css_class)}"' if css_class else ""
    return Markup(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" '
        f'stroke="currentColor" stroke-width="{stroke_width}" stroke-linecap="round" stroke-linejoin="round" '
        f'aria-hidden="true"{class_attribute}>{shape_elements}</svg>'
    )
