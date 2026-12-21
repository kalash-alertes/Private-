"""Empreintes de mots de passe avec scrypt (bibliothèque standard Python : aucune dépendance à ajouter à l'image).

Format stocké : `scrypt$<n>$<r>$<p>$<sel base64>$<empreinte base64>`. Les paramètres sont dans l'empreinte : on peut
les durcir plus tard sans invalider les mots de passe existants (chaque empreinte se vérifie avec les siens).
"""

import base64
import hashlib
import hmac
import secrets

SCRYPT_COST_FACTOR = 2**14
SCRYPT_BLOCK_SIZE = 8
SCRYPT_PARALLELISM = 1
SALT_LENGTH_BYTES = 16
DERIVED_KEY_LENGTH_BYTES = 32
# scrypt avec n=2^14, r=8 demande 16 Mio de mémoire ; la limite par défaut d'OpenSSL (32 Mio) suffit, on la fixe
# explicitement pour ne pas dépendre de la version d'OpenSSL.
SCRYPT_MAXIMUM_MEMORY_BYTES = 64 * 1024 * 1024


def hash_password(password: str) -> str:
    """Retourne l'empreinte à stocker pour ce mot de passe (sel aléatoire, jamais deux fois la même)."""
    salt = secrets.token_bytes(SALT_LENGTH_BYTES)
    derived_key = _derive_key(password, salt, SCRYPT_COST_FACTOR, SCRYPT_BLOCK_SIZE, SCRYPT_PARALLELISM)
    return "$".join(
        [
            "scrypt",
            str(SCRYPT_COST_FACTOR),
            str(SCRYPT_BLOCK_SIZE),
            str(SCRYPT_PARALLELISM),
            base64.b64encode(salt).decode("ascii"),
            base64.b64encode(derived_key).decode("ascii"),
        ]
    )


def is_password_matching_hash(password: str, stored_hash: str) -> bool:
    """Vrai si le mot de passe correspond à l'empreinte. Une empreinte illisible ne correspond à rien."""
    try:
        algorithm, cost_factor, block_size, parallelism, salt_text, derived_key_text = stored_hash.split("$")
        if algorithm != "scrypt":
            return False
        expected_key = base64.b64decode(derived_key_text)
        derived_key = _derive_key(
            password, base64.b64decode(salt_text), int(cost_factor), int(block_size), int(parallelism)
        )
    except ValueError:
        return False
    # Comparaison en temps constant : la durée ne révèle pas combien d'octets correspondent.
    return hmac.compare_digest(derived_key, expected_key)


def spend_password_verification_time(password: str) -> None:
    """Fait le même calcul qu'une vérification, pour un identifiant inconnu : la durée de réponse ne révèle pas
    si un compte existe."""
    _derive_key(password, b"\x00" * SALT_LENGTH_BYTES, SCRYPT_COST_FACTOR, SCRYPT_BLOCK_SIZE, SCRYPT_PARALLELISM)


def _derive_key(password: str, salt: bytes, cost_factor: int, block_size: int, parallelism: int) -> bytes:
    return hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=cost_factor,
        r=block_size,
        p=parallelism,
        maxmem=SCRYPT_MAXIMUM_MEMORY_BYTES,
        dklen=DERIVED_KEY_LENGTH_BYTES,
    )
