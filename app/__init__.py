"""Flask application factory for FormGuard AI."""

import os
from pathlib import Path

import click
from flask import Flask, jsonify, render_template, request
from sqlalchemy import inspect, text

from app.config import CONFIG_MAP
from app.extensions import db, login_manager, migrate
from app.utils.security import get_csrf_token, validate_csrf_on_request


def create_app(config_name: str | None = None) -> Flask:
    """Create and configure a Flask application instance."""
    app = Flask(__name__, instance_relative_config=True)

    env_name = config_name or os.getenv("APP_ENV") or os.getenv("FLASK_ENV") or "development"
    config_cls = CONFIG_MAP.get(env_name, CONFIG_MAP["development"])
    app.config.from_object(config_cls)

    # Ensure required runtime directories exist
    Path(app.config["UPLOAD_FOLDER"]).mkdir(parents=True, exist_ok=True)
    Path(app.instance_path).mkdir(parents=True, exist_ok=True)

    # Initialize extensions
    db.init_app(app)
    login_manager.init_app(app)
    login_manager.login_view = "auth.login"
    login_manager.login_message = "Please sign in to access this page."
    login_manager.login_message_category = "warning"
    migrate.init_app(app, db)

    # Import models so SQLAlchemy metadata & Flask-Migrate discover all tables
    from app import models  # noqa: F401

    # Register blueprints
    from app.routes.admin import admin_bp
    from app.routes.api import api_bp
    from app.routes.applications import applications_bp
    from app.routes.auth import auth_bp
    from app.routes.main import main_bp

    app.register_blueprint(main_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(applications_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(api_bp)

    app.jinja_env.globals["csrf_token"] = get_csrf_token
    app.before_request(validate_csrf_on_request)

    _register_error_handlers(app)
    _register_cli_commands(app)

    return app


def _register_error_handlers(app: Flask) -> None:
    """Register clean HTML and JSON error handlers."""

    @app.errorhandler(401)
    def unauthorized(error):
        if request.path.startswith("/api/"):
            return jsonify({"error": "Authentication required"}), 401
        return render_template("auth/login.html", email=""), 401

    @app.errorhandler(403)
    def forbidden(error):
        if request.path.startswith("/api/"):
            return jsonify({"error": "Forbidden"}), 403
        return render_template("errors/403.html"), 403

    @app.errorhandler(404)
    def not_found(error):
        if request.path.startswith("/api/"):
            return jsonify({"error": "Resource not found"}), 404
        return render_template("errors/404.html"), 404

    @app.errorhandler(413)
    def payload_too_large(error):
        if request.path.startswith("/api/"):
            return jsonify({"error": "Uploaded file exceeds maximum allowed size"}), 413
        return render_template("errors/413.html"), 413


def _register_cli_commands(app: Flask) -> None:
    """Register Flask CLI commands for schema creation, seeding, and DB health checks."""

    @app.cli.command("init-db")
    def init_db_command():
        """Create all database tables defined in SQLAlchemy models."""
        db.create_all()
        # Ensure new columns (like document_requirements.is_enabled) exist on upgraded local DBs
        inspector = inspect(db.engine)
        if "document_requirements" in inspector.get_table_names():
            cols = {c["name"] for c in inspector.get_columns("document_requirements")}
            if "is_enabled" not in cols:
                db.session.execute(
                    text("ALTER TABLE document_requirements ADD COLUMN is_enabled BOOLEAN NOT NULL DEFAULT 1")
                )
                db.session.commit()
        click.echo(f"Initialized database tables using dialect: {db.engine.dialect.name}")

    @app.cli.command("seed-db")
    def seed_db_command():
        """Seed initial admin/applicant users, checklist rules, and sample application."""
        from database.seed import seed_database

        summary = seed_database()
        click.echo(f"Seed complete: {summary}")

    @app.cli.command("db-check")
    def db_check_command():
        """Verify live database connectivity and print table count."""
        db.session.execute(text("SELECT 1"))
        tables = db.inspect(db.engine).get_table_names()
        click.echo(f"Connected ({db.engine.dialect.name}). Tables ({len(tables)}): {', '.join(tables)}")
