#!/usr/bin/env bash
# Sauvegarde de la base PostgreSQL (a lancer chaque nuit avec cron, voir DEPLOY.md).
# La sauvegarde contient les mots de passe de comptes CHIFFRES : garde la cle FERNET_KEYS a part.
set -euo pipefail
cd "$(dirname "$0")"
set -a; source .env; set +a

mkdir -p backups
file="backups/zolstrim-$(date +%F-%H%M).sql.gz"
docker compose exec -T db pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB" | gzip > "$file"

# Une sauvegarde vide ou minuscule veut dire que quelque chose a casse.
if [ "$(stat -c%s "$file")" -lt 2000 ]; then
  echo "ERREUR : sauvegarde suspecte ($file)" >&2
  exit 1
fi
find backups -name 'zolstrim-*.sql.gz' -mtime +14 -delete
echo "Sauvegarde : $file ($(du -h "$file" | cut -f1))"
