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
apt-get install -y nginx python3-flask python3-pil gunicorn

if ! id painel-registros >/dev/null 2>&1; then
    useradd --system --user-group --home-dir /var/lib/painel-registros --shell /usr/sbin/nologin painel-registros
fi
install -d -m 0755 /opt/painel-registros
install -d -o painel-registros -g painel-registros -m 0700 /var/lib/painel-registros
install -m 0644 app.py index.html /opt/painel-registros/
runuser -u painel-registros -- sh -c 'umask 077; python3 /opt/painel-registros/app.py init'

install -m 0644 painel-registros.service /etc/systemd/system/painel-registros.service
install -m 0644 painel-registros.nginx.conf /etc/nginx/sites-available/painel-registros
if [ ! -e /etc/nginx/sites-enabled/painel-registros ] && [ ! -L /etc/nginx/sites-enabled/painel-registros ]; then
    ln -s /etc/nginx/sites-available/painel-registros /etc/nginx/sites-enabled/painel-registros
fi

nginx -t
systemctl daemon-reload
systemctl enable painel-registros nginx
systemctl restart painel-registros
systemctl start nginx
systemctl reload nginx
echo 'Painel instalado. Abra http://127.0.0.1:8080 no Debian ou use um túnel SSH.'
