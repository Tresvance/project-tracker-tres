#!/bin/bash
# ─────────────────────────────────────────────
#  Project Tracker — Full Deploy (backend + frontend)
#  Non-interactive — safe to run via the Django admin Deploy Center.
#
#  bash /var/www/project-tracker-tres/deploy.sh           deploy what changed
#  bash /var/www/project-tracker-tres/deploy.sh --force   rebuild everything
#
#  Only the parts that changed since the last successful deploy are rebuilt
#  (backend/ → pip, migrate, collectstatic, restart; frontend/ → npm build,
#  publish to Nginx). A failed deploy is retried on the next run.
#  Log: /var/log/project-tracker-deploy.log
# ─────────────────────────────────────────────
set -Eeuo pipefail

PROJECT_DIR="${PROJECT_DIR:-/var/www/project-tracker-tres}"
BACKEND_DIR="$PROJECT_DIR/backend"
DJANGO_DIR="$BACKEND_DIR/project_tracker"
FRONTEND_DIR="$PROJECT_DIR/frontend"
FRONTEND_WEB_ROOT="${FRONTEND_WEB_ROOT:-/var/www/project-tracker}"   # Nginx serves the React build from here
BRANCH="main"
SERVICE_NAME="project-tracker.service"
LOG_FILE="${LOG_FILE:-/var/log/project-tracker-deploy.log}"
STATE_FILE="$PROJECT_DIR/.git/last_deployed_commit"   # inside .git, so it is never committed
LOCK_FILE="/tmp/project-tracker-deploy.lock"

load_node() {
    # Non-interactive SSH sessions (the Deploy button) don't load nvm from .bashrc.
    if ! command -v npm >/dev/null 2>&1; then
        export NVM_DIR="${NVM_DIR:-$HOME/.nvm}"
        if [[ -s "$NVM_DIR/nvm.sh" ]]; then
            set +u; . "$NVM_DIR/nvm.sh"; set -u
        fi
    fi
    if ! command -v npm >/dev/null 2>&1; then
        echo "❌ npm not found. Install Node.js (or nvm) for $(whoami)."
        exit 1
    fi
}

main() {
    local force=0
    [[ "${1:-}" == "--force" ]] && force=1

    # One deploy at a time (e.g. the Deploy button clicked twice).
    if command -v flock >/dev/null 2>&1; then
        exec 9>"$LOCK_FILE"
        if ! flock -n 9; then
            echo "❌ Another deploy is already running. Try again in a minute."
            exit 1
        fi
    fi

    # Print here and keep a copy in the log. tee -p keeps logging even after the
    # Deploy Center's SSH session drops (it drops when the backend restarts).
    exec > >(tee -p -a "$LOG_FILE") 2>&1
    trap '' HUP
    trap 'echo ""; echo "❌ Deploy FAILED at line $LINENO: $BASH_COMMAND"' ERR

    echo "====================================="
    echo "🚀 Deploy Started: $(date)"
    echo "====================================="

    # ── 1. Pull latest code ───────────────────────
    echo "📌 Fetching latest code on branch: $BRANCH"
    cd "$PROJECT_DIR"
    git fetch origin "$BRANCH"

    local remote deployed changed
    remote=$(git rev-parse "origin/$BRANCH")
    deployed=$(cat "$STATE_FILE" 2>/dev/null || true)

    if [[ $force -eq 0 && "$deployed" == "$remote" ]]; then
        echo "✅ Already deployed: $(git log -1 --format='%h %s' "$remote")"
        echo "   Nothing to do. Run with --force to rebuild anyway."
        exit 0
    fi

    git pull --ff-only origin "$BRANCH"
    echo "✔ Code at $(git log -1 --format='%h %s')"

    # Rebuild only what changed since the last successful deploy.
    local do_backend=1 do_frontend=1
    if [[ $force -eq 0 && -n "$deployed" ]] && git cat-file -e "${deployed}^{commit}" 2>/dev/null; then
        changed=$(git diff --name-only "$deployed" HEAD)
        grep -q '^backend/' <<<"$changed" || do_backend=0
        grep -q '^frontend/' <<<"$changed" || do_frontend=0
        if [[ $do_backend -eq 0 && $do_frontend -eq 0 ]]; then
            echo "ℹ️  No backend or frontend changes. Nothing to rebuild."
        fi
    fi

    # ── 2. Build frontend (nothing goes live yet) ──
    echo ""
    if [[ $do_frontend -eq 1 ]]; then
        echo "🎨 Building frontend..."
        load_node
        cd "$FRONTEND_DIR"
        npm install --no-audit --no-fund
        npm run build
        echo "✔ Frontend built"
    else
        echo "⏭️  Frontend unchanged, skipping build"
    fi

    # ── 3. Backend: dependencies, migrations, static ──
    echo ""
    if [[ $do_backend -eq 1 ]]; then
        echo "⚙️  Installing backend dependencies..."
        "$BACKEND_DIR/venv/bin/pip" install -r "$BACKEND_DIR/requirements.txt" --quiet
        echo "✔ Dependencies installed"

        echo ""
        echo "📦 Running migrations..."
        cd "$DJANGO_DIR"
        "$BACKEND_DIR/venv/bin/python" manage.py migrate --noinput
        echo "✔ Migrations applied"

        echo ""
        echo "🗂️  Collecting static files..."
        "$BACKEND_DIR/venv/bin/python" manage.py collectstatic --noinput
        echo "✔ Static files collected"
    else
        echo "⏭️  Backend unchanged, skipping pip / migrate / collectstatic"
    fi

    # ── 4. Publish frontend ───────────────────────
    if [[ $do_frontend -eq 1 ]]; then
        echo ""
        echo "📤 Publishing frontend to $FRONTEND_WEB_ROOT..."
        mkdir -p "$FRONTEND_WEB_ROOT"
        if command -v rsync >/dev/null 2>&1; then
            rsync -a --delete "$FRONTEND_DIR/dist/" "$FRONTEND_WEB_ROOT/"
        else
            find "$FRONTEND_WEB_ROOT" -mindepth 1 -delete
            cp -r "$FRONTEND_DIR/dist/." "$FRONTEND_WEB_ROOT/"
        fi
        systemctl reload nginx
        echo "✔ Frontend is live"
    fi

    # ── 5. Restart backend (last: this ends the admin's Deploy Center request) ──
    if [[ $do_backend -eq 1 ]]; then
        echo ""
        echo "🔄 Restarting $SERVICE_NAME..."
        systemctl restart "$SERVICE_NAME"
        sleep 2
        if systemctl is-active --quiet "$SERVICE_NAME"; then
            echo "✔ Service is running"
        else
            echo "❌ Service failed to start. Check: journalctl -u $SERVICE_NAME -n 50"
            exit 1
        fi
    fi

    git rev-parse HEAD > "$STATE_FILE"

    echo ""
    echo "====================================="
    echo "✅ Deploy Completed: $(date)"
    echo "====================================="
}

# Everything above is only definitions; bash has read the whole file before
# `git pull` can change it.
main "$@"; exit $?
