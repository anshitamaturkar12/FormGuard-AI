"""Shared Flask extension instances.

Keeping extensions in a separate module avoids circular imports between
the application factory (`app/__init__.py`) and SQLAlchemy models/routes.
"""

from flask_login import LoginManager
from flask_migrate import Migrate
from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()
login_manager = LoginManager()
migrate = Migrate()
