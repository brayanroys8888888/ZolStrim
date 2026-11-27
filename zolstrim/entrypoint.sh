#!/bin/sh
# Demarrage du conteneur web : base a jour, table du cache, puis le serveur.
set -e
python manage.py migrate --noinput
python manage.py createcachetable
python manage.py ensure_superuser
exec gunicorn zolstrim.wsgi:application \
    --bind 0.0.0.0:8000 \
    --workers "${GUNICORN_WORKERS:-2}" --threads "${GUNICORN_THREADS:-4}" \
    --timeout 30 --access-logfile - --forwarded-allow-ips="*"
