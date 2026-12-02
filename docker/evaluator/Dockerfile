FROM debian:trixie

WORKDIR /app

# evaluator output goes straight to `docker logs`
ENV PYTHONUNBUFFERED=1 \
	PYTHONUTF8=1

RUN apt-get update && apt-get install -y --no-install-recommends \
	python3 \
	python3-pip \
	make \
	gcc \
	g++ \
	gcc-riscv64-unknown-elf \
	qtrvsim \
	bubblewrap \
	&& rm -rf /var/lib/apt/lists/*

# dependencies and the shared package (database layer) from the lock file, with the system Python
# (the sandbox runs the preprocessor with /usr/bin/python3 too)
ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
	UV_PYTHON=/usr/bin/python3 \
	UV_PYTHON_DOWNLOADS=never \
	UV_COMPILE_BYTECODE=1 \
	PATH=/opt/venv/bin:$PATH
RUN pip3 install --no-cache-dir --break-system-packages uv
WORKDIR /build
COPY pyproject.toml uv.lock ./
COPY common/ common/
RUN uv sync --frozen --no-dev --no-editable --no-cache
WORKDIR /app

COPY evaluator/ /app/

COPY docker/evaluator/entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

# code stays root-owned and read-only, submissions are evaluated by an unprivileged user
RUN useradd --system --no-create-home --shell /usr/sbin/nologin evaluator
USER evaluator

ENTRYPOINT ["/entrypoint.sh"]
