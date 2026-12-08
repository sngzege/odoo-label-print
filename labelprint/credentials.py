"""Şifreyi Windows Kimlik Bilgileri Yöneticisi'nde (keyring) saklar."""
from . import APP_ID

try:
    import keyring
except Exception:  # noqa: BLE001
    keyring = None


def _key(url: str, user: str) -> str:
    return f"{url}|{user}"


def available() -> bool:
    return keyring is not None


def load(url: str, user: str) -> str:
    if not keyring or not user:
        return ""
    try:
        return keyring.get_password(APP_ID, _key(url, user)) or ""
    except Exception:  # noqa: BLE001
        return ""


def save(url: str, user: str, password: str) -> None:
    if keyring:
        try:
            keyring.set_password(APP_ID, _key(url, user), password)
        except Exception:  # noqa: BLE001
            pass


def delete(url: str, user: str) -> None:
    if keyring:
        try:
            keyring.delete_password(APP_ID, _key(url, user))
        except Exception:  # noqa: BLE001
            pass
