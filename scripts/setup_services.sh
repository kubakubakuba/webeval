#!/usr/bin/env bash

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(dirname "$SCRIPT_DIR")"

echo "Service Setup"
echo "======================================="
echo ""

if [ "$EUID" -ne 0 ]; then 
	echo "Please run as root (use sudo)"
	exit 1
fi

echo "Project directory: $PROJECT_ROOT"
echo ""

if [ ! -f "$PROJECT_ROOT/.env" ]; then
	echo "[ERROR] .env file not found in $PROJECT_ROOT"
	echo "Please create .env file based on .env.example"
	exit 1
fi

echo "Creating Python virtual environment for web service..."
cd "$PROJECT_ROOT/web"
uv venv /opt/web-venv

echo "Installing web dependencies..."
uv pip install --python /opt/web-venv/bin/python \
	flask \
	flask-mail \
	gunicorn \
	toml \
	markdown \
	psycopg2-binary \
	python-dotenv \
	pygments \
	requests \
	authlib \
	argon2-cffi \
	flask-wtf \
	flask-limiter

echo ""
echo "Creating Python virtual environment for evaluator service..."
cd "$PROJECT_ROOT/evaluator"
uv venv /opt/eval-venv

echo "Installing evaluator dependencies..."
uv pip install --python /opt/eval-venv/bin/python \
	toml \
	markdown \
	psycopg2-binary \
	python-dotenv

echo ""
echo "Checking bubblewrap (sandbox for submissions)..."
if ! command -v bwrap > /dev/null 2>&1; then
	echo "[ERROR] bubblewrap is not installed (apt install bubblewrap)"
	exit 1
fi

echo ""
echo "Creating system users..."
# the web server and the evaluator run under different users, neither owns the code
for u in qtrvsim-web qtrvsim-eval; do
	if ! id -u "$u" > /dev/null 2>&1; then
		useradd --system --no-create-home --shell /usr/sbin/nologin "$u"
		echo "[OK] User $u created"
	else
		echo "[INFO] User $u already exists"
	fi
done

echo "Setting permissions..."
# code is owned by root and read-only for the services
chown -R root:root "$PROJECT_ROOT"
chmod -R u=rwX,go=rX "$PROJECT_ROOT"
chmod -R go-rwx "$PROJECT_ROOT/.git" 2>/dev/null || true

# secrets: readable only by the web server
chown root:qtrvsim-web "$PROJECT_ROOT/.env"
chmod 640 "$PROJECT_ROOT/.env"

# web configuration (submit switch, filters, git tokens): web server only
chown -R qtrvsim-web:qtrvsim-web "$PROJECT_ROOT/web/config"
chmod -R u=rwX,go= "$PROJECT_ROOT/web/config"

# tasks and templates: edited by the web admin, read by the evaluator (setgid keeps the group on new files)
for d in "$PROJECT_ROOT/tasks" "$PROJECT_ROOT/S_templates"; do
	chown -R qtrvsim-web:qtrvsim-eval "$d"
	chmod -R u=rwX,g=rX,o= "$d"
	find "$d" -type d -exec chmod g+s {} +
done

echo ""
echo "Writing evaluator environment (/etc/qtrvsim/evaluator.env)..."
# read single values literally, without evaluating the .env file
env_get() { grep -E "^$1=" "$PROJECT_ROOT/.env" | tail -n 1 | cut -d= -f2-; }

EVAL_DB_USER="$(env_get EVAL_DB_USER)"
EVAL_DB_PASSWORD="$(env_get EVAL_DB_PASSWORD)"
if [ -z "$EVAL_DB_USER" ]; then
	echo "[WARNING] EVAL_DB_USER not set in .env, the evaluator will use the application database user"
	EVAL_DB_USER="$(env_get DB_USER)"
	EVAL_DB_PASSWORD="$(env_get DB_PASSWORD)"
fi
DB_HOST="$(env_get DB_HOST)"
DB_PORT="$(env_get DB_PORT)"
DB_DATABASE="$(env_get DB_DATABASE)"
DB_SSLMODE="$(env_get DB_SSLMODE)"

install -d -m 755 /etc/qtrvsim
install -m 600 /dev/null /etc/qtrvsim/evaluator.env
cat > /etc/qtrvsim/evaluator.env <<EOF
DB_HOST=${DB_HOST:-localhost}
DB_PORT=${DB_PORT:-5432}
DB_DATABASE=${DB_DATABASE:-qtrvsim_web_eval}
DB_USER=$EVAL_DB_USER
DB_PASSWORD=$EVAL_DB_PASSWORD
DB_SSLMODE=${DB_SSLMODE:-require}
EOF

echo ""
echo "Testing the submission sandbox as qtrvsim-eval..."
if ! runuser -u qtrvsim-eval -- env -C "$PROJECT_ROOT/evaluator" PYTHONDONTWRITEBYTECODE=1 \
	/opt/eval-venv/bin/python -c "import sandbox; sandbox.check_available()"; then
	echo "[ERROR] The sandbox does not work. Unprivileged user namespaces are required:"
	echo "        sysctl kernel.unprivileged_userns_clone=1 (Debian), and on Ubuntu 24.04+ also"
	echo "        kernel.apparmor_restrict_unprivileged_userns=0 or an AppArmor profile for bwrap."
	exit 1
fi
echo "[OK] Sandbox works"

echo ""
echo "Installing systemd services..."
sed "s|PROJECT_ROOT|$PROJECT_ROOT|g" "$SCRIPT_DIR/webeval.service" > /etc/systemd/system/webeval.service
sed "s|PROJECT_ROOT|$PROJECT_ROOT|g" "$SCRIPT_DIR/evaluator.service" > /etc/systemd/system/evaluator.service

systemctl daemon-reload

systemctl restart webeval
systemctl restart evaluator

echo ""
echo "[OK] Service setup complete!"