"""Idempotent seed data loader for FormGuard AI."""

import json
from datetime import date
from decimal import Decimal

from app.extensions import db
from app.models import (
    Application,
    AuditLog,
    DocumentRequirement,
    DocumentType,
    Notification,
    User,
)

DEFAULT_SCHEME = "State Merit Scholarship 2026"


def seed_database() -> dict[str, int]:
    """Populate initial demo users, document types, requirements, and sample application.

    Safe to run repeatedly: existing records matched by unique keys are preserved.
    """
    summary = {"users_created": 0, "doc_types_created": 0, "requirements_created": 0, "applications_created": 0}

    # 1. Seed Users (Admin + Sample Applicant)
    admin = User.query.filter_by(email="admin@formguard.local").first()
    if not admin:
        admin = User(
            full_name="Dr. Meera Nair (Admin)",
            email="admin@formguard.local",
            role="admin",
            phone="+91-9800000001",
            is_active_account=True,
        )
        admin.set_password("Admin@12345")
        db.session.add(admin)
        summary["users_created"] += 1

    applicant = User.query.filter_by(email="applicant@formguard.local").first()
    if not applicant:
        applicant = User(
            full_name="Aarav Sharma",
            email="applicant@formguard.local",
            role="applicant",
            phone="+91-9800000002",
            is_active_account=True,
        )
        applicant.set_password("Applicant@12345")
        db.session.add(applicant)
        summary["users_created"] += 1

    db.session.flush()

    # 2. Seed Document Types (matching prompt's scholarship example)
    doc_types_spec = [
        {
            "code": "application_form",
            "name": "Application Form",
            "description": "Signed scholarship application summary form with applicant name and date.",
        },
        {
            "code": "income_certificate",
            "name": "Income Certificate",
            "description": "Family annual income certificate issued by competent revenue authority.",
        },
        {
            "code": "marksheet",
            "name": "Marksheet",
            "description": "Latest qualifying examination marksheet showing student name and percentage/CGPA.",
        },
        {
            "code": "photograph",
            "name": "Passport Photograph",
            "description": "Recent clear front-facing passport-size photograph of the applicant.",
        },
    ]

    doc_type_map: dict[str, DocumentType] = {}
    for spec in doc_types_spec:
        dt = DocumentType.query.filter_by(code=spec["code"]).first()
        if not dt:
            dt = DocumentType(**spec, is_active=True)
            db.session.add(dt)
            summary["doc_types_created"] += 1
        doc_type_map[spec["code"]] = dt

    db.session.flush()

    # 3. Seed Document Requirements for DEFAULT_SCHEME
    requirements_spec = [
        {
            "code": "application_form",
            "is_mandatory": True,
            "allowed_formats": "pdf",
            "max_size_mb": 5,
            "required_fields": ["applicant_name", "application_date"],
            "guidance_text": "Upload the signed scholarship application form as a readable PDF (max 5 MB).",
        },
        {
            "code": "income_certificate",
            "is_mandatory": True,
            "allowed_formats": "pdf,jpg,jpeg,png",
            "max_size_mb": 5,
            "required_fields": ["applicant_name", "certificate_number", "issue_date", "annual_income"],
            "guidance_text": "Income certificate must clearly show applicant name, certificate number, issue date, and annual income.",
        },
        {
            "code": "marksheet",
            "is_mandatory": True,
            "allowed_formats": "pdf,jpg,jpeg,png",
            "max_size_mb": 5,
            "required_fields": ["applicant_name", "roll_number", "issue_date"],
            "guidance_text": "Upload clear marksheet with full name matching your application form.",
        },
        {
            "code": "photograph",
            "is_mandatory": True,
            "allowed_formats": "jpg,jpeg,png",
            "max_size_mb": 2,
            "required_fields": [],
            "guidance_text": "Upload a clear JPG or PNG passport photograph (max 2 MB).",
        },
    ]

    for req_spec in requirements_spec:
        dt = doc_type_map[req_spec["code"]]
        existing_req = DocumentRequirement.query.filter_by(
            scheme_name=DEFAULT_SCHEME,
            document_type_id=dt.id,
        ).first()
        if not existing_req:
            req = DocumentRequirement(
                scheme_name=DEFAULT_SCHEME,
                document_type_id=dt.id,
                is_mandatory=req_spec["is_mandatory"],
                allowed_formats=req_spec["allowed_formats"],
                max_size_mb=req_spec["max_size_mb"],
                required_fields_json=json.dumps(req_spec["required_fields"]),
                guidance_text=req_spec["guidance_text"],
            )
            db.session.add(req)
            summary["requirements_created"] += 1

    # 4. Seed Sample Application
    sample_app = Application.query.filter_by(reference_code="FG-2026-0001").first()
    if not sample_app:
        sample_app = Application(
            reference_code="FG-2026-0001",
            applicant_id=applicant.id,
            scheme_name=DEFAULT_SCHEME,
            applicant_name_entered="Aarav Sharma",
            applicant_dob_entered=date(2004, 5, 14),
            declared_income=Decimal("180000.00"),
            certificate_date_entered=date(2026, 2, 10),
            status="draft",
            overall_validation_status="PENDING",
            notes="Sample seeded scholarship application for pre-submission check demonstration.",
        )
        db.session.add(sample_app)
        db.session.flush()
        summary["applications_created"] += 1

        db.session.add(
            Notification(
                user_id=applicant.id,
                application_id=sample_app.id,
                title="Welcome to FormGuard AI",
                message="Your sample application FG-2026-0001 is ready. Upload required documents to run pre-submission verification.",
                channel="in_app",
            )
        )
        db.session.add(
            AuditLog(
                user_id=admin.id,
                action="SYSTEM_SEED",
                entity_type="database",
                entity_id="seed_v1",
                details_json=json.dumps({"scheme": DEFAULT_SCHEME, "sample_ref": "FG-2026-0001"}),
                ip_address="127.0.0.1",
            )
        )

    db.session.commit()
    return summary
