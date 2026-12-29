"""Private-cloud mode: no default login, a password change that blocks everything else, no anonymous sessions."""
import bcrypt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.database import SessionLocal
from app.core.hosted import require_secrets, secure_seeded_admin

ONE_TIME, CHOSEN = "one-time-0123456789", "chosen-0123456789"


@pytest.fixture()
def client():
    from app.main import app, _ip_windows
    _ip_windows.clear()
    return TestClient(app)


@pytest.fixture()
def seeded_admin():
    """The admin row as V13 leaves it; the real one is put back afterwards."""
    db = SessionLocal()
    before = db.execute(text("SELECT password_hash, must_change_password FROM users WHERE username='admin'")).fetchone()
    db.execute(text("UPDATE users SET password_hash=:h, must_change_password=FALSE WHERE username='admin'"),
               {"h": bcrypt.hashpw(b"admin", bcrypt.gensalt(4)).decode()})
    db.commit()
    yield db
    db.execute(text("UPDATE users SET password_hash=:h, must_change_password=:m WHERE username='admin'"),
               {"h": before.password_hash, "m": before.must_change_password})
    db.commit(); db.close()


def _login(client, password):
    return client.post("/api/auth/login", json={"username": "admin", "password": password})


def test_refuses_to_start_on_the_default_password(seeded_admin, monkeypatch):
    monkeypatch.delenv("UDV_ADMIN_SETUP_PASSWORD", raising=False)
    with pytest.raises(RuntimeError):
        secure_seeded_admin(seeded_admin)


def test_refuses_to_start_without_secrets(monkeypatch):
    monkeypatch.delenv("JWT_SECRET", raising=False)
    with pytest.raises(RuntimeError, match="JWT_SECRET"):
        require_secrets()


def test_first_login_must_choose_a_password(client, seeded_admin, monkeypatch):
    monkeypatch.setenv("UDV_ADMIN_SETUP_PASSWORD", ONE_TIME)
    assert secure_seeded_admin(seeded_admin)
    assert _login(client, "admin").status_code == 401

    first = _login(client, ONE_TIME).json()
    assert first["must_change_password"] is True
    auth = {"Authorization": f"Bearer {first['access_token']}"}
    assert client.get("/api/documents", headers=auth).status_code == 403
    assert client.post("/api/auth/tokens", json={"name": "x"}, headers=auth).status_code == 403
    assert client.get("/api/research/ask/stream", params={"question": "hi", "jwt": first["access_token"]}).status_code == 401

    change = {"current_password": ONE_TIME, "new_password": CHOSEN}
    assert client.post("/api/auth/change-password", json={**change, "new_password": ONE_TIME}, headers=auth).status_code == 400
    assert client.post("/api/auth/change-password", json=change, headers=auth).status_code == 200
    assert _login(client, ONE_TIME).status_code == 401
    assert _login(client, CHOSEN).json()["must_change_password"] is False
    assert client.get("/api/documents", headers=auth).status_code == 200
    assert not secure_seeded_admin(seeded_admin)      # a restart never resets the chosen password


def test_chatbot_needs_a_signed_in_user(client):
    """Anyone could start a chatbot session and then ask questions about every document."""
    db = SessionLocal()
    db.execute(text("""INSERT INTO chatbot_sessions (token, doc_ids, created_at, last_active_at, expires_at, tenant_id)
        VALUES ('zz-anon', '[]', now(), now(), now() + interval '1 hour', '00000000-0000-0000-0000-000000000001')"""))
    db.commit()
    try:
        assert client.post("/api/chatbot/session").status_code == 401
        assert client.get("/api/chatbot/session/zz-anon").status_code == 401
        assert client.post("/api/chatbot/upload/zz-anon", files={"file": ("a.txt", b"x")}).status_code == 401
        assert client.get("/api/research/ask/stream", params={"question": "hi", "session_token": "zz-anon"}).status_code == 401
    finally:
        db.execute(text("DELETE FROM chatbot_sessions WHERE token = 'zz-anon'")); db.commit(); db.close()
