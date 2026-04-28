#!/usr/bin/env sh
set -e

# Ensure Django uses the correct settings module
export DJANGO_SETTINGS_MODULE=${DJANGO_SETTINGS_MODULE:-project.settings}

# Apply database migrations
python manage.py migrate --noinput

# Allow overriding the default command (e.g., runscheduler)
if [ "$#" -gt 0 ]; then
    exec "$@"
fi

# Start ASGI server (Channels-ready). Uses PORT env or defaults to 8000.
HOST="${HOST:-0.0.0.0}"
PORT="${PORT:-8000}"
DAPHNE_ACCESS_LOG="${DAPHNE_ACCESS_LOG:--}"
DAPHNE_SUPPRESS_ACCESS_PATH="${DAPHNE_SUPPRESS_ACCESS_PATH:-/api/pubsub/dashboard/live/}"

if [ "$DAPHNE_ACCESS_LOG" = "-" ] && [ -n "$DAPHNE_SUPPRESS_ACCESS_PATH" ]; then
    exec sh -c "daphne -b \"$HOST\" -p \"$PORT\" --access-log - project.routing:application 2>&1 | grep --line-buffered -F -v \"\\\"GET $DAPHNE_SUPPRESS_ACCESS_PATH\\\"\""
fi

exec daphne -b "$HOST" -p "$PORT" --access-log "$DAPHNE_ACCESS_LOG" project.routing:application
