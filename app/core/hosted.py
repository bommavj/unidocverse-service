"""
Private-cloud mode (UDV_HOSTED=1): this server is reachable from the internet and belongs to one customer.

Desktop and self-run Docker installs leave UDV_HOSTED unset and behave as before.
"""
import logging
import os

import bcrypt
from sqlalchemy import text

logger = logging.getLogger(__name__)

SEEDED_ADMIN_PASSWORD = b"admin"   # what migration V13 creates


def is_hosted() -> bool:
    return os.getenv("UDV_HOSTED") == "1"


def require_secrets() -> None:
    """A hosted server must not start on a fallback secret."""
    missing = [k for k in ("JWT_SECRET", "UDV_SECRET_KEY", "DB_PASSWORD") if not os.getenv(k)]
    if missing:
        raise RuntimeError(f"UDV_HOSTED=1 needs these set: {', '.join(missing)}")


def secure_seeded_admin(db) -> bool:
    """Replace the seeded admin/admin login with the one-time password from UDV_ADMIN_SETUP_PASSWORD.

    Runs before the server accepts requests. Once the customer has chosen a password the seeded hash is
    gone and this does nothing. Without a one-time password the server refuses to start rather than
    go online with a known login.
    """
    row = db.execute(text("SELECT id, password_hash FROM users WHERE username = 'admin'")).fetchone()
    if not row or not bcrypt.checkpw(SEEDED_ADMIN_PASSWORD, row.password_hash.encode()):
        return False
    setup = os.getenv("UDV_ADMIN_SETUP_PASSWORD", "")
    if len(setup) < 16:
        raise RuntimeError("The admin account still has its default password. Set UDV_ADMIN_SETUP_PASSWORD "
                           "(16+ characters) to a one-time password.")
    db.execute(text("""
        UPDATE users SET password_hash = :h, must_change_password = TRUE, updated_at = NOW() WHERE id = :i
    """), {"h": bcrypt.hashpw(setup.encode(), bcrypt.gensalt(12)).decode(), "i": row.id})
    db.commit()
    logger.info("Admin account now needs its one-time password, then a new one")
    return True
