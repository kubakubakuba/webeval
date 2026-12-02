"""Flask extensions, created once and bound to the application in create_app()."""

from authlib.integrations.flask_client import OAuth
from flask_mail import Mail
from flask_wtf.csrf import CSRFProtect

from ratelimit import limiter  # noqa: F401  (also an extension, kept with its limits)

csrf = CSRFProtect()
mail = Mail()
oauth = OAuth()
