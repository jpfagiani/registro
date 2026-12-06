#!/bin/sh
set -eu

if [ "$(id -u)" -ne 0 ]; then
    echo 'Execute: sudo sh instalar.sh' >&2
    exit 1
fi
if [ ! -t 0 ]; then
    echo 'Execute em um terminal interativo para configurar o primeiro administrador.' >&2
    exit 1
fi

cd "$(dirname "$0")"
apt-get update
apt-get install -y nginx python3-flask python3-pil gunicorn curl sqlite3 iproute2 openssl

if ! id painel-registros >/dev/null 2>&1; then
    useradd --system --user-group --home-dir /var/lib/painel-registros --shell /usr/sbin/nologin painel-registros
fi
install -d -m 0755 /opt/painel-registros
install -d -o painel-registros -g painel-registros -m 0700 /var/lib/painel-registros
if [ -f /var/lib/painel-registros/painel.sqlite3 ]; then
    backup_dir=$(mktemp -d /var/backups/painel-registros.XXXXXXXX)
    python3 backup.py /var/lib/painel-registros/painel.sqlite3 "$backup_dir/painel.sqlite3"
    for backup_file in /opt/painel-registros/app.py /opt/painel-registros/index.html /opt/painel-registros/painel.js /opt/painel-registros/xlsx.js /opt/painel-registros/brasao-login.png /etc/systemd/system/painel-registros.service /etc/nginx/sites-available/painel-registros; do
        if [ -f "$backup_file" ]; then
            cp -p "$backup_file" "$backup_dir/"
        fi
    done
    echo "Cópia anterior disponível em $backup_dir"
fi
install -m 0644 app.py index.html painel.js xlsx.js brasao-login.png backup.py configuracoes.py backup-diario.sh /opt/painel-registros/
runuser -u painel-registros -- sh -c 'umask 077; python3 /opt/painel-registros/app.py init'

install -m 0644 painel-registros.service painel-registros-backup.service painel-registros-backup.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable painel-registros nginx
systemctl restart painel-registros
attempt=0
until curl -fsS --max-time 3 http://127.0.0.1:8189/healthz >/dev/null; do
    attempt=$((attempt + 1))
    if [ "$attempt" -ge 8 ]; then
        echo 'O serviço não respondeu. Consulte journalctl -u painel-registros.' >&2
        exit 1
    fi
    sleep 1
done
systemctl enable --now painel-registros-backup.timer
<<<<<<< HEAD
if ! python3 rede.py; then
    echo 'O painel respondeu internamente, mas o acesso HTTPS não foi concluído.' >&2
    echo 'Para retomar sem reinstalar, execute sudo python3 rede.py nesta pasta.' >&2
    exit 1
fi
echo 'Instalação concluída. O endereço HTTPS acima passou no teste de acesso local.'
=======
python3 rede.py
>>>>>>> feaddcdc71bf8e9629053d253bb6e344b9c38c5b
