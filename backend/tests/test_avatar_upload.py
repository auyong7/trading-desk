import uuid

from fastapi.testclient import TestClient

from app.main import app
from tests.user_helpers import create_test_user


def _register_and_login(client):
    email = f"avatar-{uuid.uuid4().hex[:8]}@example.com"
    create_test_user(email)
    return client.post("/auth/login", data={"username": email, "password": "secret123"}).json()


def _png_bytes() -> bytes:
    # 1x1 transparent PNG
    import io

    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGBA", (1, 1)).save(buf, format="PNG")
    return buf.getvalue()


def test_me_requires_auth():
    client = TestClient(app)
    assert client.get("/auth/me").status_code == 401


def test_me_returns_profile(db_ok):
    client = TestClient(app)
    login = _register_and_login(client)
    resp = client.get("/auth/me", headers={"Authorization": f"Bearer {login['access_token']}"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["avatar_url"] is None
    assert "id" in body and "email" in body


def test_upload_avatar_success_and_me_reflects_url(db_ok):
    client = TestClient(app)
    login = _register_and_login(client)
    headers = {"Authorization": f"Bearer {login['access_token']}"}

    resp = client.post("/auth/avatar", headers=headers,
                       files={"file": ("avatar.png", _png_bytes(), "image/png")})
    assert resp.status_code == 200
    avatar_url = resp.json()["avatar_url"]
    assert avatar_url.startswith("/uploads/avatars/")

    me = client.get("/auth/me", headers=headers)
    assert me.json()["avatar_url"] == avatar_url


def test_upload_avatar_rejects_wrong_type(db_ok):
    client = TestClient(app)
    login = _register_and_login(client)
    headers = {"Authorization": f"Bearer {login['access_token']}"}
    resp = client.post("/auth/avatar", headers=headers,
                       files={"file": ("x.txt", b"not an image", "text/plain")})
    assert resp.status_code == 415


def test_upload_avatar_rejects_oversize(db_ok):
    client = TestClient(app)
    login = _register_and_login(client)
    headers = {"Authorization": f"Bearer {login['access_token']}"}
    big = b"\x00" * (2 * 1024 * 1024 + 1)
    resp = client.post("/auth/avatar", headers=headers,
                       files={"file": ("big.png", big, "image/png")})
    assert resp.status_code == 413


def test_upload_avatar_rejects_content_not_matching_declared_type(db_ok):
    """A file labeled image/png via Content-Type but whose bytes aren't a
    real PNG (e.g. a relabeled text file) must be rejected — the
    Content-Type header alone is client-controlled and spoofable."""
    client = TestClient(app)
    login = _register_and_login(client)
    headers = {"Authorization": f"Bearer {login['access_token']}"}
    resp = client.post("/auth/avatar", headers=headers,
                       files={"file": ("fake.png", b"not actually a png", "image/png")})
    assert resp.status_code == 415


def test_reupload_changes_avatar_url_for_cache_busting(db_ok):
    """A same-extension re-upload reuses the same file path — the URL must
    still change (via a ?v= query param) so browsers don't show a stale
    cached image."""
    import time
    client = TestClient(app)
    login = _register_and_login(client)
    headers = {"Authorization": f"Bearer {login['access_token']}"}

    first = client.post("/auth/avatar", headers=headers,
                        files={"file": ("a.png", _png_bytes(), "image/png")})
    time.sleep(1.1)  # mtime cache-buster has 1-second resolution
    second = client.post("/auth/avatar", headers=headers,
                         files={"file": ("a.png", _png_bytes(), "image/png")})
    assert first.json()["avatar_url"] != second.json()["avatar_url"]


def test_upload_avatar_requires_auth():
    client = TestClient(app)
    resp = client.post("/auth/avatar", files={"file": ("a.png", _png_bytes(), "image/png")})
    assert resp.status_code == 401


def test_delete_avatar(db_ok):
    client = TestClient(app)
    login = _register_and_login(client)
    headers = {"Authorization": f"Bearer {login['access_token']}"}
    client.post("/auth/avatar", headers=headers,
               files={"file": ("a.png", _png_bytes(), "image/png")})
    resp = client.delete("/auth/avatar", headers=headers)
    assert resp.status_code == 200
    assert client.get("/auth/me", headers=headers).json()["avatar_url"] is None


def test_upload_avatar_rejects_oversized_dimensions(db_ok):
    """A tiny compressed PNG that decodes to a huge canvas must be rejected."""
    import io

    from PIL import Image
    buf = io.BytesIO()
    Image.new("1", (20000, 20000)).save(buf, format="PNG")
    assert len(buf.getvalue()) < 2 * 1024 * 1024
    client = TestClient(app)
    login = _register_and_login(client)
    resp = client.post("/auth/avatar", headers={"Authorization": f"Bearer {login['access_token']}"},
                       files={"file": ("huge.png", buf.getvalue(), "image/png")})
    assert resp.status_code == 422


def test_upload_avatar_is_reencoded_without_metadata_or_trailing_data(db_ok):
    """Stored bytes are a fresh encode: PNG text chunks and appended junk are gone."""
    import io

    from PIL import Image, PngImagePlugin

    from app.api.auth import UPLOAD_ROOT
    info = PngImagePlugin.PngInfo()
    info.add_text("secret", "GPS-1234")
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), "red").save(buf, format="PNG", pnginfo=info)
    original = buf.getvalue() + b"<script>trailing</script>"

    client = TestClient(app)
    login = _register_and_login(client)
    resp = client.post("/auth/avatar", headers={"Authorization": f"Bearer {login['access_token']}"},
                       files={"file": ("a.png", original, "image/png")})
    assert resp.status_code == 200
    stored = (UPLOAD_ROOT / resp.json()["avatar_url"].removeprefix("/uploads/").split("?")[0]).read_bytes()
    assert b"GPS-1234" not in stored and b"trailing" not in stored
    assert Image.open(io.BytesIO(stored)).size == (8, 8)
