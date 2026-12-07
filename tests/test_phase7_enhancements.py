"""Phase 7 enhancement tests: AI Chatbot widget/APIs, app-specific RAG, replace-doc, PDF report, toggles, CSRF, and branding."""

import io
from pathlib import Path

from app.extensions import db
from app.models import Application, DocumentRequirement, DocumentType, ExtractedField, UploadedDocument, User
from app.services import ocr_service


def _login_web(client, email: str, password: str):
    return client.post("/auth/login", data={"email": email, "password": password}, follow_redirects=False)


def _login_api(client, email: str, password: str):
    return client.post("/api/v1/auth/login", json={"email": email, "password": password})


def test_chatbot_widget_visibility_and_branding_independence(client):
    """Floating chatbot appears only when authenticated, and website contains zero academic/college branding."""
    public_home = client.get("/")
    assert public_home.status_code == 200
    assert b"fgChatbotToggle" not in public_home.data
    assert b"Smart Document Verification" in public_home.data

    login_page = client.get("/auth/login")
    reg_page = client.get("/auth/register")
    for page_resp in (public_home, login_page, reg_page):
        body_lower = page_resp.data.decode("utf-8").lower()
        assert "jd cap" not in body_lower
        assert "winter school" not in body_lower
        assert "college project" not in body_lower
        assert "submitted to college" not in body_lower

    assert _login_web(client, "applicant@formguard.local", "Applicant@12345").status_code == 302
    dash = client.get("/applicant/dashboard")
    assert dash.status_code == 200
    assert b"fgChatbotToggle" in dash.data
    assert b"fgChatbotWindow" in dash.data
    assert b"FormGuard AI Assistant" in dash.data
    dash_lower = dash.data.decode("utf-8").lower()
    assert "jd cap" not in dash_lower
    assert "winter school" not in dash_lower


def test_unauthorized_chatbot_api_access_rejected(client):
    """Unauthenticated callers must receive 401 from all chatbot endpoints."""
    assert client.get("/api/v1/chatbot/history").status_code == 401
    assert client.post("/api/v1/chatbot/message", json={"message": "Hello"}).status_code == 401
    assert client.post("/api/v1/chatbot/clear").status_code == 401


def test_chatbot_api_citations_empty_rejection_and_unknown_fallback(client, app):
    """Test empty message rejection, grounded RAG rule citations, session history, and unknown fallback."""
    assert _login_api(client, "applicant@formguard.local", "Applicant@12345").status_code == 200

    # 1. Empty message rejected with 400
    empty_res = client.post("/api/v1/chatbot/message", json={"message": "   "})
    assert empty_res.status_code == 400

    # 2. Suggested question returns grounded RAG answer + citations
    ocr_res = client.post("/api/v1/chatbot/message", json={"message": "What does OCR mean?"})
    assert ocr_res.status_code == 200
    ocr_data = ocr_res.get_json()
    assert ocr_data["found"] is True
    assert "Optical Character Recognition" in ocr_data["reply"]
    assert any(c["source_id"] == "RULE-OCR-02" for c in ocr_data["citations"])

    # 3. Unknown out-of-scope question returns honest fallback without hallucinating
    unknown_res = client.post("/api/v1/chatbot/message", json={"message": "What is the capital of Mars?"})
    assert unknown_res.status_code == 200
    unknown_data = unknown_res.get_json()
    assert unknown_data["found"] is False
    assert "could not find" in unknown_data["reply"].lower()
    assert unknown_data["citations"] == []

    # 4. Session history preserved and clearable
    hist_res = client.get("/api/v1/chatbot/history")
    assert hist_res.status_code == 200
    hist_data = hist_res.get_json()
    assert len(hist_data["suggested_questions"]) == 6
    assert len(hist_data["history"]) == 4  # 2 user + 2 assistant messages

    assert client.post("/api/v1/chatbot/clear").status_code == 200
    assert client.get("/api/v1/chatbot/history").get_json()["history"] == []


def test_chatbot_application_context_ownership_and_missing_doc_explanation(client, app):
    """Chatbot explains owned validation errors (e.g., missing marksheet) and blocks other applicants' apps."""
    with app.app_context():
        other = User(full_name="Another Applicant", email="other2@example.com", role="applicant")
        other.set_password("OtherPass@123")
        db.session.add(other)
        db.session.commit()
        seeded_app = Application.query.filter_by(reference_code="FG-2026-0001").first()
        app_id = seeded_app.id

    # Owner validates -> missing docs detected -> chatbot explains missing Marksheet
    assert _login_api(client, "applicant@formguard.local", "Applicant@12345").status_code == 200
    assert client.post(f"/api/v1/applications/{app_id}/validate").status_code == 200

    chat_res = client.post(
        "/api/v1/chatbot/message",
        json={"message": "How can I fix my application errors?", "application_id": app_id},
    )
    assert chat_res.status_code == 200
    payload = chat_res.get_json()
    assert payload["found"] is True
    assert "FG-2026-0001" in payload["reply"]
    assert "Missing required document: Marksheet" in payload["reply"]

    client.post("/api/v1/auth/logout")

    # Another applicant trying to scope chatbot to app_id gets 403 Forbidden
    assert _login_api(client, "other2@example.com", "OtherPass@123").status_code == 200
    forbidden_res = client.post(
        "/api/v1/chatbot/message",
        json={"message": "Show my application errors", "application_id": app_id},
    )
    assert forbidden_res.status_code == 403


def test_replace_document_revalidation_pdf_report_and_low_confidence_ocr(client, app, monkeypatch):
    """Test replacing a mismatched document, low-confidence OCR warning, revalidation to PASS, and PDF download."""
    monkeypatch.setattr(ocr_service, "_resolve_tesseract_cmd", lambda cmd: "tesseract")
    monkeypatch.setattr(
        ocr_service.pytesseract,
        "image_to_data",
        lambda img, output_type=None: {
            "text": ["Applicant", "Name:", "Aarav", "Sharma", "Roll", "Number:", "SB2026-4410", "Issue", "Date:", "2026-02-10"],
            "conf": ["95", "95", "95", "95", "95", "95", "95", "95", "95", "95"],
        },
    )

    assert _login_web(client, "applicant@formguard.local", "Applicant@12345").status_code == 302
    sample_dir = Path("tests/sample_docs")

    with app.app_context():
        seeded_app = Application.query.filter_by(reference_code="FG-2026-0001").first()
        app_id = seeded_app.id
        dt_map = {dt.code: dt.id for dt in DocumentType.query.all()}

    # Upload 4 docs, using the MISMATCHED income certificate initially
    client.post(
        f"/applications/{app_id}/upload",
        data={
            f"file_{dt_map['application_form']}": (io.BytesIO((sample_dir / "synthetic_application_form.pdf").read_bytes()), "form.pdf"),
            f"file_{dt_map['income_certificate']}": (io.BytesIO((sample_dir / "synthetic_income_certificate_mismatch.pdf").read_bytes()), "income_bad.pdf"),
            f"file_{dt_map['marksheet']}": (io.BytesIO((sample_dir / "synthetic_marksheet.png").read_bytes()), "marksheet.png"),
            f"file_{dt_map['photograph']}": (io.BytesIO((sample_dir / "synthetic_passport_photo.jpg").read_bytes()), "photo.jpg"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )

    # Simulate low OCR confidence on marksheet -> WARNING, never ERROR
    with app.app_context():
        ms_doc = UploadedDocument.query.filter_by(application_id=app_id, document_type_id=dt_map["marksheet"]).first()
        ms_name = ExtractedField.query.filter_by(uploaded_document_id=ms_doc.id, field_name="applicant_name").first()
        ms_name.confidence_score = 0.55
        inc_doc = UploadedDocument.query.filter_by(application_id=app_id, document_type_id=dt_map["income_certificate"]).first()
        inc_doc_id = inc_doc.id
        db.session.commit()

    val1 = client.post(f"/api/v1/applications/{app_id}/validate").get_json()
    assert val1["validation"]["overall_status"] == "ERROR"  # from high-confidence income mismatch
    assert any(r["rule_code"] == "UNCERTAIN_OCR_APPLICANT_NAME" and r["status"] == "WARNING" for r in val1["results"])

    # Replace mismatched income certificate with matching PDF and restore marksheet confidence
    rep_resp = client.post(
        f"/documents/{inc_doc_id}/replace",
        data={
            "replacement_file": (io.BytesIO((sample_dir / "synthetic_income_certificate_match.pdf").read_bytes()), "income_fixed.pdf"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert rep_resp.status_code == 200
    assert b"Replaced" in rep_resp.data

    with app.app_context():
        ms_doc = UploadedDocument.query.filter_by(application_id=app_id, document_type_id=dt_map["marksheet"]).first()
        ms_name = ExtractedField.query.filter_by(uploaded_document_id=ms_doc.id, field_name="applicant_name").first()
        ms_name.confidence_score = 0.95
        db.session.commit()

    val2 = client.post(f"/api/v1/applications/{app_id}/validate").get_json()
    assert val2["validation"]["overall_status"] == "PASS"

    # Download real PDF report
    pdf_resp = client.get(f"/applications/{app_id}/report.pdf")
    assert pdf_resp.status_code == 200
    assert pdf_resp.mimetype == "application/pdf"
    assert pdf_resp.data.startswith(b"%PDF-")


def test_admin_toggle_requirement_and_csrf_enforcement(client, app):
    """Admin can enable/disable requirements, and CSRF rejects missing token when enabled."""
    assert _login_web(client, "admin@formguard.local", "Admin@12345").status_code == 302

    with app.app_context():
        marksheet_dt = DocumentType.query.filter_by(code="marksheet").first()
        req = DocumentRequirement.query.filter_by(document_type_id=marksheet_dt.id).first()
        req_id = req.id
        seeded_app = Application.query.filter_by(reference_code="FG-2026-0001").first()
        app_id = seeded_app.id

    # Disable Marksheet requirement
    tog = client.post(f"/admin/requirements/{req_id}/toggle", follow_redirects=True)
    assert tog.status_code == 200
    assert b"disabled" in tog.data

    with app.app_context():
        assert db.session.get(DocumentRequirement, req_id).is_enabled is False

    # Re-enable Marksheet requirement
    client.post(f"/admin/requirements/{req_id}/toggle", follow_redirects=True)
    with app.app_context():
        assert db.session.get(DocumentRequirement, req_id).is_enabled is True

    # Verify CSRF protection rejects missing token on HTML POST when WTF_CSRF_ENABLED=True
    app.config["WTF_CSRF_ENABLED"] = True
    csrf_fail = client.post(f"/applications/{app_id}/validate")
    assert csrf_fail.status_code == 400
    app.config["WTF_CSRF_ENABLED"] = False
