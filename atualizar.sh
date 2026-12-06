#!/bin/sh
set -eu

if [ "$(id -u)" -ne 0 ]; then
    echo 'Execute: sudo sh atualizar.sh' >&2
    exit 1
fi

cd "$(dirname "$0")"
app_dir=/opt/painel-registros
db=/var/lib/painel-registros/painel.sqlite3
unit_dir=/etc/systemd/system
service=painel-registros.service
timer=painel-registros-backup.timer
app_files='app.py index.html painel.js xlsx.js brasao-login.png backup.py configuracoes.py backup-diario.sh'
unit_files='painel-registros.service painel-registros-backup.service painel-registros-backup.timer'

if [ ! -f "$db" ] || [ ! -f "$app_dir/app.py" ] || [ ! -f "$unit_dir/$service" ]; then
    echo 'Instalação existente não encontrada. Para instalar, execute sudo sh instalar.sh.' >&2
    exit 1
fi
for file in $app_files $unit_files; do
    if [ ! -f "$file" ]; then
        echo "Arquivo ausente no pacote: $file" >&2
        exit 1
    fi
done

exec 9>/run/lock/painel-registros-atualizar.lock
if ! flock -n 9; then
    echo 'Já existe uma atualização do painel em andamento.' >&2
    exit 1
fi

if ! /usr/bin/python3 -c 'import libarchive' >/dev/null 2>&1; then
    apt-get update
    apt-get install -y python3-libarchive-c
fi

health() {
    attempt=0
    until health_error=$(curl --noproxy '*' -fsS --max-time 3 http://127.0.0.1:8189/healthz 2>&1 >/dev/null); do
        attempt=$((attempt + 1))
        if [ "$attempt" -ge 8 ]; then
            printf '%s\n' 'O painel interno não respondeu após 8 tentativas.' "$health_error" >&2
            return 1
        fi
        sleep 1
    done
}

umask 077
backup_dir=$(mktemp -d /var/backups/painel-registros-atualizacao.XXXXXXXX)
mkdir "$backup_dir/app" "$backup_dir/units"
for file in $app_files; do
    if [ -e "$app_dir/$file" ]; then cp -a "$app_dir/$file" "$backup_dir/app/"; fi
done
for file in $unit_files; do
    if [ -e "$unit_dir/$file" ]; then cp -a "$unit_dir/$file" "$backup_dir/units/"; fi
done

was_active=0
if systemctl is-active --quiet "$service"; then was_active=1; fi
changed=0
rollback() {
    result=$?
    trap - EXIT HUP INT TERM
    if [ "$result" -eq 0 ]; then return; fi
    set +e
    failed=0
    if [ "$changed" -eq 1 ]; then
        systemctl stop "$service" || failed=1
        for file in $app_files; do
            if [ -e "$backup_dir/app/$file" ]; then
                cp -a "$backup_dir/app/$file" "$app_dir/$file" || failed=1
            else
                rm -f "$app_dir/$file" || failed=1
            fi
        done
        for file in $unit_files; do
            if [ -e "$backup_dir/units/$file" ]; then
                cp -a "$backup_dir/units/$file" "$unit_dir/$file" || failed=1
            else
                rm -f "$unit_dir/$file" || failed=1
            fi
        done
        systemctl daemon-reload || failed=1
    fi
    if [ "$was_active" -eq 1 ]; then systemctl start "$service" || failed=1; fi
    if [ "$failed" -eq 0 ]; then
        echo 'A atualização falhou. A versão anterior foi mantida ou restaurada.' >&2
    else
        echo 'A atualização falhou e o retorno automático ficou incompleto. Verifique o serviço.' >&2
    fi
    echo "Arquivos preservados em $backup_dir" >&2
    exit "$result"
}
trap rollback EXIT
trap 'exit 1' HUP INT TERM

systemctl stop "$service"
python3 backup.py "$db" "$backup_dir/painel.sqlite3"
changed=1
install -m 0644 $app_files "$app_dir/"
install -m 0644 $unit_files "$unit_dir/"
runuser -u painel-registros -- sh -c 'umask 077; python3 /opt/painel-registros/app.py init'
systemctl daemon-reload
systemctl start "$service"
health
if systemctl is-active --quiet "$timer"; then
    systemctl restart "$timer"
fi
trap - EXIT HUP INT TERM

echo "Painel atualizado. Cópia verificada em $backup_dir"
echo 'Use o endereço HTTPS habitual e confira o acesso pelo navegador.'
