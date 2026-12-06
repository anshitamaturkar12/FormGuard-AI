"""Phase 4 tests: Deterministic validation engine, evidence pairs, uncertain OCR policy, and REST APIs."""

import io
from datetime import date
from pathlib import Path

from app.extensions import db
from app.models import Application, DocumentType, ExtractedField, UploadedDocument, ValidationResult


def _api_login(client, email: str, password: str):
    return client.post("/api/v1/auth/login", json={"email": email, "password": password})


def test_uncertain_ocr_produces_warning_not_auto_reject(client, app):
    """Low-confidence (<70%) OCR mismatch must produce WARNING for manual review, never ERROR."""
    assert _api_login(client, "applicant@formguard.local", "Applicant@12345").status_code == 200

    with app.app_context():
        seeded_app = Application.query.filter_by(reference_code="FG-2026-0001").first()
        app_id = seeded_app.id
        # Upload valid PDFs for all mandatory slots or attach docs cleanly
        dt_map = {dt.code: dt.id for dt in DocumentType.query.all()}

    sample_dir = Path("tests/sample_docs")
    for code, fname in [
        ("application_form", "synthetic_application_form.pdf"),
        ("income_certificate", "synthetic_income_certificate_match.pdf"),
        ("photograph", "synthetic_passport_photo.jpg"),
    ]:
        client.post(
            f"/api/v1/applications/{app_id}/documents",
            data={"document_type_id": str(dt_map[code]), "file": (io.BytesIO((sample_dir / fname).read_bytes()), fname)},
            content_type="multipart/form-data",
        )

    # Upload marksheet PNG and set an uncertain low-confidence extracted name
    marksheet_resp = client.post(
        f"/api/v1/applications/{app_id}/documents",
        data={
            "document_type_id": str(dt_map["marksheet"]),
            "file": (io.BytesIO((sample_dir / "synthetic_marksheet.png").read_bytes()), "marksheet.png"),
        },
        content_type="multipart/form-data",
    )
    doc_id = marksheet_resp.get_json()["document"]["id"]

    with app.app_context():
        doc = db.session.get(UploadedDocument, doc_id)
        doc.ocr_status = "completed"
        ExtractedField.query.filter_by(uploaded_document_id=doc_id).delete()
        db.session.add_all(
            [
                ExtractedField(uploaded_document_id=doc_id, field_name="applicant_name", field_value="Aarav Shrama", confidence_score=0.52),
                ExtractedField(uploaded_document_id=doc_id, field_name="roll_number", field_value="SB2026-4410", confidence_score=0.90),
                ExtractedField(uploaded_document_id=doc_id, field_name="issue_date", field_value="2026-02-10", confidence_score=0.90),
            ]
        )
        db.session.commit()

    val_resp = client.post(f"/api/v1/applications/{app_id}/validate")
    assert val_resp.status_code == 200
    payload = val_resp.get_json()
    assert payload["validation"]["overall_status"] == "WARNING"
    assert payload["validation"]["counts"]["ERROR"] == 0

    rule_map = {r["rule_code"]: r for r in payload["results"]}
    assert rule_map["NAME_MISMATCH"]["status"] == "WARNING"
    assert "Form Name: Aarav Sharma" in rule_map["NAME_MISMATCH"]["expected_value"]
    assert "Marksheet: Aarav Shrama" in rule_map["NAME_MISMATCH"]["actual_value"]
    assert "UNCERTAIN_OCR_APPLICANT_NAME" in rule_map


def test_logical_date_sanity_and_rest_validation_endpoints(client, app):
    """Verify cert date before DOB raises ERROR and validation/checklist/report REST APIs persist & return evidence."""
    assert _api_login(client, "applicant@formguard.local", "Applicant@12345").status_code == 200

    with app.app_context():
        seeded_app = Application.query.filter_by(reference_code="FG-2026-0001").first()
        # Set certificate date earlier than DOB (2004-05-14)
        seeded_app.certificate_date_entered = date(2002, 1, 1)
        db.session.commit()
        app_id = seeded_app.id

    run_res = client.post(f"/api/v1/applications/{app_id}/validate")
    assert run_res.status_code == 200
    assert run_res.get_json()["validation"]["overall_status"] == "ERROR"

    get_val = client.get(f"/api/v1/applications/{app_id}/validation")
    assert get_val.status_code == 200
    codes = {r["rule_code"] for r in get_val.get_json()["results"]}
    assert "FORM_CERT_DATE_BEFORE_DOB" in codes

    get_chk = client.get(f"/api/v1/applications/{app_id}/checklist")
    assert get_chk.status_code == 200
    items = get_chk.get_json()["items"]
    assert len(items) >= 4
    assert items[0]["severity"] == "ERROR"

    get_rep = client.get(f"/api/v1/applications/{app_id}/report")
    assert get_rep.status_code == 200
    assert len(get_rep.get_json()["results"]) >= 4

    html_rep = client.get(f"/applications/{app_id}/report")
    assert html_rep.status_code == 200
    assert b"Authenticity Disclaimer" in html_rep.data

    with app.app_context():
        assert ValidationResult.query.filter_by(application_id=app_id).count() >= 4
