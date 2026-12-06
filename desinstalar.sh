#!/bin/sh
set -eu

app_dir=/opt/painel-registros
state_dir=/var/lib/painel-registros
backup_dir=/var/lib/painel-registros-backups
tls_dir=/etc/nginx/painel-registros-tls
unit_dir=/etc/systemd/system
nginx_site=/etc/nginx/sites-available/painel-registros
nginx_link=/etc/nginx/sites-enabled/painel-registros
service=painel-registros.service
backup_service=painel-registros-backup.service
timer=painel-registros-backup.timer

if [ "$#" -ne 0 ]; then
    echo 'Uso: sudo sh desinstalar.sh'
    case "$#" in
        1) case "$1" in -h|--help) exit 0 ;; esac ;;
    esac
    exit 2
fi
if [ "$(id -u)" -ne 0 ] || [ ! -t 0 ]; then
    echo 'Execute como administrador em um terminal interativo.' >&2
    exit 1
fi

exec 9>/run/lock/painel-registros-atualizar.lock
if ! flock -n 9; then
    echo 'Há outra atualização ou desinstalação do Registro em andamento.' >&2
    exit 1
fi

ask_yes_no() {
    while :; do
        printf '%s [s/N] ' "$1"
        if ! IFS= read -r answer; then return 1; fi
        case "$answer" in
            s|S|sim|SIM) return 0 ;;
            ''|n|N|nao|NAO|não|NÃO) return 1 ;;
            *) echo 'Responda S ou N.' ;;
        esac
    done
}

echo 'Serão removidos os arquivos da aplicação, os serviços systemd e o site Nginx do Portal de Registros.'
echo 'Os pacotes Debian compartilhados serão mantidos.'
purge=0
if ask_yes_no 'Deseja apagar a base de dados também?'; then
    purge=1
    echo 'Serão apagados a base ativa, os backups diários locais e os certificados do Registro.'
    echo 'Cópias em /var/backups e arquivos exportados ficam preservados.'
else
    echo 'A base, os backups diários e os certificados TLS serão preservados.'
fi
if ! ask_yes_no 'Confirma a desinstalação com as opções acima?'; then
    echo 'Desinstalação cancelada.'
    exit 1
fi

check_directory() {
    if [ -L "$1" ] || { [ -e "$1" ] && mountpoint -q -- "$1"; }; then
        echo "Caminho especial detectado em $1. Revise a instalação antes de remover." >&2
        exit 1
    fi
}
check_directory "$app_dir"
if [ "$purge" -eq 1 ]; then
    check_directory "$state_dir"
    check_directory "$backup_dir"
    check_directory "$tls_dir"
fi

if [ -e "$nginx_link" ] || [ -L "$nginx_link" ]; then
    if [ ! -L "$nginx_link" ] || [ "$(readlink -m -- "$nginx_link")" != "$nginx_site" ]; then
        echo "O caminho $nginx_link não aponta para a configuração esperada. Revise antes de prosseguir." >&2
        exit 1
    fi
fi
if [ -L "$nginx_site" ] || { [ -e "$nginx_site" ] && [ ! -f "$nginx_site" ]; }; then
    echo "O arquivo $nginx_site foi personalizado. Revise antes de prosseguir." >&2
    exit 1
fi

if [ -e "$nginx_site" ] || [ -L "$nginx_link" ]; then
    staging=$(mktemp -d /run/painel-registros-remocao.XXXXXXXX)
    rollback_nginx() {
        code=$?
        trap - EXIT HUP INT TERM
        if [ -f "$staging/site" ]; then
            mv -- "$staging/site" "$nginx_site" || echo "Configuração preservada em $staging/site" >&2
        fi
        if [ -L "$staging/link" ]; then
            mv -- "$staging/link" "$nginx_link" || echo "Atalho preservado em $staging/link" >&2
        fi
        rmdir -- "$staging" || :
        echo 'Não foi possível validar a remoção do site. A configuração anterior foi restaurada quando possível.' >&2
        exit "$code"
    }
    trap rollback_nginx EXIT
    trap 'exit 1' HUP INT TERM
    if [ -L "$nginx_link" ]; then mv -- "$nginx_link" "$staging/link"; fi
    if [ -f "$nginx_site" ]; then mv -- "$nginx_site" "$staging/site"; fi
    if command -v nginx >/dev/null 2>&1; then
        nginx -t
        if systemctl is-active --quiet nginx.service; then systemctl reload nginx.service; fi
    fi
    trap - EXIT HUP INT TERM
    rm -f -- "$staging/link" "$staging/site"
    rmdir -- "$staging"
fi

for unit in "$timer" "$backup_service" "$service"; do
    if [ -f "$unit_dir/$unit" ] || [ -L "$unit_dir/$unit" ]; then
        systemctl stop "$unit"
        if [ "$unit" != "$backup_service" ]; then systemctl disable "$unit"; fi
        rm -f -- "$unit_dir/$unit"
    fi
done
systemctl daemon-reload
rm -rf --one-file-system -- "$app_dir"

if [ "$purge" -eq 1 ]; then
    rm -rf --one-file-system -- "$state_dir" "$backup_dir" "$tls_dir"
    if getent passwd painel-registros | grep -Fq ":$state_dir:/usr/sbin/nologin"; then
        userdel painel-registros
    fi
    echo 'Registro desinstalado. A base ativa e os backups diários locais foram removidos.'
else
    echo 'Registro desinstalado. Base e backups diários preservados em /var/lib.'
fi
echo 'O Portal de Sistemas e os pacotes compartilhados do Debian foram preservados.'
