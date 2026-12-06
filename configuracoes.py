"""Selective offline copy of settings owned by the Debian host."""
import argparse
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import tempfile
import zipfile


FIXED = {
    "nginx": ("etc/nginx/sites-available/painel-registros",),
    "servicos": ("etc/systemd/system/painel-registros.service",
                 "etc/systemd/system/painel-registros-backup.service",
                 "etc/systemd/system/painel-registros-backup.timer"),
    "rede": ("etc/network/interfaces", "etc/resolv.conf"),
}
PATTERNS = {
    "tls": re.compile(r"etc/nginx/painel-registros-tls/[0-9.]+/(ca\.crt|server\.(crt|key))"),
    "rede": re.compile(r"etc/(network/interfaces\.d|NetworkManager/system-connections|systemd/network)/[a-zA-Z0-9_.-]+"),
}
LABELS = {"nginx": "Nginx: IP, porta e rede autorizada", "tls": "Certificados e chaves TLS",
          "servicos": "Unidades systemd do painel", "rede": "Configurações de rede e DNS do Debian"}
ROOT = Path("/")


def choose(groups):
    command = ["whiptail", "--title", "Registro Institucional", "--checklist",
               "Espaço para marcar; Tab e Enter para confirmar.", "17", "75", "6",
               "tudo", "Selecionar tudo", "OFF"]
    for group in groups:
        command.extend((group, LABELS[group], "OFF"))
    outcome = subprocess.run(command, stderr=subprocess.PIPE, text=True, check=False)
    if outcome.returncode:
        raise SystemExit("Operação cancelada.")
    selected = [item.strip('"') for item in outcome.stderr.split()]
    return list(groups) if "tudo" in selected else selected


def known(group, name):
    return name in FIXED.get(group, ()) or bool(group in PATTERNS and PATTERNS[group].fullmatch(name))


def allowed(group, name):
    if not known(group, name) or any(part in (".", "..") for part in PurePosixPath(name).parts):
        return False
    target = ROOT / name
    return target.resolve() == target


def config_files(group):
    paths = [ROOT / name for name in FIXED.get(group, ())]
    if group == "tls":
        paths.extend((ROOT / "etc/nginx/painel-registros-tls").glob("*/*"))
    if group == "rede":
        for directory in ("etc/network/interfaces.d", "etc/NetworkManager/system-connections", "etc/systemd/network"):
            paths.extend((ROOT / directory).glob("*"))
    return [item for item in paths if item.is_file() and allowed(group, item.relative_to(ROOT).as_posix())]


def make_archive(filename, groups):
    fd = os.open(filename, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as output, zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
            for group in groups:
                for item in config_files(group):
                    archive.write(item, group + "/" + item.relative_to(ROOT).as_posix())
    except BaseException:
        filename.unlink(missing_ok=True)
        raise


def saved_entries(archive):
    entries = {}
    for item in archive.infolist():
        group, _, name = item.filename.partition("/")
        if group not in LABELS or not known(group, name) or item.is_dir() or item.file_size > 1024 * 1024 or item.filename in entries or len(entries) >= 500:
            raise ValueError("Arquivo de configurações inesperado.")
        entries[item.filename] = (group, name)
    return entries


def restore_archive(filename, groups):
    with zipfile.ZipFile(filename) as archive:
        entries = [(entry, name) for entry, (group, name) in saved_entries(archive).items() if group in groups]
        if not entries:
            raise ValueError("Nenhuma configuração dos grupos selecionados está no arquivo.")
        if any(not allowed(entry.split("/", 1)[0], name) for entry, name in entries):
            raise ValueError("O servidor contém um caminho redirecionado. Revise os arquivos antes de restaurar.")
        if len(entries) > 500:
            raise ValueError("O arquivo contém configurações demais.")
        contents = [(ROOT / name, archive.read(entry)) for entry, name in entries]
    for target, _ in contents:
        print(target)
    if input("Esses arquivos serão substituídos. Serviços e rede não serão reiniciados. Digite RESTAURAR: ") != "RESTAURAR":
        raise SystemExit("Operação cancelada.")
    prior_dir = Path(tempfile.mkdtemp(prefix="painel-config.", dir=ROOT / "var/backups"))
    for target, _ in contents:
        if target.exists():
            prior = prior_dir / target.relative_to(ROOT)
            prior.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target, prior)
    print(f"Arquivos anteriores: {prior_dir}", flush=True)
    applied = []
    try:
        for target, content in contents:
            secret = target.suffix == ".key" or "system-connections" in target.parts
            target.parent.mkdir(mode=0o700 if secret else 0o755, parents=True, exist_ok=True)
            fd, pending = tempfile.mkstemp(dir=target.parent)
            try:
                with os.fdopen(fd, "wb") as output:
                    output.write(content)
                os.chmod(pending, 0o600 if secret else 0o644)
                os.replace(pending, target)
            finally:
                Path(pending).unlink(missing_ok=True)
            applied.append(target)
    except BaseException:
        for target in reversed(applied):
            prior = prior_dir / target.relative_to(ROOT)
            if prior.exists():
                shutil.copy2(prior, target)
            else:
                target.unlink(missing_ok=True)
        raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Backup seletivo das configurações do Debian")
    parser.add_argument("acao", choices=("exportar", "restaurar"))
    parser.add_argument("arquivo", type=Path)
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.exit(1, "Execute como root no Debian.\n")
    if args.acao == "restaurar" and (os.environ.get("SSH_CONNECTION") or os.environ.get("SSH_TTY")):
        parser.exit(1, "Use o console local para restaurar configurações.\n")
    try:
        if args.acao == "exportar":
            groups = choose(LABELS)
        else:
            with zipfile.ZipFile(args.arquivo) as archive:
                groups = choose(dict.fromkeys(group for group, _ in saved_entries(archive).values()))
        if not groups:
            parser.exit(1, "Selecione pelo menos um grupo.\n")
        if args.acao == "exportar":
            make_archive(args.arquivo, groups)
            print(f"Backup gerado: {args.arquivo}")
        else:
            restore_archive(args.arquivo, groups)
            print("Arquivos restaurados. Valide o Nginx e revise a rede antes de recarregar os serviços.")
    except (OSError, ValueError, zipfile.BadZipFile) as error:
        parser.exit(1, f"{error}\n")
