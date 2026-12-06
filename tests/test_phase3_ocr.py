"""Phase 3 tests: PyMuPDF PDF extraction, Tesseract OCR handling, manual correction, and mismatch checks."""

import io
from pathlib import Path

from app.extensions import db
from app.models import Application, AuditLog, DocumentType, ExtractedField, UploadedDocument
from app.services import ocr_service


def _login(client, email: str, password: str):
    return client.post("/auth/login", data={"email": email, "password": password}, follow_redirects=False)


def test_pymupdf_pdf_extraction_and_field_normalization(client, app):
    """Uploading a synthetic PDF should extract applicant_name, certificate_number, issue_date, and annual_income."""
    assert _login(client, "applicant@formguard.local", "Applicant@12345").status_code == 302

    sample_pdf = Path("tests/sample_docs/synthetic_income_certificate_match.pdf").read_bytes()
    with app.app_context():
        seeded_app = Application.query.filter_by(reference_code="FG-2026-0001").first()
        income_dt = DocumentType.query.filter_by(code="income_certificate").first()
        app_id = seeded_app.id
        dt_id = income_dt.id

    resp = client.post(
        f"/applications/{app_id}/upload",
        data={f"file_{dt_id}": (io.BytesIO(sample_pdf), "income_cert.pdf")},
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert resp.status_code == 200

    with app.app_context():
        doc = UploadedDocument.query.filter_by(application_id=app_id, document_type_id=dt_id).first()
        assert doc is not None
        assert doc.ocr_status == "completed"
        fields = {f.field_name: f for f in doc.extracted_fields.all()}
        assert fields["applicant_name"].field_value == "Aarav Sharma"
        assert fields["certificate_number"].field_value == "INC-2026-88421"
        assert fields["issue_date"].field_value == "2026-02-10"
        assert fields["annual_income"].field_value == "180000"
        assert fields["applicant_name"].confidence_score >= 0.9


def test_tesseract_image_ocr_extraction_and_confidence(client, app, monkeypatch):
    """Image OCR should preprocess with Pillow and compute per-word confidence from Tesseract output."""
    assert _login(client, "applicant@formguard.local", "Applicant@12345").status_code == 302

    sample_png = Path("tests/sample_docs/synthetic_marksheet.png").read_bytes()

    # Deterministic Tesseract stub simulating real image_to_data word/confidence dictionary
    monkeypatch.setattr(ocr_service, "_resolve_tesseract_cmd", lambda cmd: "tesseract")
    monkeypatch.setattr(
        ocr_service.pytesseract,
        "image_to_data",
        lambda img, output_type=None: {
            "text": ["Applicant", "Name:", "Aarav", "Sharma", "Roll", "Number:", "SB2026-4410", "Issue", "Date:", "2026-02-10"],
            "conf": ["92", "90", "88", "86", "91", "89", "85", "90", "90", "94"],
        },
    )

    with app.app_context():
        seeded_app = Application.query.filter_by(reference_code="FG-2026-0001").first()
        marksheet_dt = DocumentType.query.filter_by(code="marksheet").first()
        app_id = seeded_app.id
        dt_id = marksheet_dt.id

    resp = client.post(
        f"/applications/{app_id}/upload",
        data={f"file_{dt_id}": (io.BytesIO(sample_png), "marksheet.png")},
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert resp.status_code == 200

    with app.app_context():
        doc = UploadedDocument.query.filter_by(application_id=app_id, document_type_id=dt_id).first()
        assert doc.ocr_status == "completed"
        fields = {f.field_name: f for f in doc.extracted_fields.all()}
        assert fields["applicant_name"].field_value == "Aarav Sharma"
        assert fields["roll_number"].field_value == "SB2026-4410"
        assert fields["issue_date"].field_value == "2026-02-10"
        assert 0.85 <= fields["applicant_name"].confidence_score <= 0.95


def test_unreadable_scan_and_uncertain_ocr_handled_gracefully(client, app, monkeypatch):
    """Corrupt/unreadable scans or unavailable Tesseract must not crash or auto-reject."""
    assert _login(client, "applicant@formguard.local", "Applicant@12345").status_code == 302

    # Force Tesseract unavailable for image test
    monkeypatch.setattr(ocr_service, "_resolve_tesseract_cmd", lambda cmd: None)

    blank_png = Path("tests/sample_docs/synthetic_unreadable_scan.png").read_bytes()
    with app.app_context():
        seeded_app = Application.query.filter_by(reference_code="FG-2026-0001").first()
        marksheet_dt = DocumentType.query.filter_by(code="marksheet").first()
        app_id = seeded_app.id
        dt_id = marksheet_dt.id

    # Valid PNG header with no readable text & unavailable binary -> upload succeeds cleanly
    resp = client.post(
        f"/applications/{app_id}/upload",
        data={f"file_{dt_id}": (io.BytesIO(blank_png), "blank_scan.png")},
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert resp.status_code == 200

    with app.app_context():
        doc = UploadedDocument.query.filter_by(application_id=app_id, document_type_id=dt_id).first()
        assert doc.ocr_status == "unavailable"
        doc_id = doc.id

    # Manual review & correction page works cleanly
    review_get = client.get(f"/documents/{doc_id}/review")
    assert review_get.status_code == 200
    assert b"OCR Extraction &amp; Manual Review" in review_get.data

    with app.app_context():
        fields = ExtractedField.query.filter_by(uploaded_document_id=doc_id).all()
        post_data = {f"field_{f.id}": ("Aarav Sharma" if f.field_name == "applicant_name" else "SB2026-4410" if f.field_name == "roll_number" else "2026-02-10") for f in fields}

    review_post = client.post(f"/documents/{doc_id}/review", data=post_data, follow_redirects=True)
    assert review_post.status_code == 200
    assert b"Saved manual corrections" in review_post.data

    with app.app_context():
        corrected = ExtractedField.query.filter_by(uploaded_document_id=doc_id, field_name="applicant_name").first()
        assert corrected.field_value == "Aarav Sharma"
        assert corrected.is_manually_corrected is True
        assert corrected.confidence_score == 1.0
        assert AuditLog.query.filter_by(action="OCR_FIELD_CORRECTED", entity_id=str(doc_id)).count() == 1


def test_date_and_name_mismatch_detected_from_ocr(client, app):
    """Mismatched PDF certificate date and name should surface clear expected vs actual discrepancies."""
    assert _login(client, "applicant@formguard.local", "Applicant@12345").status_code == 302

    mismatch_pdf = Path("tests/sample_docs/synthetic_income_certificate_mismatch.pdf").read_bytes()
    with app.app_context():
        seeded_app = Application.query.filter_by(reference_code="FG-2026-0001").first()
        income_dt = DocumentType.query.filter_by(code="income_certificate").first()
        app_id = seeded_app.id
        dt_id = income_dt.id

    client.post(
        f"/applications/{app_id}/upload",
        data={f"file_{dt_id}": (io.BytesIO(mismatch_pdf), "income_mismatch.pdf")},
        content_type="multipart/form-data",
        follow_redirects=True,
    )

    val_resp = client.post(f"/applications/{app_id}/validate", follow_redirects=True)
    assert val_resp.status_code == 200
    assert b"Certificate date differs between form and Income Certificate" in val_resp.data
    assert b"2026-02-10" in val_resp.data
    assert b"2025-11-20" in val_resp.data
    assert b"Name mismatch between application form and Income Certificate" in val_resp.data
    assert b"Aarav S. Verma" in val_resp.data
