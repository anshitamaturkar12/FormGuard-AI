"""Phase 1 tests: Database schema, seeding, authentication, password hashing, and RBAC."""

from sqlalchemy import inspect

from app.extensions import db
from app.models import Application, DocumentRequirement, DocumentType, User
from database.seed import seed_database


def test_all_nine_tables_created(app):
    """Verify all 9 normalized tables exist in the database."""
    inspector = inspect(db.engine)
    table_names = set(inspector.get_table_names())
    expected_tables = {
        "users",
        "applications",
        "document_types",
        "document_requirements",
        "uploaded_documents",
        "extracted_fields",
        "validation_results",
        "audit_logs",
        "notifications",
    }
    assert expected_tables.issubset(table_names)


def test_seed_is_idempotent(app):
    """Running seed_database twice should not duplicate seeded records."""
    second_summary = seed_database()
    assert second_summary["users_created"] == 0
    assert second_summary["doc_types_created"] == 0
    assert second_summary["requirements_created"] == 0
    assert second_summary["applications_created"] == 0
    assert User.query.count() == 2
    assert DocumentType.query.count() == 4
    assert DocumentRequirement.query.count() == 4
    assert Application.query.count() == 1


def test_password_hashing_and_verification(app):
    """Passwords must be hashed and never stored in plaintext."""
    applicant = User.query.filter_by(email="applicant@formguard.local").first()
    assert applicant is not None
    assert applicant.password_hash != "Applicant@12345"
    assert applicant.password_hash.startswith("pbkdf2:sha256:")
    assert applicant.check_password("Applicant@12345") is True
    assert applicant.check_password("WrongPassword") is False


def test_health_endpoints(client):
    """Verify web and API health endpoints report connected database."""
    res_web = client.get("/health")
    assert res_web.status_code == 200
    assert res_web.get_json()["database"] == "connected"

    res_api = client.get("/api/v1/health")
    assert res_api.status_code == 200
    assert res_api.get_json()["status"] == "healthy"


def test_registration_creates_applicant_and_blocks_duplicates(client, app):
    """Public registration should create an applicant account and reject duplicate emails."""
    resp = client.post(
        "/auth/register",
        data={
            "full_name": "Priya Verma",
            "email": "priya@example.com",
            "phone": "9999988888",
            "password": "StrongPassword1",
            "confirm_password": "StrongPassword1",
            "role": "admin",  # Attempted privilege escalation must be ignored
        },
        follow_redirects=False,
    )
    assert resp.status_code == 302

    with app.app_context():
        created = User.query.filter_by(email="priya@example.com").first()
        assert created is not None
        assert created.role == "applicant"

    dup = client.post(
        "/auth/register",
        data={
            "full_name": "Priya Duplicate",
            "email": "priya@example.com",
            "password": "StrongPassword1",
            "confirm_password": "StrongPassword1",
        },
    )
    assert dup.status_code == 400


def test_role_based_access_control(client):
    """Applicants must be blocked from admin dashboard; admins must be allowed."""
    # Unauthenticated access to API /me returns 401
    assert client.get("/api/v1/auth/me").status_code == 401

    # Login as applicant
    login_resp = client.post(
        "/auth/login",
        data={"email": "applicant@formguard.local", "password": "Applicant@12345"},
        follow_redirects=False,
    )
    assert login_resp.status_code == 302

    assert client.get("/applicant/dashboard").status_code == 200
    assert client.get("/admin/dashboard").status_code == 403

    # Sign out
    assert client.post("/auth/logout", follow_redirects=False).status_code == 302

    # Login as admin via API
    api_login = client.post(
        "/api/v1/auth/login",
        json={"email": "admin@formguard.local", "password": "Admin@12345"},
    )
    assert api_login.status_code == 200
    assert api_login.get_json()["user"]["role"] == "admin"

    assert client.get("/admin/dashboard").status_code == 200
    assert client.get("/applicant/dashboard").status_code == 403
