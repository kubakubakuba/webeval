FROM debian:trixie

WORKDIR /app

# evaluator output goes straight to `docker logs`
ENV PYTHONUNBUFFERED=1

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

RUN pip3 install --no-cache-dir --break-system-packages \
	toml \
	markdown \
	psycopg2-binary \
	python-dotenv

COPY evaluator/ /app/

COPY docker/evaluator/entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

# code stays root-owned and read-only, submissions are evaluated by an unprivileged user
RUN useradd --system --no-create-home --shell /usr/sbin/nologin evaluator
USER evaluator

ENTRYPOINT ["/entrypoint.sh"]
