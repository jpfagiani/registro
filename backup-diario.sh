#!/bin/sh
set -eu
directory=/var/lib/painel-registros-backups
file="$directory/painel-$(date -u +%Y%m%dT%H%M%SZ).sqlite3"
pending=$(mktemp -d "$directory/.pending.XXXXXXXX")
trap 'rm -f "$pending/painel.sqlite3"; rmdir "$pending"' EXIT
python3 /opt/painel-registros/backup.py /var/lib/painel-registros/painel.sqlite3 "$pending/painel.sqlite3"
mv -n "$pending/painel.sqlite3" "$file"
find "$directory" -maxdepth 1 -type f -name 'painel-????????T??????Z.sqlite3' -mtime +14 -delete
