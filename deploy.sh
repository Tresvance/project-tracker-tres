#!/bin/bash
# ─────────────────────────────────────────────
#  Project Tracker — Deploy (backend + frontend)
#  Non-interactive — safe to run via the Django admin Deploy Center or cron.
#
#  ./deploy.sh              pull; deploy only the parts that changed
#  ./deploy.sh --force      deploy backend and frontend even if nothing changed
#  ./deploy.sh --backend    force the backend only
#  ./deploy.sh --frontend   force the frontend only
#  ./deploy.sh --deps       also run pip install (normally only when requirements.txt changed)
#
#  "Changed" means since the last successful deploy, so a failed deploy is
#  retried on the next run. Migrations are NEVER created here: if the server
#  has migration files that are not in git, or the models and the committed
#  migrations disagree, the deploy stops before anything is restarted.
#  Log: /var/log/project-tracker-deploy.log
# ─────────────────────────────────────────────
set -Eeuo pipefail

PROJECT_DIR="${PROJECT_DIR:-/var/www/project-tracker-tres}"
BACKEND_DIR="$PROJECT_DIR/backend"
DJANGO_DIR="$BACKEND_DIR/project_tracker"          # where manage.py lives
FRONTEND_DIR="$PROJECT_DIR/frontend"
FRONTEND_WEB_ROOT="${FRONTEND_WEB_ROOT:-/var/www/project-tracker}"   # Nginx serves the React build from here
BRANCH="main"
SERVICE_NAME="project-tracker.service"
LOG_FILE="${LOG_FILE:-/var/log/project-tracker-deploy.log}"
STATE_FILE="$PROJECT_DIR/.git/last_deployed_commit"   # inside .git, so it is never committed
LOCK_FILE="/tmp/project-tracker-deploy.lock"
PY="$BACKEND_DIR/venv/bin/python"
PIP="$BACKEND_DIR/venv/bin/pip"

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

check_migrations() {
    # Migration files must come from git. Files made on the server (makemigrations,
    # makemigrations --merge) fork the migration history and break later deploys.
    local stray
    stray=$(git -C "$PROJECT_DIR" status --porcelain --untracked-files=all -- backend | grep '/migrations/.*\.py$' || true)
    if [[ -n "$stray" ]]; then
        echo "❌ Migration files on the server that don't match git:"
        echo "$stray"
        echo "   Never run makemigrations on the server. Make migrations on your PC,"
        echo "   commit and push them; move these files away, then deploy again."
        echo "   Nothing was migrated or restarted."
        exit 1
    fi

    # The models must match the committed migrations (also catches conflicting migrations).
    local out
    if ! out=$("$PY" manage.py makemigrations --check --dry-run 2>&1); then
        echo "$out"
        echo "❌ The models and the migration files in git don't match."
        echo "   Run makemigrations on your PC, commit and push, then deploy again."
        echo "   Nothing was migrated or restarted."
        exit 1
    fi
}

main() {
    local force_backend=0 force_frontend=0 force_deps=0 arg
    for arg in "$@"; do
        case "$arg" in
            --force)    force_backend=1; force_frontend=1 ;;
            --backend)  force_backend=1 ;;
            --frontend) force_frontend=1 ;;
            --deps)     force_deps=1; force_backend=1 ;;
            *) echo "Unknown option: $arg (use --force, --backend, --frontend or --deps)"; exit 1 ;;
        esac
    done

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
    trap 'echo ""; echo "❌ Deploy FAILED at line $LINENO: $BASH_COMMAND"; echo "   Fix it and run ./deploy.sh again: the failed part is retried."' ERR

    echo "====================================="
    echo "🚀 Deploy Started: $(date)"
    echo "====================================="

    # ── 1. Pull latest code ───────────────────────
    echo "📌 Fetching latest code on branch: $BRANCH"
    cd "$PROJECT_DIR"
    git fetch origin "$BRANCH"

    local remote deployed changed=""
    remote=$(git rev-parse "origin/$BRANCH")
    deployed=$(cat "$STATE_FILE" 2>/dev/null || true)

    if [[ $force_backend -eq 0 && $force_frontend -eq 0 && "$deployed" == "$remote" ]]; then
        echo "✅ Already deployed: $(git log -1 --format='%h %s' "$remote")"
        echo "   Nothing to do. Run with --force to redeploy anyway."
        exit 0
    fi

    git merge --ff-only "origin/$BRANCH"
    echo "✔ Code at $(git log -1 --format='%h %s')"

    # Work out what changed since the last successful deploy.
    local do_backend=$force_backend do_frontend=$force_frontend reqs_changed=$force_deps npm_changed=0
    if [[ -n "$deployed" ]] && git cat-file -e "${deployed}^{commit}" 2>/dev/null; then
        changed=$(git diff --name-only "$deployed" HEAD)
        if grep -q '^backend/' <<<"$changed"; then do_backend=1; fi
        if grep -q '^frontend/' <<<"$changed"; then do_frontend=1; fi
        if grep -qx 'backend/requirements.txt' <<<"$changed"; then reqs_changed=1; fi
        if grep -qE '^frontend/package(-lock)?\.json$' <<<"$changed"; then npm_changed=1; fi
    else
        echo "ℹ️  No record of a previous deploy: deploying everything."
        do_backend=1; do_frontend=1; reqs_changed=1; npm_changed=1
    fi

    if [[ $do_backend -eq 0 && $do_frontend -eq 0 ]]; then
        echo "ℹ️  No backend or frontend changes. Nothing to rebuild."
    fi

    # ── 2. Build frontend (nothing goes live yet) ──
    echo ""
    if [[ $do_frontend -eq 1 ]]; then
        echo "🎨 Building frontend..."
        load_node
        cd "$FRONTEND_DIR"
        if [[ $npm_changed -eq 1 || ! -d node_modules ]]; then
            echo "📥 Installing npm packages..."
            npm ci --no-audit --no-fund
        fi
        npm run build
        echo "✔ Frontend built"
    else
        echo "⏭️  Frontend unchanged, skipping build"
    fi

    # ── 3. Backend: dependencies, migrations, static ──
    echo ""
    if [[ $do_backend -eq 1 ]]; then
        if [[ $reqs_changed -eq 1 ]]; then
            echo "⚙️  Installing backend dependencies..."
            "$PIP" install -r "$BACKEND_DIR/requirements.txt" --quiet --disable-pip-version-check
            echo "✔ Dependencies installed"
        else
            echo "⏭️  requirements.txt unchanged, skipping pip install (use --deps to force)"
        fi

        echo ""
        echo "🔎 Checking migrations..."
        cd "$DJANGO_DIR"
        check_migrations
        echo "✔ Migration files match git"

        echo ""
        echo "📦 Running migrations..."
        "$PY" manage.py migrate --noinput
        echo "✔ Migrations applied"

        echo ""
        echo "🗂️  Collecting static files..."
        "$PY" manage.py collectstatic --noinput -v 0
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
        nginx -t -q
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
            echo "❌ Service failed to start. Last log lines:"
            journalctl -u "$SERVICE_NAME" -n 25 --no-pager || true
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
# `git merge` can change it.
main "$@"; exit $?
