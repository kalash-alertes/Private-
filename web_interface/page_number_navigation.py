"""Accès direct à une page de liste : le numéro tapé dans le pied de tableau (`?page=`) devient un décalage (`offset`).

La conversion est faite par le serveur pour que le champ fonctionne sans JavaScript.
"""

from typing import Annotated
from urllib.parse import parse_qsl

from fastapi import Query

# Borne de sécurité : au-delà, le décalage dépasserait la capacité d'un entier de la base.
MAXIMUM_REQUESTED_PAGE_NUMBER = 1_000_000

RequestedPageNumber = Annotated[int | None, Query(ge=1, le=MAXIMUM_REQUESTED_PAGE_NUMBER)]


def compute_page_offset(requested_page_number: int | None, offset: int, page_size: int) -> int:
    """Retourne le décalage de la page demandée ; sans numéro de page, garde `offset` (liens précédent / suivant)."""
    if requested_page_number is None:
        return offset
    return (requested_page_number - 1) * page_size


def split_query_into_fields(query: str) -> list[tuple[str, str]]:
    """Découpe des filtres encodés (`a=1&b=2`) en paires, pour les conserver en champs cachés de formulaire."""
    return parse_qsl(query, keep_blank_values=True)
