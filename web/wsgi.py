"""Production entry point: gunicorn wsgi:app

Loads the project .env (/app/.env in Docker, ../.env otherwise) unless the service environment
already provides the variables, then builds the application.
"""

import os

from dotenv import load_dotenv

_here = os.path.dirname(os.path.abspath(__file__))
load_dotenv("/app/.env" if os.path.exists("/app/.env") else os.path.join(_here, "..", ".env"))

from app import create_app  # noqa: E402  (configuration must be loaded first)

app = create_app()

if __name__ == '__main__':
	app.run(debug=False)
