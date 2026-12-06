"""Pytest fixtures for FormGuard AI."""

import pytest

from app import create_app
from app.extensions import db
from database.seed import seed_database


@pytest.fixture
def app(tmp_path):
    """Create a fresh Flask test app with isolated DB and temp upload folder."""
    test_app = create_app("testing")
    test_app.config["UPLOAD_FOLDER"] = str(tmp_path / "uploads")
    with test_app.app_context():
        db.create_all()
        seed_database()
        yield test_app
        db.session.remove()
        db.drop_all()


@pytest.fixture
def client(app):
    """Flask test client for HTTP requests."""
    return app.test_client()
