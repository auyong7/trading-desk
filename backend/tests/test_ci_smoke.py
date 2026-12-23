def test_imports_all_modules():
    """Smoke test: all core modules import without error."""
    from app.main import app
    assert app is not None
