"""Normalized SQLAlchemy ORM models for FormGuard AI.

Tables (9):
1. users
2. applications
3. document_types
4. document_requirements
5. uploaded_documents
6. extracted_fields
7. validation_results
8. audit_logs
9. notifications
"""

from datetime import datetime, timezone

from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash

from app.extensions import db, login_manager


def utcnow() -> datetime:
    """Return timezone-naive UTC datetime compatible with MySQL DATETIME."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class User(UserMixin, db.Model):
    """Registered applicant or administrator account."""

    __tablename__ = "users"
    __table_args__ = {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"}

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    full_name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(160), nullable=False, unique=True, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), nullable=False, default="applicant", index=True)
    phone = db.Column(db.String(25), nullable=True)
    is_active_account = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    applications = db.relationship(
        "Application",
        back_populates="applicant",
        cascade="all, delete-orphan",
        lazy="dynamic",
    )
    audit_logs = db.relationship(
        "AuditLog",
        back_populates="user",
        lazy="dynamic",
    )
    notifications = db.relationship(
        "Notification",
        back_populates="user",
        cascade="all, delete-orphan",
        lazy="dynamic",
    )

    @property
    def is_active(self) -> bool:
        """Flask-Login active user flag."""
        return bool(self.is_active_account)

    @property
    def is_admin(self) -> bool:
        """Return True if the user holds the admin role."""
        return self.role == "admin"

    def set_password(self, raw_password: str) -> None:
        """Hash and store a password using Werkzeug PBKDF2-SHA256."""
        self.password_hash = generate_password_hash(raw_password, method="pbkdf2:sha256", salt_length=16)

    def check_password(self, raw_password: str) -> bool:
        """Verify a plaintext password against the stored hash."""
        return check_password_hash(self.password_hash, raw_password)

    def to_dict(self) -> dict:
        """Serialize safe user attributes (never exposing password_hash)."""
        return {
            "id": self.id,
            "full_name": self.full_name,
            "email": self.email,
            "role": self.role,
            "phone": self.phone,
            "is_active": self.is_active_account,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


@login_manager.user_loader
def load_user(user_id: str):
    """Flask-Login user loader callback."""
    if not user_id or not str(user_id).isdigit():
        return None
    return db.session.get(User, int(user_id))


class Application(db.Model):
    """Pre-submission e-governance / scholarship application."""

    __tablename__ = "applications"
    __table_args__ = (
        db.Index("ix_applications_applicant_status", "applicant_id", "status"),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    reference_code = db.Column(db.String(40), nullable=False, unique=True, index=True)
    applicant_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    scheme_name = db.Column(db.String(150), nullable=False, index=True)
    applicant_name_entered = db.Column(db.String(120), nullable=False)
    applicant_dob_entered = db.Column(db.Date, nullable=True)
    declared_income = db.Column(db.Numeric(12, 2), nullable=True)
    certificate_date_entered = db.Column(db.Date, nullable=True)
    status = db.Column(db.String(32), nullable=False, default="draft", index=True)
    overall_validation_status = db.Column(db.String(20), nullable=False, default="PENDING", index=True)
    notes = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    applicant = db.relationship("User", back_populates="applications")
    uploaded_documents = db.relationship(
        "UploadedDocument",
        back_populates="application",
        cascade="all, delete-orphan",
        lazy="dynamic",
    )
    validation_results = db.relationship(
        "ValidationResult",
        back_populates="application",
        cascade="all, delete-orphan",
        lazy="dynamic",
    )
    notifications = db.relationship(
        "Notification",
        back_populates="application",
        cascade="all, delete-orphan",
        lazy="dynamic",
    )


class DocumentType(db.Model):
    """Master catalog of document categories (e.g., Marksheet, Income Certificate)."""

    __tablename__ = "document_types"
    __table_args__ = {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"}

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    code = db.Column(db.String(60), nullable=False, unique=True, index=True)
    name = db.Column(db.String(120), nullable=False)
    description = db.Column(db.Text, nullable=True)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    requirements = db.relationship(
        "DocumentRequirement",
        back_populates="document_type",
        cascade="all, delete-orphan",
    )
    uploaded_documents = db.relationship(
        "UploadedDocument",
        back_populates="document_type",
    )


class DocumentRequirement(db.Model):
    """Admin-configurable checklist rule per scheme and document type."""

    __tablename__ = "document_requirements"
    __table_args__ = (
        db.UniqueConstraint("scheme_name", "document_type_id", name="uq_scheme_doctype"),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    scheme_name = db.Column(db.String(150), nullable=False, index=True)
    document_type_id = db.Column(
        db.Integer,
        db.ForeignKey("document_types.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    is_mandatory = db.Column(db.Boolean, nullable=False, default=True)
    is_enabled = db.Column(db.Boolean, nullable=False, default=True, index=True)
    allowed_formats = db.Column(db.String(100), nullable=False, default="pdf,jpg,jpeg,png")
    max_size_mb = db.Column(db.Integer, nullable=False, default=5)
    required_fields_json = db.Column(db.Text, nullable=False, default="[]")
    guidance_text = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    document_type = db.relationship("DocumentType", back_populates="requirements")


class UploadedDocument(db.Model):
    """Stored supporting document metadata for an application."""

    __tablename__ = "uploaded_documents"
    __table_args__ = (
        db.Index("ix_uploaded_docs_app_type", "application_id", "document_type_id"),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    application_id = db.Column(
        db.Integer,
        db.ForeignKey("applications.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    document_type_id = db.Column(
        db.Integer,
        db.ForeignKey("document_types.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    original_filename = db.Column(db.String(255), nullable=False)
    stored_filename = db.Column(db.String(255), nullable=False, unique=True)
    file_path = db.Column(db.String(500), nullable=False)
    mime_type = db.Column(db.String(100), nullable=False)
    file_extension = db.Column(db.String(16), nullable=False)
    file_size_bytes = db.Column(db.Integer, nullable=False)
    sha256_hash = db.Column(db.String(64), nullable=False)
    ocr_status = db.Column(db.String(24), nullable=False, default="pending", index=True)
    ocr_raw_text = db.Column(db.Text, nullable=True)
    uploaded_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    application = db.relationship("Application", back_populates="uploaded_documents")
    document_type = db.relationship("DocumentType", back_populates="uploaded_documents")
    extracted_fields = db.relationship(
        "ExtractedField",
        back_populates="uploaded_document",
        cascade="all, delete-orphan",
        lazy="dynamic",
    )
    validation_results = db.relationship(
        "ValidationResult",
        back_populates="uploaded_document",
        cascade="all, delete-orphan",
    )


class ExtractedField(db.Model):
    """Structured field extracted via OCR (with optional manual correction)."""

    __tablename__ = "extracted_fields"
    __table_args__ = (
        db.Index("ix_extracted_doc_field", "uploaded_document_id", "field_name"),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    uploaded_document_id = db.Column(
        db.Integer,
        db.ForeignKey("uploaded_documents.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    field_name = db.Column(db.String(80), nullable=False)
    field_value = db.Column(db.String(500), nullable=True)
    confidence_score = db.Column(db.Float, nullable=False, default=0.0)
    is_manually_corrected = db.Column(db.Boolean, nullable=False, default=False)
    corrected_by_user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    corrected_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    uploaded_document = db.relationship("UploadedDocument", back_populates="extracted_fields")
    corrected_by = db.relationship("User", foreign_keys=[corrected_by_user_id])


class ValidationResult(db.Model):
    """Deterministic pre-submission validation check result (PASS/WARNING/ERROR)."""

    __tablename__ = "validation_results"
    __table_args__ = (
        db.Index("ix_validation_app_status", "application_id", "status"),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    application_id = db.Column(
        db.Integer,
        db.ForeignKey("applications.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    uploaded_document_id = db.Column(
        db.Integer,
        db.ForeignKey("uploaded_documents.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    rule_code = db.Column(db.String(64), nullable=False, index=True)
    category = db.Column(db.String(64), nullable=False)
    status = db.Column(db.String(20), nullable=False, index=True)
    message = db.Column(db.String(500), nullable=False)
    expected_value = db.Column(db.String(255), nullable=True)
    actual_value = db.Column(db.String(255), nullable=True)
    guidance = db.Column(db.Text, nullable=True)
    ai_explanation = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    application = db.relationship("Application", back_populates="validation_results")
    uploaded_document = db.relationship("UploadedDocument", back_populates="validation_results")


class AuditLog(db.Model):
    """Immutable audit trail for key user and admin actions."""

    __tablename__ = "audit_logs"
    __table_args__ = (
        db.Index("ix_audit_user_action", "user_id", "action"),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    action = db.Column(db.String(80), nullable=False, index=True)
    entity_type = db.Column(db.String(60), nullable=False)
    entity_id = db.Column(db.String(60), nullable=True)
    details_json = db.Column(db.Text, nullable=True)
    ip_address = db.Column(db.String(45), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)

    user = db.relationship("User", back_populates="audit_logs")


class Notification(db.Model):
    """User notifications generated by validation runs or n8n workflows."""

    __tablename__ = "notifications"
    __table_args__ = (
        db.Index("ix_notifications_user_read", "user_id", "is_read"),
        {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"},
    )

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    application_id = db.Column(
        db.Integer,
        db.ForeignKey("applications.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    title = db.Column(db.String(160), nullable=False)
    message = db.Column(db.Text, nullable=False)
    channel = db.Column(db.String(32), nullable=False, default="in_app")
    is_read = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    user = db.relationship("User", back_populates="notifications")
    application = db.relationship("Application", back_populates="notifications")
