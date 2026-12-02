FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
	PYTHONUTF8=1 \
	UV_PROJECT_ENVIRONMENT=/opt/venv \
	UV_PYTHON=/usr/local/bin/python3 \
	UV_PYTHON_DOWNLOADS=never \
	UV_COMPILE_BYTECODE=1 \
	PATH=/opt/venv/bin:$PATH

RUN apt-get update && apt-get install -y --no-install-recommends \
	postgresql-client \
	&& rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir uv

# dependencies and the shared package (database layer, migrations) from the lock file
WORKDIR /build
COPY pyproject.toml uv.lock ./
COPY common/ common/
RUN uv sync --frozen --no-dev --group web --no-editable --no-cache

WORKDIR /app
COPY web/ /app/

COPY docker/webeval_sample_data.sql /docker-init/sample_data.sql
COPY scripts/sql/ /docker-init/sql/
RUN mkdir -p /docker-init/data

COPY docker/web/entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

EXPOSE 8000

ENTRYPOINT ["/entrypoint.sh"]
