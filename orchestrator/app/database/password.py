"""Hash scrypt no mesmo formato gravado pela versão em Node."""

import hashlib
import hmac
import secrets

PREFIX = "scrypt"
COST = 16_384
BLOCK_SIZE = 8
PARALLELIZATION = 1
KEY_LENGTH = 64


def _derive(password: str, salt: str, length: int, n: int, r: int, p: int) -> bytes:
    # O salt entra como o texto hexadecimal, não como os bytes que ele representa.
    return hashlib.scrypt(
        password.encode("utf-8"), salt=salt.encode("utf-8"), n=n, r=r, p=p, dklen=length
    )


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    key = _derive(password, salt, KEY_LENGTH, COST, BLOCK_SIZE, PARALLELIZATION)
    params = f"N={COST},r={BLOCK_SIZE},p={PARALLELIZATION}"
    return "$".join([PREFIX, params, salt, key.hex()])


def verify_password(password: str, encoded: str) -> bool:
    parts = encoded.split("$")
    if len(parts) != 4 or parts[0] != PREFIX or not all(parts[1:]):
        return False
    _, params, salt, digest = parts

    try:
        values = dict(part.split("=", 1) for part in params.split(","))
        n, r, p = int(values["N"]), int(values["r"]), int(values["p"])
    except (KeyError, ValueError) as error:
        raise ValueError("Invalid scrypt password hash parameters.") from error

    expected = bytes.fromhex(digest)
    return hmac.compare_digest(_derive(password, salt, len(expected), n, r, p), expected)
