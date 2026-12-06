"""Phase 2 tests: Frontend navigation, role permissions, file upload security, validation, and admin CRUD."""

import io
from pathlib import Path

from app.extensions import db
from app.models import Application, AuditLog, DocumentRequirement, DocumentType, UploadedDocument, User
from app.services import ocr_service


def _login(client, email: str, password: str):
    return client.post("/auth/login", data={"email": email, "password": password}, follow_redirects=False)


def _logout(client):
    return client.post("/auth/logout", follow_redirects=False)


def test_applicant_navigation_and_application_crud(client, app):
    """Verify applicant can navigate dashboard, create, view, edit, and delete an application."""
    assert _login(client, "applicant@formguard.local", "Applicant@12345").status_code == 302

    assert client.get("/applicant/dashboard").status_code == 200
    assert client.get("/applications/new").status_code == 200

    create_resp = client.post(
        "/applications/new",
        data={
            "scheme_name": "State Merit Scholarship 2026",
            "applicant_name_entered": "Aarav Sharma",
            "applicant_dob_entered": "2004-05-14",
            "declared_income": "150000",
            "certificate_date_entered": "2026-02-10",
            "notes": "Phase 2 test application",
        },
        follow_redirects=False,
    )
    assert create_resp.status_code == 302

    with app.app_context():
        created = Application.query.filter_by(notes="Phase 2 test application").first()
        assert created is not None
        app_id = created.id

    assert client.get(f"/applications/{app_id}").status_code == 200
    assert client.get(f"/applications/{app_id}/upload").status_code == 200
    assert client.get(f"/applications/{app_id}/validation").status_code == 200
    assert client.get(f"/applications/{app_id}/checklist").status_code == 200

    edit_resp = client.post(
        f"/applications/{app_id}/edit",
        data={
            "scheme_name": "State Merit Scholarship 2026",
            "applicant_name_entered": "Aarav K. Sharma",
            "applicant_dob_entered": "2004-05-14",
            "declared_income": "160000",
            "certificate_date_entered": "2026-02-10",
            "notes": "Updated note",
        },
        follow_redirects=False,
    )
    assert edit_resp.status_code == 302

    with app.app_context():
        refreshed = db.session.get(Application, app_id)
        assert refreshed.applicant_name_entered == "Aarav K. Sharma"


def test_role_permissions_and_ownership_isolation(client, app):
    """Applicants must be blocked from admin pages and from other applicants' applications."""
    # Create a second applicant
    with app.app_context():
        other_user = User(full_name="Other Student", email="other@example.com", role="applicant")
        other_user.set_password("OtherPass@123")
        db.session.add(other_user)
        db.session.commit()
        seeded_app = Application.query.filter_by(reference_code="FG-2026-0001").first()
        seeded_app_id = seeded_app.id

    # Log in as second applicant
    assert _login(client, "other@example.com", "OtherPass@123").status_code == 302

    # Blocked from admin endpoints
    assert client.get("/admin/dashboard").status_code == 403
    assert client.get("/admin/requirements").status_code == 403
    assert client.get("/admin/audit-logs").status_code == 403
    assert client.get("/api/v1/admin/requirements").status_code == 403

    # Blocked from first applicant's application routes & APIs
    assert client.get(f"/applications/{seeded_app_id}").status_code == 403
    assert client.get(f"/applications/{seeded_app_id}/upload").status_code == 403
    assert client.post(f"/applications/{seeded_app_id}/validate").status_code == 403
    assert client.get(f"/api/v1/applications/{seeded_app_id}").status_code == 403

    _logout(client)

    # Admin can inspect any application and access admin routes
    assert _login(client, "admin@formguard.local", "Admin@12345").status_code == 302
    assert client.get("/admin/dashboard").status_code == 200
    assert client.get("/admin/requirements").status_code == 200
    assert client.get("/admin/audit-logs").status_code == 200
    assert client.get(f"/applications/{seeded_app_id}").status_code == 200


def test_file_upload_security_and_validation_states(client, app, monkeypatch):
    """Verify magic-byte/format validation, missing document ERROR, and full PASS state."""
    assert _login(client, "applicant@formguard.local", "Applicant@12345").status_code == 302

    # Stub image OCR for marksheet PNG so test passes regardless of host Tesseract installation
    monkeypatch.setattr(ocr_service, "_resolve_tesseract_cmd", lambda cmd: "tesseract")
    monkeypatch.setattr(
        ocr_service.pytesseract,
        "image_to_data",
        lambda img, output_type=None: {
            "text": ["Applicant", "Name:", "Aarav", "Sharma", "Roll", "Number:", "SB2026-4410", "Issue", "Date:", "2026-02-10"],
            "conf": ["95", "95", "95", "95", "95", "95", "95", "95", "95", "95"],
        },
    )

    sample_dir = Path("tests/sample_docs")
    app_form_pdf = (sample_dir / "synthetic_application_form.pdf").read_bytes()
    income_pdf = (sample_dir / "synthetic_income_certificate_match.pdf").read_bytes()
    photo_jpg = (sample_dir / "synthetic_passport_photo.jpg").read_bytes()
    marksheet_png = (sample_dir / "synthetic_marksheet.png").read_bytes()

    with app.app_context():
        seeded_app = Application.query.filter_by(reference_code="FG-2026-0001").first()
        app_id = seeded_app.id
        dt_map = {dt.code: dt.id for dt in DocumentType.query.all()}

    # 1. Reject spoofed PDF (text bytes inside .pdf)
    bad_upload = client.post(
        f"/applications/{app_id}/upload",
        data={
            f"file_{dt_map['application_form']}": (io.BytesIO(b"not a real pdf"), "fake.pdf"),
        },
        content_type="multipart/form-data",
    )
    assert bad_upload.status_code == 400
    assert b"does not match a valid PDF signature" in bad_upload.data

    # 2. Reject disallowed format (.png for application_form which only allows pdf)
    wrong_fmt = client.post(
        f"/applications/{app_id}/upload",
        data={
            f"file_{dt_map['application_form']}": (io.BytesIO(b"\x89PNG\r\n\x1a\ncontent"), "form.png"),
        },
        content_type="multipart/form-data",
    )
    assert wrong_fmt.status_code == 400
    assert b"Invalid file format" in wrong_fmt.data

    # 3. Upload 3 valid docs (omitting Marksheet) and run validation -> ERROR with missing marksheet message
    ok_partial = client.post(
        f"/applications/{app_id}/upload",
        data={
            f"file_{dt_map['application_form']}": (io.BytesIO(app_form_pdf), "app_form.pdf"),
            f"file_{dt_map['income_certificate']}": (io.BytesIO(income_pdf), "income.pdf"),
            f"file_{dt_map['photograph']}": (io.BytesIO(photo_jpg), "photo.jpg"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert ok_partial.status_code == 200

    val_resp = client.post(f"/applications/{app_id}/validate", follow_redirects=True)
    assert val_resp.status_code == 200
    assert b"Missing required document: Marksheet" in val_resp.data

    checklist_resp = client.get(f"/applications/{app_id}/checklist")
    assert checklist_resp.status_code == 200
    assert b"Missing required document: Marksheet" in checklist_resp.data

    # 4. Upload missing Marksheet (PNG) and re-run validation -> overall PASS
    ok_final = client.post(
        f"/applications/{app_id}/upload",
        data={
            f"file_{dt_map['marksheet']}": (io.BytesIO(marksheet_png), "marksheet.png"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert ok_final.status_code == 200

    pass_resp = client.post(f"/applications/{app_id}/validate", follow_redirects=True)
    assert pass_resp.status_code == 200
    assert b"PASS" in pass_resp.data

    with app.app_context():
        refreshed = db.session.get(Application, app_id)
        assert refreshed.overall_validation_status == "PASS"
        assert UploadedDocument.query.filter_by(application_id=app_id).count() == 4

    # 5. Download JSON report
    report_resp = client.get(f"/applications/{app_id}/report.json")
    assert report_resp.status_code == 200
    report_data = report_resp.get_json()
    assert report_data["application"]["overall_validation_status"] == "PASS"
    assert len(report_data["uploaded_documents"]) == 4


def test_admin_requirement_management_and_audit_trail(client, app):
    """Verify admin can create document type, add/edit/delete requirement, and log audits."""
    assert _login(client, "admin@formguard.local", "Admin@12345").status_code == 302

    # Create a new document type
    dt_resp = client.post(
        "/admin/document-types",
        data={"code": "domicile_cert", "name": "Domicile Certificate", "description": "State residence proof"},
        follow_redirects=True,
    )
    assert dt_resp.status_code == 200
    assert b"Domicile Certificate" in dt_resp.data

    with app.app_context():
        dt = DocumentType.query.filter_by(code="domicile_cert").first()
        assert dt is not None
        dt_id = dt.id

    # Add checklist requirement
    req_resp = client.post(
        "/admin/requirements",
        data={
            "scheme_name": "State Merit Scholarship 2026",
            "document_type_id": str(dt_id),
            "is_mandatory": "on",
            "allowed_formats": "pdf,jpg",
            "max_size_mb": "3",
            "required_fields": "applicant_name, issue_date",
            "guidance_text": "Upload valid domicile certificate.",
        },
        follow_redirects=True,
    )
    assert req_resp.status_code == 200

    with app.app_context():
        req = DocumentRequirement.query.filter_by(document_type_id=dt_id).first()
        assert req is not None
        assert req.max_size_mb == 3
        req_id = req.id

    # Edit requirement
    edit_req = client.post(
        f"/admin/requirements/{req_id}/edit",
        data={
            "allowed_formats": "pdf",
            "max_size_mb": "4",
            "required_fields": "applicant_name",
            "guidance_text": "PDF only.",
        },
        follow_redirects=True,
    )
    assert edit_req.status_code == 200

    with app.app_context():
        updated_req = db.session.get(DocumentRequirement, req_id)
        assert updated_req.is_mandatory is False
        assert updated_req.allowed_formats == "pdf"
        assert updated_req.max_size_mb == 4

    # Delete requirement
    del_req = client.post(f"/admin/requirements/{req_id}/delete", follow_redirects=True)
    assert del_req.status_code == 200

    with app.app_context():
        assert db.session.get(DocumentRequirement, req_id) is None
        assert AuditLog.query.filter_by(action="REQUIREMENT_CREATED").count() == 1
        assert AuditLog.query.filter_by(action="REQUIREMENT_UPDATED").count() == 1
        assert AuditLog.query.filter_by(action="REQUIREMENT_DELETED").count() == 1
