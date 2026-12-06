"""Authentication routes: registration, login, and logout."""

import re

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user, logout_user

from app.extensions import db
from app.models import User
from app.utils.decorators import is_safe_redirect_url, log_audit_event

auth_bp = Blueprint("auth", __name__, url_prefix="/auth")

EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def validate_registration_input(full_name: str, email: str, password: str, confirm_password: str) -> list[str]:
    """Validate user registration fields and return human-readable error messages."""
    errors: list[str] = []
    if len(full_name.strip()) < 2:
        errors.append("Full name must be at least 2 characters long.")
    if not EMAIL_PATTERN.match(email.strip()):
        errors.append("Please enter a valid email address.")
    if len(password) < 8:
        errors.append("Password must be at least 8 characters long.")
    if password != confirm_password:
        errors.append("Password and confirmation password do not match.")
    return errors


@auth_bp.route("/register", methods=["GET", "POST"])
def register():
    """Register a new applicant account (public registration always assigns 'applicant' role)."""
    if current_user.is_authenticated:
        return redirect(url_for("main.dashboard"))

    if request.method == "POST":
        full_name = request.form.get("full_name", "").strip()
        email = request.form.get("email", "").strip().lower()
        phone = request.form.get("phone", "").strip() or None
        password = request.form.get("password", "")
        confirm_password = request.form.get("confirm_password", "")

        errors = validate_registration_input(full_name, email, password, confirm_password)
        if not errors and User.query.filter_by(email=email).first():
            errors.append("An account with this email address already exists.")

        if errors:
            for msg in errors:
                flash(msg, "danger")
            return render_template(
                "auth/register.html",
                form_data={"full_name": full_name, "email": email, "phone": phone or ""},
            ), 400

        user = User(
            full_name=full_name,
            email=email,
            phone=phone,
            role="applicant",
            is_active_account=True,
        )
        user.set_password(password)
        db.session.add(user)
        db.session.commit()

        log_audit_event(
            action="USER_REGISTERED",
            entity_type="user",
            entity_id=user.id,
            details={"email": user.email, "role": user.role},
            user_id=user.id,
        )

        flash("Account created successfully. Please sign in to continue.", "success")
        return redirect(url_for("auth.login"))

    return render_template("auth/register.html", form_data={})


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    """Authenticate an applicant or admin and start a Flask-Login session."""
    if current_user.is_authenticated:
        return redirect(url_for("main.dashboard"))

    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        remember = bool(request.form.get("remember"))

        user = User.query.filter_by(email=email).first()
        if not user or not user.check_password(password):
            log_audit_event(
                action="LOGIN_FAILED",
                entity_type="user",
                entity_id=email or "unknown",
                details={"reason": "invalid_credentials"},
                user_id=user.id if user else None,
            )
            flash("Invalid email address or password.", "danger")
            return render_template("auth/login.html", email=email), 401

        if not user.is_active:
            flash("This account has been deactivated. Contact an administrator.", "warning")
            return render_template("auth/login.html", email=email), 403

        login_user(user, remember=remember)
        log_audit_event(
            action="USER_LOGGED_IN",
            entity_type="user",
            entity_id=user.id,
            details={"role": user.role},
            user_id=user.id,
        )

        next_url = request.args.get("next")
        if next_url and is_safe_redirect_url(next_url):
            return redirect(next_url)

        flash(f"Welcome back, {user.full_name}.", "success")
        return redirect(url_for("main.dashboard"))

    return render_template("auth/login.html", email="")


@auth_bp.route("/logout", methods=["POST"])
@login_required
def logout():
    """Terminate the current authenticated session."""
    user_id = current_user.id
    logout_user()
    log_audit_event(
        action="USER_LOGGED_OUT",
        entity_type="user",
        entity_id=user_id,
        user_id=user_id,
    )
    flash("You have been signed out safely.", "info")
    return redirect(url_for("auth.login"))
