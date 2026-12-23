from pathlib import Path


def test_ci_never_deploys():
    """CI only runs checks: no SSH, no deploy, no repository secrets."""
    ci = (Path(__file__).resolve().parents[2] / ".github/workflows/ci.yml").read_text()
    assert not [word for word in ("ssh", "DEPLOY_", "secrets.") if word in ci]
