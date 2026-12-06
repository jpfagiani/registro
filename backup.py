"""Create and verify a standalone SQLite snapshot."""
import argparse
import base64
import binascii
import gzip
import json
import os
import re
import sqlite3
import sys
from contextlib import closing
from datetime import date, datetime
from pathlib import Path


def copy_database(source: Path, target: Path):
    with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as original:
        fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(fd)
        try:
            with closing(sqlite3.connect(target)) as copy:
                original.backup(copy)
                if copy.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                    raise ValueError("A cópia falhou na verificação de integridade.")
                if copy.execute("PRAGMA foreign_key_check").fetchone():
                    raise ValueError("A cópia tem referências inconsistentes.")
        except BaseException:
            target.unlink(missing_ok=True)
            raise



# Order matters: dependent data is restored after its parent records.
GROUPS = {
    "fichas": ("records", ("record_key", "payload", "version", "created_at", "updated_at")),
    "fotos": ("photos", ("record_key", "category", "location", "description", "created_at", "observed_on", "tattoo_phase", "image")),
    "anotacoes": ("record_notes", ("record_key", "observed_on", "body", "created_at")),
    "contas": ("users", ("username", "password_hash", "role", "disabled")),
    "auditoria": ("audit", ("actor", "action", "target", "created_at")),
}
FORMAT = "registro-seletivo-v1"
MAX_LINE = 8 * 1024 * 1024
MAX_DECODED = 2 * 1024 * 1024 * 1024


def selected_groups(selected):
    if not isinstance(selected, list) or not selected or any(
        not isinstance(item, str) or item not in GROUPS for item in selected
    ):
        raise ValueError("Selecione pelo menos um grupo válido.")
    return [group for group in GROUPS if group in selected]


def write_selection(db, output, selected):
    groups = selected_groups(selected)
    counts = {}
    with gzip.open(output, "wt", encoding="utf-8", compresslevel=3) as archive:
        archive.write(json.dumps({"format": FORMAT, "groups": groups}) + "\n")
        for group in groups:
            table, columns = GROUPS[group]
            if group == "contas":
                query = ("SELECT username, password_hash, role, "
                         "EXISTS(SELECT 1 FROM disabled_users WHERE user_id = users.id) FROM users")
            else:
                query = f"SELECT {', '.join(columns)} FROM {table}"
            counts[group] = 0
            for row in db.execute(query):
                values = list(row)
                if group == "fotos" and values[-1] is not None:
                    values[-1] = base64.b64encode(values[-1]).decode("ascii")
                archive.write(json.dumps([group, values], ensure_ascii=False) + "\n")
                counts[group] += 1
    return counts


def archive_rows(source):
    total = 0
    try:
        with gzip.GzipFile(fileobj=source) as archive:
            while line := archive.readline(MAX_LINE + 1):
                total += len(line)
                if len(line) > MAX_LINE or total > MAX_DECODED:
                    raise ValueError("O conteúdo descompactado ultrapassa o limite permitido.")
                yield json.loads(line)
    except (OSError, EOFError, UnicodeError, binascii.Error) as error:
        raise ValueError("Arquivo de backup inválido ou incompleto.") from error


def restore_selection(db, source, selected):
    requested = selected_groups(selected)
    lines = archive_rows(source)
    try:
        header = next(lines, None)
        if not isinstance(header, dict) or header.get("format") != FORMAT:
            raise ValueError("Use um backup seletivo gerado pelo Registro Institucional.")
        available = selected_groups(header.get("groups"))
        counts = {group: {"restaurados": 0, "mantidos": 0} for group in requested if group in available}
        if not counts:
            raise ValueError("O arquivo não contém nenhum dos grupos selecionados.")
        order = {group: index for index, group in enumerate(GROUPS)}
        last = -1
        for item in lines:
            if not isinstance(item, list) or len(item) != 2 or item[0] not in available:
                raise ValueError("O backup contém uma linha inválida.")
            group, values = item
            if order[group] < last or not isinstance(values, list) or len(values) != len(GROUPS[group][1]):
                raise ValueError("O backup contém dados fora do formato esperado.")
            last = order[group]
            if group not in counts:
                continue
            inserted = restore_row(db, group, values)
            counts[group]["restaurados" if inserted else "mantidos"] += 1
    finally:
        lines.close()
    return counts


def restore_row(db, group, values):
    table, columns = GROUPS[group]
    integer_fields = {"version", "disabled"}
    optional_fields = {"created_at", "updated_at", "observed_on", "tattoo_phase", "image"}
    for name, value in zip(columns, values):
        if value is None and name in optional_fields:
            continue
        if name in integer_fields:
            valid = type(value) is int and 0 <= value < 2**63
        else:
            valid = isinstance(value, str) and "\x00" not in value
        if not valid:
            raise ValueError("O backup contém um campo inválido.")
        if name == "observed_on":
            date.fromisoformat(value)
        elif name in ("created_at", "updated_at"):
            datetime.strptime(value, "%Y-%m-%d %H:%M:%S")
    if group == "contas":
        username, password, role, disabled = values
        if (not re.fullmatch(r"[a-z0-9][a-z0-9._-]{2,49}", username)
                or not re.fullmatch(r"[0-9a-f]{32}:[0-9a-f]{64}", password)
                or role not in ("admin", "editor", "consulta") or disabled not in (0, 1)):
            raise ValueError("O backup contém uma conta inválida.")
        cursor = db.execute("INSERT INTO users(username,password_hash,role) VALUES (?,?,?) "
                            "ON CONFLICT(username) DO NOTHING", (username, password, role))
        if cursor.rowcount and disabled:
            db.execute("INSERT INTO disabled_users VALUES (?)", (cursor.lastrowid,))
        return bool(cursor.rowcount)
    if group == "fichas":
        payload = json.loads(values[1])
        required = ("nome", "matricula", "local")
        if (not isinstance(payload, dict) or any(not isinstance(value, str) for value in payload.values())
                or any(not payload.get(field, "").strip() for field in required) or values[2] < 1):
            raise ValueError("O backup contém uma ficha inválida.")
    if group in ("fotos", "anotacoes") and not db.execute(
        "SELECT 1 FROM records WHERE record_key = ?", (values[0],)
    ).fetchone():
        raise ValueError("Há fotos ou anotações sem ficha correspondente. Selecione também Fichas.")
    if group == "fotos" and values[-1] is not None:
        try:
            values[-1] = base64.b64decode(values[-1], validate=True)
        except (ValueError, binascii.Error) as error:
            raise ValueError("O backup contém uma imagem inválida.") from error
    if group != "fichas" and db.execute(
        f"SELECT 1 FROM {table} WHERE " + " AND ".join(f"{column} IS ?" for column in columns), values
    ).fetchone():
        return False
    if group == "fotos" and values[1] == "principal" and db.execute(
        "SELECT 1 FROM photos WHERE record_key = ? AND category = 'principal'", (values[0],)
    ).fetchone():
        return False
    placeholders = ",".join("?" for _ in columns)
    conflict = " ON CONFLICT(record_key) DO NOTHING" if group == "fichas" else ""
    return bool(db.execute(
        f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({placeholders})" + conflict, values
    ).rowcount)


def selective_console():
    parser = argparse.ArgumentParser(description="Backup seletivo do Registro Institucional")
    parser.add_argument("operation", choices=("exportar", "restaurar"))
    parser.add_argument("file", type=Path)
    parser.add_argument("groups", nargs="+", choices=list(GROUPS))
    options = parser.parse_args(sys.argv[2:])
    source = Path(os.environ.get("PAINEL_DB", "/var/lib/painel-registros/painel.sqlite3"))
    with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=rw", uri=True)) as db:
        db.execute("PRAGMA foreign_keys = ON")
        if options.operation == "exportar":
            fd = os.open(options.file, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            try:
                with os.fdopen(fd, "wb") as output, db:
                    db.execute("BEGIN")
                    result = write_selection(db, output, options.groups)
            except BaseException:
                options.file.unlink(missing_ok=True)
                raise
        else:
            with options.file.open("rb") as archive, db:
                db.execute("BEGIN IMMEDIATE")
                result = restore_selection(db, archive, options.groups)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "seletivo":
        selective_console()
        raise SystemExit(0)
    if len(sys.argv) != 3:
        raise SystemExit("Uso: python3 backup.py ORIGEM DESTINO_NOVO")
    copy_database(Path(sys.argv[1]), Path(sys.argv[2]))
    print("Cópia verificada:", sys.argv[2])
