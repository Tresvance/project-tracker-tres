#!/bin/bash
# ─────────────────────────────────────────────
#  Project Tracker — Deploy (Django backend)
#  Non-interactive — safe to run via the Django admin Deploy Center.
#
#  bash /var/www/project-tracker-tres/deploy.sh           deploy what changed
#  bash /var/www/project-tracker-tres/deploy.sh --force   rebuild everything
#
#  The backend is rebuilt only if backend/ changed since the last successful
#  deploy (pip, migrate, collectstatic, restart). A failed deploy is retried
#  on the next run.
#  Log: /var/log/project-tracker-deploy.log
# ─────────────────────────────────────────────
set -Eeuo pipefail

PROJECT_DIR="${PROJECT_DIR:-/var/www/project-tracker-tres}"
BACKEND_DIR="$PROJECT_DIR/backend"
DJANGO_DIR="$BACKEND_DIR/project_tracker"
BRANCH="main"
SERVICE_NAME="project-tracker.service"
LOG_FILE="${LOG_FILE:-/var/log/project-tracker-deploy.log}"
STATE_FILE="$PROJECT_DIR/.git/last_deployed_commit"   # inside .git, so it is never committed
LOCK_FILE="/tmp/project-tracker-deploy.lock"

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
    local do_backend=1
    if [[ $force -eq 0 && -n "$deployed" ]] && git cat-file -e "${deployed}^{commit}" 2>/dev/null; then
        changed=$(git diff --name-only "$deployed" HEAD)
        grep -q '^backend/' <<<"$changed" || do_backend=0
        if [[ $do_backend -eq 0 ]]; then
            echo "ℹ️  No backend changes. Nothing to rebuild."
        fi
    fi

    # ── 2. Backend: dependencies, migrations, static ──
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

    # ── 3. Restart backend (last: this ends the admin's Deploy Center request) ──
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
