"""Donne (ou retire) le droit de connexion aux rôles PostgreSQL de l'assistant IA, avec le mot de passe du .env.

Lancé à chaque démarrage du backend (scripts/start_backend.sh), après les migrations. La migration 0005 crée les
rôles `soc_ia_lecteur` et `soc_ia_redacteur` sans droit de connexion ; ce script :
- si AI_DATABASE_READER_PASSWORD / AI_DATABASE_WRITER_PASSWORD sont définis : LOGIN + ce mot de passe ;
- sinon : NOLOGIN (assistant inutilisable, le reste de l'application fonctionne normalement).
Changer un mot de passe dans le .env puis relancer le backend suffit à l'appliquer.

Le mot de passe n'est jamais affiché. Il est transmis à PostgreSQL comme littéral échappé par psycopg (ALTER ROLE
n'accepte pas de paramètre lié). Ne fait rien sur une base autre que PostgreSQL (tests SQLite).
"""

import logging
import os

from psycopg import sql
from sqlalchemy import create_engine, text

from backend.core.settings import get_application_settings

READER_ROLE_NAME = "soc_ia_lecteur"
WRITER_ROLE_NAME = "soc_ia_redacteur"
PASSWORD_VARIABLE_BY_ROLE_NAME = {
    READER_ROLE_NAME: "AI_DATABASE_READER_PASSWORD",
    WRITER_ROLE_NAME: "AI_DATABASE_WRITER_PASSWORD",
}
MINIMUM_PASSWORD_LENGTH = 16

logger = logging.getLogger("configure_ai_database_roles")


def configure_ai_database_roles(database_url: str, environment: dict[str, str]) -> dict[str, bool]:
    """Applique LOGIN + mot de passe ou NOLOGIN à chaque rôle. Retourne {rôle: connexion autorisée}."""
    database_engine = create_engine(database_url)
    if database_engine.dialect.name != "postgresql":
        return {}
    login_enabled_by_role_name = {}
    with database_engine.begin() as database_connection:
        raw_connection = database_connection.connection.driver_connection
        for role_name, password_variable in PASSWORD_VARIABLE_BY_ROLE_NAME.items():
            role_exists = database_connection.execute(
                text("SELECT 1 FROM pg_roles WHERE rolname = :role_name"), {"role_name": role_name}
            ).first()
            if role_exists is None:
                logger.warning("Rôle %s absent : la migration 0005 n'a pas été appliquée.", role_name)
                login_enabled_by_role_name[role_name] = False
                continue
            password = environment.get(password_variable, "").strip()
            if len(password) >= MINIMUM_PASSWORD_LENGTH:
                statement = sql.SQL("ALTER ROLE {} WITH LOGIN PASSWORD {}").format(
                    sql.Identifier(role_name), sql.Literal(password)
                )
                login_enabled_by_role_name[role_name] = True
            else:
                if password:
                    logger.warning("%s trop court (%s caractères au moins) : ignoré.", password_variable, MINIMUM_PASSWORD_LENGTH)
                statement = sql.SQL("ALTER ROLE {} WITH NOLOGIN").format(sql.Identifier(role_name))
                login_enabled_by_role_name[role_name] = False
            raw_connection.execute(statement)
    database_engine.dispose()
    return login_enabled_by_role_name


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    login_enabled_by_role_name = configure_ai_database_roles(get_application_settings().database_url, dict(os.environ))
    for role_name, is_login_enabled in login_enabled_by_role_name.items():
        logger.info(
            "Rôle %s : %s", role_name, "connexion autorisée" if is_login_enabled else "connexion désactivée (pas de mot de passe)"
        )
    if login_enabled_by_role_name and not all(login_enabled_by_role_name.values()):
        logger.warning(
            "Assistant IA inutilisable tant que AI_DATABASE_READER_PASSWORD et AI_DATABASE_WRITER_PASSWORD ne sont pas "
            "définis dans le .env (start-dev.sh / start-prod.sh les génèrent automatiquement)."
        )


if __name__ == "__main__":
    main()
