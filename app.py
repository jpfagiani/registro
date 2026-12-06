from datetime import date

import getpass
import hashlib
import hmac
import json
import io
import os
import re
import secrets
import sqlite3
import sys
import time
import unicodedata
import zlib
from collections import Counter
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryFile

from backup import restore_selection, selected_groups, write_selection

from flask import Flask, abort, g, jsonify, request, send_file, send_from_directory
from PIL import Image, ImageOps, UnidentifiedImageError
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix

APP_DIR = Path(__file__).resolve().parent
DB = Path(os.environ.get("PAINEL_DB", "/var/lib/painel-registros/painel.sqlite3"))
COOKIE = "painel_sessao"
SESSION_SECONDS = 8 * 60 * 60
IDLE_SECONDS = 5 * 60
FIELDS = {
    "nome": 300, "matricula": 64, "vulgo": 1500, "vinculo": 512,
    "funcao": 12000, "local": 3000, "repercussao": 12000,
    "ocorrencias": 30000, "informacoes": 30000, "faltas_detalhadas": 30000,
}
ROLES = ("admin", "editor", "consulta")
PHOTO_CATEGORIES = ("principal", "trajetoria", "tatuagem", "diversas", "repercussao")
PHOTO_LIMIT = 8 * 1024 * 1024
app = Flask(__name__, static_folder=None)
app.config["MAX_CONTENT_LENGTH"] = 24 * 1024 * 1024
app.json.ensure_ascii = False
app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1)


@contextmanager
def database():
    db = sqlite3.connect(DB, timeout=10)
    db.row_factory = sqlite3.Row
    db.create_function("normalize", 1, record_key, deterministic=True)
    db.create_function("compact", 1, compact_key, deterministic=True)
    db.create_function("registration_key", 1, registration_key, deterministic=True)
    db.execute("PRAGMA foreign_keys = ON")
    try:
        with db:
            yield db
    finally:
        db.close()


def migrate_user_roles(db):
    # Preserve user IDs and the sessions and account states that reference them.
    db.execute("PRAGMA foreign_keys = OFF")
    try:
        with db:
            db.execute("BEGIN IMMEDIATE")
            schema = db.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'users'").fetchone()[0]
            if "'editor'" in schema:
                return
            db.execute("""
                CREATE TABLE users_new (
                    id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL,
                    password_hash TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('admin', 'editor', 'consulta'))
                )
            """)
            db.execute("INSERT INTO users_new SELECT id, username, password_hash, role FROM users")
            db.execute("DROP TABLE users")
            db.execute("ALTER TABLE users_new RENAME TO users")
            if db.execute("PRAGMA foreign_key_check").fetchone():
                raise sqlite3.IntegrityError("A migração de perfis encontrou referências inconsistentes.")
    finally:
        db.execute("PRAGMA foreign_keys = ON")


def initialize():
    with database() as db:
        db.execute("PRAGMA journal_mode = WAL")
        db.executescript("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('admin', 'editor', 'consulta'))
            );
            CREATE TABLE IF NOT EXISTS sessions (
                token_hash TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                expires INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS disabled_users (
                user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS audit (
                id INTEGER PRIMARY KEY,
                actor TEXT NOT NULL,
                action TEXT NOT NULL,
                target TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE INDEX IF NOT EXISTS audit_by_actor ON audit(actor, id);
            CREATE INDEX IF NOT EXISTS audit_by_action ON audit(action, id);
            CREATE TABLE IF NOT EXISTS records (
                record_key TEXT PRIMARY KEY, payload TEXT NOT NULL,
                version INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE IF NOT EXISTS record_notes (
                id INTEGER PRIMARY KEY,
                record_key TEXT NOT NULL REFERENCES records(record_key) ON DELETE CASCADE,
                observed_on TEXT NOT NULL,
                body TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            );
            CREATE INDEX IF NOT EXISTS notes_by_record ON record_notes(record_key, observed_on, id);
            CREATE TABLE IF NOT EXISTS photos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                record_key TEXT NOT NULL REFERENCES records(record_key) ON DELETE CASCADE,
                category TEXT NOT NULL CHECK(category IN ('principal', 'trajetoria', 'tatuagem', 'diversas', 'repercussao')),
                location TEXT NOT NULL, description TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                image BLOB
            );
            CREATE INDEX IF NOT EXISTS photos_by_record ON photos(record_key, category, id);
            CREATE UNIQUE INDEX IF NOT EXISTS one_main_photo ON photos(record_key) WHERE category = 'principal';
        """)
        migrate_user_roles(db)
        db.execute("BEGIN IMMEDIATE")
        for table, fields in (("sessions", ("tab_hash",)),
                              ("photos", ("observed_on", "tattoo_phase")),
                              ("records", ("created_at", "updated_at"))):
            present = {column["name"] for column in db.execute(f"PRAGMA table_info({table})")}
            for column in fields:
                if column not in present:
                    db.execute(f"ALTER TABLE {table} ADD COLUMN {column} TEXT")
        session_columns = {column["name"] for column in db.execute("PRAGMA table_info(sessions)")}
        if "last_activity" not in session_columns:
            db.execute("ALTER TABLE sessions ADD COLUMN last_activity INTEGER")
            db.execute("UPDATE sessions SET last_activity = MIN(?, expires - ?)",
                       (int(time.time()), SESSION_SECONDS))

        schema = db.execute("SELECT sql FROM sqlite_master WHERE name = 'photos' AND type = 'table'").fetchone()[0]
        if "'repercussao'" not in schema:
            # Preserve identifiers, image bytes, dates and indexes for existing installations.
            previous_sequence = db.execute("SELECT seq FROM sqlite_sequence WHERE name = 'photos'").fetchone()
            expanded = schema.replace("'diversas')", "'diversas', 'repercussao')", 1)
            if expanded == schema:
                raise RuntimeError("Formato da tabela de fotos incompatível com a migração.")
            db.execute(expanded.replace("CREATE TABLE photos", "CREATE TABLE photos_repercussao", 1))
            db.execute("INSERT INTO photos_repercussao SELECT * FROM photos")
            db.execute("DROP TABLE photos")
            db.execute("ALTER TABLE photos_repercussao RENAME TO photos")
            if previous_sequence is not None:
                db.execute("DELETE FROM sqlite_sequence WHERE name = 'photos'")
                db.execute("INSERT INTO sqlite_sequence(name, seq) VALUES ('photos', ?)", (previous_sequence[0],))
            db.execute("CREATE INDEX photos_by_record ON photos(record_key, category, id)")
            db.execute("CREATE UNIQUE INDEX one_main_photo ON photos(record_key) WHERE category = 'principal'")


def username_key(value):
    return value.strip().lower() if isinstance(value, str) else ""


def password_hash(password, salt=None):
    salt = salt or secrets.token_hex(16)
    derived = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 600_000)
    return salt + ":" + derived.hex()


def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def validate_credentials(username, password):
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{2,49}", username):
        raise ValueError("Use de 3 a 50 letras sem acento, números, pontos, traços ou sublinhados no usuário.")
    if not isinstance(password, str) or not 6 <= len(password) <= 256:
        raise ValueError("A senha deve ter de 6 a 256 caracteres.")


def record_key(value):
    normalized = unicodedata.normalize("NFD", (value or "").casefold())
    return "".join(char for char in normalized if unicodedata.category(char) != "Mn")


def format_registration(value):
    match = re.fullmatch(r"([0-9][0-9. ]*)(?:-([0-9]*))?", value.strip())
    if not match:
        return value.strip()
    digits = re.sub(r"[. ]", "", match[1])
    base = re.sub(r"(?<=[0-9])(?=(?:[0-9]{3})+$)", ".", digits)
    return base + ("-" + match[2] if match[2] else "")


def registration_key(value):
    return record_key(format_registration(value or ""))


def format_new_registration(row):
    row["matricula"] = format_registration(row["matricula"])
    if len(row["matricula"]) > FIELDS["matricula"]:
        raise ValueError("A matrícula formatada excede o limite de caracteres.")


def compact_key(value):
    return re.sub(r"[^a-z0-9]", "", record_key(value))


def audit(db, action, target="", actor=None):
    db.execute("INSERT INTO audit(actor, action, target) VALUES (?, ?, ?)",
               (actor if actor is not None else g.user["username"], action, target))


INCIDENT_FIELDS = {"data": 10, "comunicado": 200, "descricao": 4000,
                   "tipo": 10, "situacao": 20, "procedencia": 500}
INCIDENT_TYPES = ("", "Leve", "Média", "Grave")
INCIDENT_STATES = ("", "Em andamento", "Cancelada", "Concluída", "Sobrestada")


def validate_incidents(value):
    if not value:
        return ""
    try:
        entries = json.loads(value)
    except (ValueError, RecursionError) as error:
        raise ValueError("As faltas estruturadas estão em um formato inválido.") from error
    if not isinstance(entries, list) or len(entries) > 100:
        raise ValueError("Cadastre até 100 faltas por ficha.")
    checked = []
    for index, entry in enumerate(entries, start=1):
        if not isinstance(entry, dict) or set(entry) - INCIDENT_FIELDS.keys():
            raise ValueError(f"Falta {index}: dados inválidos.")
        item = {}
        for key, limit in INCIDENT_FIELDS.items():
            field = entry.get(key, "")
            if not isinstance(field, str) or len(field) > limit:
                raise ValueError(f"Falta {index}: campo inválido ou acima do limite.")
            item[key] = field.strip()
        if not any(item.values()):
            continue
        if not item["descricao"]:
            raise ValueError(f"Falta {index}: preencha a descrição.")
        if item["data"]:
            try:
                if date.fromisoformat(item["data"]).isoformat() != item["data"]:
                    raise ValueError()
            except ValueError as error:
                raise ValueError(f"Falta {index}: informe uma data válida.") from error
        if item["tipo"] not in INCIDENT_TYPES or item["situacao"] not in INCIDENT_STATES:
            raise ValueError(f"Falta {index}: tipo ou situação inválidos.")
        checked.append(item)
    if not checked:
        return ""
    result = json.dumps(checked, ensure_ascii=False, separators=(",", ":"))
    if len(result.encode("utf-16-le")) // 2 > FIELDS["faltas_detalhadas"]:
        raise ValueError("O conjunto de faltas detalhadas excede o tamanho permitido.")
    return result


def validate_record(obj):
    if not isinstance(obj, dict):
        raise ValueError("O registro deve conter os campos da ficha.")
    row = {}
    for field, limit in FIELDS.items():
        value = obj.get(field, "")
        if not isinstance(value, str) or len(value) > limit:
            raise ValueError("Campo inválido ou acima do limite: " + field + ".")
        row[field] = value.strip()
    if not row["nome"] or not record_key(row["matricula"]) or not row["local"]:
        raise ValueError("Preencha nome, matrícula e localização.")
    row["faltas_detalhadas"] = validate_incidents(row["faltas_detalhadas"])
    return row


def json_object():
    value = request.get_json()
    if not isinstance(value, dict):
        abort(400, "Dados inválidos.")
    return value


def administrator():
    if g.user["role"] != "admin":
        abort(403, "Apenas administradores podem executar esta ação.")


def contributor():
    if g.user["role"] not in ("admin", "editor"):
        abort(403, "Apenas editores e administradores podem executar esta ação nas fichas.")


def profile(user):
    return {"username": user["username"], "role": user["role"]}


@app.before_request
def authorize():
    if not request.path.startswith("/api/"):
        return
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        is_upload = request.path in ("/api/photos", "/api/photos/edit", "/api/photos/import-zip", "/api/backup/restore") and request.mimetype == "multipart/form-data"
        if request.headers.get("X-Painel-Request") != "1" or not (request.is_json or is_upload):
            abort(403, "Solicitação inválida.")
    if request.path == "/api/login" and request.method == "POST":
        return
    token = request.cookies.get(COOKIE, "")
    tab_token = request.headers.get("X-Painel-Tab", "")
    if not 20 <= len(token) <= 128 or not re.fullmatch(r"[A-Za-z0-9_-]{43}", tab_token):
        abort(401, "Entre para acessar o painel.")
    g.token_hash = token_hash(token)
    now = int(time.time())
    idle_cutoff = now - IDLE_SECONDS
    idle = False
    with database() as db:
        g.user = db.execute(
            "SELECT users.*, sessions.expires, sessions.last_activity "
            "FROM users JOIN sessions ON sessions.user_id = users.id "
            "WHERE sessions.token_hash = ? AND sessions.tab_hash = ? "
            "AND NOT EXISTS (SELECT 1 FROM disabled_users WHERE user_id = users.id)",
            (g.token_hash, token_hash(tab_token)),
        ).fetchone()
        if g.user is not None:
            idle = g.user["last_activity"] is None or g.user["last_activity"] <= idle_cutoff
            absolute_expired = g.user["expires"] <= now
            if idle or absolute_expired:
                removed = db.execute(
                    "DELETE FROM sessions WHERE token_hash = ? "
                    "AND (expires <= ? OR last_activity IS NULL OR last_activity <= ?)",
                    (g.token_hash, now, idle_cutoff),
                )
                if removed.rowcount:
                    audit(db, "session.idle" if idle else "session.expired")
                g.user = None
            elif request.path != "/api/logout" and g.user["last_activity"] < now:
                touched = db.execute(
                    "UPDATE sessions SET last_activity = MAX(last_activity, ?) "
                    "WHERE token_hash = ? AND expires > ? AND last_activity > ?",
                    (now, g.token_hash, now, idle_cutoff),
                )
                if not touched.rowcount:
                    g.user = None
    if g.user is None:
        abort(401, "Sessão encerrada por inatividade. Entre novamente." if idle
              else "Sessão encerrada. Entre novamente.")


@app.after_request
def headers(response):
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Content-Security-Policy"] = (
        "default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; "
        "img-src 'self' blob:; connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
    )
    if request.is_secure:
        response.headers["Strict-Transport-Security"] = "max-age=31536000"
    return response


@app.errorhandler(HTTPException)
def http_error(error):
    return jsonify(error=error.description), error.code


@app.errorhandler(ValueError)
def validation_error(error):
    return jsonify(error=str(error)), 400


@app.get("/healthz")
def health():
    with database() as db:
        db.execute("SELECT 1 FROM audit LIMIT 1").fetchone()
    return jsonify(ok=True)


@app.get("/")
def index():
    return send_from_directory(APP_DIR, "index.html")


@app.get("/assets/<any(painel.js, xlsx.js, 'brasao-login.png'):filename>")
def asset(filename):
    return send_from_directory(APP_DIR, filename)


@app.post("/api/login")
def login():
    obj = json_object()
    username = username_key(obj.get("username"))
    password = obj.get("password")
    if not isinstance(password, str) or len(password) > 256 or len(username) > 50:
        abort(401, "Usuário ou senha inválidos.")
    with database() as db:
        user = db.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        expected = user["password_hash"] if user else "0" * 32 + ":" + "0" * 64
        candidate = password_hash(password, expected.split(":")[0])
        if not hmac.compare_digest(expected, candidate) or user is None:
            abort(401, "Usuário ou senha inválidos.")
        db.execute("BEGIN IMMEDIATE")
        current = db.execute(
            "SELECT * FROM users WHERE id = ? AND NOT EXISTS "
            "(SELECT 1 FROM disabled_users WHERE user_id = users.id)", (user["id"],)
        ).fetchone()
        if current is None or current["password_hash"] != expected:
            abort(401, "Usuário ou senha inválidos.")
        user = current
        token = secrets.token_urlsafe(32)
        tab_token = secrets.token_urlsafe(32)
        now = int(time.time())
        db.execute("DELETE FROM sessions WHERE expires <= ?", (now,))
        previous = request.cookies.get(COOKIE, "")
        if 20 <= len(previous) <= 128:
            db.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash(previous),))
        db.execute("INSERT INTO sessions(token_hash, user_id, expires, tab_hash, last_activity) VALUES (?, ?, ?, ?, ?)",
                   (token_hash(token), user["id"], now + SESSION_SECONDS, token_hash(tab_token), now))
        audit(db, "session.login", actor=user["username"])
    response = jsonify(dict(profile(user), tab_token=tab_token))
    response.set_cookie(COOKIE, token, httponly=True,
                        samesite="Strict", secure=request.is_secure, path="/")
    return response


@app.get("/api/me")
def me():
    return jsonify(profile(g.user))


@app.post("/api/session/activity")
def session_activity():
    return jsonify(ok=True)


@app.post("/api/logout")
def logout():
    reason = json_object().get("reason")
    with database() as db:
        removed = db.execute("DELETE FROM sessions WHERE token_hash = ?", (g.token_hash,))
        if removed.rowcount:
            audit(db, "session.idle" if reason == "idle" else "session.logout")
    response = jsonify(ok=True)
    response.delete_cookie(COOKIE, httponly=True, samesite="Strict", secure=request.is_secure, path="/")
    return response


@app.get("/api/audit")
def list_audit():
    administrator()
    actor = request.args.get("usuario", "").strip()
    action = request.args.get("acao", "").strip()
    if len(actor) > 50 or len(action) > 80:
        abort(400, "Filtros de auditoria inválidos.")
    page = max(1, min(1_000_000, request.args.get("page", 1, type=int)))
    size = 50
    clauses, values = [], []
    if actor:
        clauses.append("actor = ?")
        values.append(actor)
    if action:
        clauses.append("action = ?")
        values.append(action)
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    with database() as db:
        db.execute("BEGIN")
        total = db.execute("SELECT COUNT(*) FROM audit" + where, values).fetchone()[0]
        events = [dict(row) for row in db.execute(
            "SELECT id, actor, action, target, created_at FROM audit" + where + " ORDER BY id DESC LIMIT ? OFFSET ?",
            (*values, size, (page - 1) * size),
        )]
        options = {}
        if request.args.get("options") == "1":
            options["usuarios"] = [row[0] for row in db.execute("SELECT DISTINCT actor FROM audit ORDER BY actor")]
            options["acoes"] = [row[0] for row in db.execute("SELECT DISTINCT action FROM audit ORDER BY action")]
    return jsonify(items=events, total=total, page=page, size=size, **options)


@app.route("/api/users", methods=["GET", "POST"])
def users():
    administrator()
    if request.method == "GET":
        with database() as db:
            return jsonify([dict(profile(user), active=not user["disabled"]) for user in db.execute(
                "SELECT username, role, EXISTS (SELECT 1 FROM disabled_users WHERE user_id = users.id) AS disabled "
                "FROM users ORDER BY username"
            )])
    obj = json_object()
    username = username_key(obj.get("username"))
    password = obj.get("password")
    role = obj.get("role")
    validate_credentials(username, password)
    if role not in ROLES:
        abort(400, "Selecione um perfil válido.")
    try:
        secret = password_hash(password)
        with database() as db:
            db.execute("INSERT INTO users(username, password_hash, role) VALUES (?, ?, ?)", (username, secret, role))
            audit(db, "user.created", username)
    except sqlite3.IntegrityError:
        abort(409, "Já existe um usuário com esse nome.")
    return jsonify(username=username, role=role), 201


@app.post("/api/users/manage")
def manage_user():
    administrator()
    obj = json_object()
    username = username_key(obj.get("username"))
    action = obj.get("action")
    role = obj.get("role")
    new_password = None
    if action == "password":
        validate_credentials(username, obj.get("password"))
        new_password = password_hash(obj["password"])
    elif action == "role" and role not in ROLES:
        abort(400, "Selecione um perfil válido.")
    elif action not in ("role", "disable", "enable", "revoke"):
        abort(400, "Ação inválida.")
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute(
            "SELECT 1 FROM sessions JOIN users ON sessions.user_id = users.id "
            "WHERE token_hash = ? AND expires > ? AND role = 'admin' AND NOT EXISTS "
            "(SELECT 1 FROM disabled_users WHERE user_id = users.id)",
            (g.token_hash, int(time.time())),
        ).fetchone() is None:
            abort(403, "A sessão administrativa precisa ser renovada.")
        user = db.execute("SELECT id FROM users WHERE username = ?", (username,)).fetchone()
        if user is None:
            abort(404, "Usuário não encontrado.")
        if username == g.user["username"] and (action == "disable" or (action == "role" and role != "admin")):
            abort(409, "Use outra conta administrativa para alterar seu próprio acesso.")
        user_id = user["id"]
        if action == "disable":
            db.execute("INSERT OR IGNORE INTO disabled_users VALUES (?)", (user_id,))
        elif action == "enable":
            db.execute("DELETE FROM disabled_users WHERE user_id = ?", (user_id,))
        elif action == "role":
            db.execute("UPDATE users SET role = ? WHERE id = ?", (role, user_id))
        elif action == "password":
            db.execute("UPDATE users SET password_hash = ? WHERE id = ?", (new_password, user_id))
        db.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        audit(db, "user." + action, username)
    return jsonify(ok=True, renew=username == g.user["username"])


RECORD_STATE = "COALESCE(json_extract(payload, '$.situacao'), 'ativo')"


def record_filter(args):
    state = args.get("situacao", "todos")
    if state not in ("ativo", "inativo", "todos"):
        abort(400, "Situação da ficha inválida.")
    clauses, values = ([RECORD_STATE + " = ?"], [state]) if state != "todos" else ([], [])
    q = record_key(args.get("q", "")[:300].strip())
    for field in ("local", "vinculo"):
        if args.get(field):
            clauses.append(f"json_extract(payload, '$.{field}') = ?")
            values.append(args[field])
    if q:
        fields = ("nome", "matricula", "vulgo")
        if args.get("mode") != "lookup":
            fields += ("funcao",)
        matches = [f"instr(normalize(json_extract(payload, '$.{field}')), ?) > 0" for field in fields]
        values.extend([q] * len(fields))
        compact = compact_key(q)
        if compact and (args.get("mode") == "lookup" or re.fullmatch(r"[0-9. -]+", q)):
            matches.append("instr(compact(record_key), ?) > 0")
            values.append(compact)
        clauses.append("(" + " OR ".join(matches) + ")")
    return (" WHERE " + " AND ".join(clauses) if clauses else ""), values


RECORD_ORDER = {
    "nome": "normalize(json_extract(payload, '$.nome')), record_key",
    "matricula": (
        "CASE WHEN compact(record_key) <> '' AND compact(record_key) NOT GLOB '*[^0-9]*' THEN 0 ELSE 1 END, "
        "CASE WHEN compact(record_key) <> '' AND compact(record_key) NOT GLOB '*[^0-9]*' "
        "THEN length(ltrim(compact(record_key), '0')) ELSE 0 END, "
        "CASE WHEN compact(record_key) <> '' AND compact(record_key) NOT GLOB '*[^0-9]*' "
        "THEN ltrim(compact(record_key), '0') ELSE record_key END, record_key"
    ),
}


@app.get("/api/records")
def list_records():
    where, values = record_filter(request.args)
    order = RECORD_ORDER.get(request.args.get("ordem", "nome"))
    if order is None:
        abort(400, "Ordenação inválida.")
    page = max(1, min(1_000_000, request.args.get("page", 1, type=int)))
    size = 50
    with database() as db:
        db.execute("BEGIN")
        total = db.execute("SELECT COUNT(*) FROM records" + where, values).fetchone()[0]
        result = db.execute(
            "SELECT record_key AS key, json_extract(payload, '$.nome') AS nome, "
            "json_extract(payload, '$.matricula') AS matricula, "
            "json_extract(payload, '$.vulgo') AS vulgo, "
            "json_extract(payload, '$.local') AS local, "
            "json_extract(payload, '$.vinculo') AS vinculo, " + RECORD_STATE + " AS situacao FROM records"
            + where + " ORDER BY " + order + " LIMIT ? OFFSET ?", (*values, size, (page - 1) * size)
        )
        items = [dict(row) for row in result]
    has_search = bool(request.args.get("q", "").strip())
    with database() as db:
        audit(db, "record.searched" if has_search else "record.listed",
              json.dumps({"count": total, "page": page, "filtered": bool(has_search or any(
                  request.args.get(field) for field in ("local", "vinculo")
              ) or request.args.get("situacao", "todos") != "todos")}))
    return jsonify(items=items, total=total, page=page, size=size)


@app.get("/api/record-filters")
def record_filters():
    with database() as db:
        return jsonify({field: [row[0] for row in db.execute(
            f"SELECT DISTINCT json_extract(payload, '$.{field}') AS value FROM records "
            "WHERE value <> '' ORDER BY value"
        )] for field in ("local", "vinculo")})


@app.get("/api/record")
def get_record():
    key = request.args.get("key", "")
    with database() as db:
        row = db.execute("SELECT payload, version, created_at, updated_at FROM records WHERE record_key = ?", (key,)).fetchone()
        if row is None:
            abort(404, "Ficha não encontrada.")
        audit(db, "record.viewed", key)
    return jsonify(dict(json.loads(row["payload"]), version=row["version"], key=key,
                        created_at=row["created_at"], updated_at=row["updated_at"]))


@app.post("/api/backup/download")
def download_backup():
    administrator()
    groups = selected_groups(json_object().get("groups"))
    output = TemporaryFile()
    try:
        with database() as db:
            db.execute("BEGIN")
            counts = write_selection(db, output, groups)
        with database() as db:
            audit(db, "backup.download", json.dumps(counts))
        output.seek(0)
        return send_file(output, mimetype="application/gzip", as_attachment=True,
                         download_name=f"registro-backup-{date.today()}.jsonl.gz")
    except BaseException:
        output.close()
        raise


@app.post("/api/backup/restore")
def restore_backup():
    administrator()
    upload = request.files.get("archive")
    if upload is None:
        abort(400, "Selecione um arquivo de backup.")
    groups = selected_groups(request.form.getlist("groups"))
    try:
        with database() as db:
            db.execute("BEGIN IMMEDIATE")
            counts = restore_selection(db, upload.stream, groups)
            audit(db, "backup.restore", json.dumps(counts))
    except sqlite3.IntegrityError:
        abort(400, "O backup contém dados incompatíveis. Nenhuma alteração foi salva.")
    return jsonify(counts)


@app.post("/api/exports")
def export_records():
    contributor()
    args = json_object()
    keys = args.pop("keys", None)
    excluded = args.pop("excluded", None)
    for selection in (keys, excluded):
        if selection is not None and (not isinstance(selection, list) or len(selection) > 20000
                or any(not isinstance(key, str) or not 1 <= len(key) <= 256 for key in selection)):
            abort(400, "Seleção de fichas inválida.")
    if keys is not None and (not keys or excluded is not None):
        abort(400, "Selecione fichas para exportar.")
    for field, value in args.items():
        if field not in ("q", "local", "vinculo", "key", "format", "situacao") or not isinstance(value, str) or len(value) > 4000:
            abort(400, "Filtro inválido.")
    if args.get("format") not in ("xlsx", "csv", "pdf"):
        abort(400, "Formato inválido.")
    where, values = record_filter(args)
    if "key" in args:
        where, values = " WHERE record_key = ?", [args["key"]]
    if keys is not None or excluded is not None:
        if "key" in args:
            abort(400, "Escolha uma ficha individual ou uma seleção de fichas.")
        condition = "record_key IN (SELECT value FROM json_each(?))"
        if excluded is not None:
            condition = "NOT (" + condition + ")"
        where += (" AND " if where else " WHERE ") + condition
        values.append(json.dumps(keys if keys is not None else excluded))
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        rows, total_bytes = [], 0
        for row in db.execute("SELECT payload FROM records" + where + " ORDER BY record_key LIMIT 20001", values):
            total_bytes += len(row[0].encode("utf-8"))
            if len(rows) >= 20000 or total_bytes > 24 * 1024 * 1024:
                abort(413, "A exportação excede o limite de volume. Aplique filtros.")
            rows.append(json.loads(row[0]))
        audit(db, "export." + args["format"], json.dumps({
            "count": len(rows), "selected": keys is not None or excluded is not None,
            **({"key": args["key"]} if "key" in args else {}),
        }, ensure_ascii=False))
    return jsonify(rows=rows)


RECORD_ACTIONS = {"inativar": "inativo", "reativar": "ativo", "excluir": None}


def record_action(args):
    action = args.get("action")
    if not isinstance(action, str) or action not in RECORD_ACTIONS:
        abort(400, "Ação de gerenciamento inválida.")
    return action


@app.post("/api/record-management/preview")
def preview_record_management():
    administrator()
    args = json_object()
    action = record_action(args)
    keys, excluded, filters = args.get("keys"), args.get("excluded"), args.get("filters", {})
    if (keys is None) == (excluded is None):
        abort(400, "Escolha os registros da operação.")
    selection = keys if keys is not None else excluded
    if (not isinstance(selection, list) or len(selection) > 20000
            or any(not isinstance(key, str) or not 1 <= len(key) <= 256 for key in selection)):
        abort(400, "Seleção de fichas inválida.")
    if not isinstance(filters, dict) or any(
        field not in ("q", "local", "vinculo", "situacao") or not isinstance(value, str) or len(value) > 4000
        for field, value in filters.items()
    ):
        abort(400, "Filtros inválidos.")
    where, values = record_filter(filters if excluded is not None else {"situacao": "todos"})
    condition = "record_key IN (SELECT value FROM json_each(?))"
    if excluded is not None:
        condition = "NOT (" + condition + ")"
    conditions = [condition]
    values.append(json.dumps(selection))
    if RECORD_ACTIONS[action] is not None:
        conditions.append(RECORD_STATE + " <> ?")
        values.append(RECORD_ACTIONS[action])
    where += (" AND " if where else " WHERE ") + " AND ".join(conditions)
    with database() as db:
        rows = db.execute("SELECT record_key AS key, version FROM records" + where
                          + " ORDER BY record_key LIMIT 20001", values).fetchall()
    if len(rows) > 20000:
        abort(413, "Selecione até 20.000 fichas por operação.")
    return jsonify(targets=[dict(row) for row in rows])


@app.post("/api/record-management")
def manage_records():
    administrator()
    args = json_object()
    action = record_action(args)
    if action == "excluir" and not (args.get("confirmation") is True or args.get("confirmation") == "EXCLUIR"):
        abort(400, "Confirme a exclusão definitiva.")
    targets = args.get("targets")
    if (not isinstance(targets, list) or not 1 <= len(targets) <= 20000 or any(
        not isinstance(item, dict) or not isinstance(item.get("key"), str)
        or not 1 <= len(item["key"]) <= 256 or type(item.get("version")) is not int
        or not 1 <= item["version"] < 2**63 for item in targets
    )):
        abort(400, "Seleção de fichas inválida.")
    if len({item["key"] for item in targets}) != len(targets):
        abort(400, "Há fichas repetidas na seleção.")
    match = (" WHERE (record_key, version) IN ("
             "SELECT json_extract(value, '$.key'), json_extract(value, '$.version') FROM json_each(?))")
    selection = json.dumps(targets)
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        if action == "excluir":
            result = db.execute("DELETE FROM records" + match, (selection,))
        else:
            result = db.execute("UPDATE records SET payload = json_set(payload, '$.situacao', ?), "
                                "version = version + 1, updated_at = CURRENT_TIMESTAMP" + match,
                                (RECORD_ACTIONS[action], selection))
        if result.rowcount != len(targets):
            abort(409, "Uma ficha mudou após a seleção. Reabra a confirmação.")
        for item in targets:
            audit(db, "record." + action, item["key"])
    return jsonify(count=len(targets))


@app.post("/api/records")
def save_record():
    contributor()
    obj = json_object()
    row = validate_record(obj.get("record"))
    version = obj.get("version")
    if version is None:
        format_new_registration(row)
    key = record_key(row["matricula"])
    payload = json.dumps(row, ensure_ascii=False)
    if version is not None and (type(version) is not int or version < 1):
        abort(400, "Versão da ficha inválida.")
    try:
        with database() as db:
            if version is None:
                db.execute("BEGIN IMMEDIATE")
                if db.execute("SELECT 1 FROM records WHERE registration_key(record_key) = ? LIMIT 1",
                              (registration_key(key),)).fetchone():
                    abort(409, "Já existe um registro com essa matrícula.")
                db.execute("INSERT INTO records(record_key, payload, created_at, updated_at) VALUES (?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)", (key, payload))
                next_version = 1
            else:
                result = db.execute(
                    "UPDATE records SET payload = json_set(?, '$.situacao', " + RECORD_STATE + ", "
                    "'$.faltas_detalhadas', CASE WHEN ? THEN ? "
                    "ELSE COALESCE(json_extract(payload, '$.faltas_detalhadas'), '') END), "
                    "version = version + 1, updated_at = CURRENT_TIMESTAMP WHERE record_key = ? AND version = ?",
                    (payload, "faltas_detalhadas" in obj["record"], row["faltas_detalhadas"], key, version),
                )
                if not result.rowcount:
                    abort(409, "A ficha mudou. Reabra a lista antes de editar novamente.")
                next_version = version + 1
            audit(db, "record.updated" if version is not None else "record.created", key)
            timestamps = db.execute(
                "SELECT created_at, updated_at, " + RECORD_STATE + " AS situacao, "
                "json_extract(payload, '$.faltas_detalhadas') AS faltas_detalhadas FROM records WHERE record_key = ?", (key,)
            ).fetchone()
    except sqlite3.IntegrityError:
        abort(409, "Já existe um registro com essa matrícula.")
    return jsonify(dict(row, key=key, version=next_version, **dict(timestamps)))


def import_rows(db, items):
    rows, problems = [], []
    seen = {registration_key(row[0]) for row in db.execute("SELECT record_key FROM records")}
    for item in items:
        if not isinstance(item, dict) or type(item.get("line")) is not int or item["line"] < 2:
            abort(400, "Número de linha inválido.")
        try:
            row = validate_record(item.get("record"))
            format_new_registration(row)
            key = record_key(row["matricula"])
            if not key:
                raise ValueError("A matrícula precisa conter caracteres identificáveis.")
            if registration_key(key) in seen:
                raise ValueError("Matrícula duplicada.")
            seen.add(registration_key(key))
            rows.append((item["line"], key, row))
        except ValueError as error:
            problems.append({"line": item["line"], "message": str(error)})
    return rows, problems


@app.post("/api/records/import")
@app.post("/api/records/import-preview")
def import_records():
    contributor()
    items = json_object().get("records")
    if not isinstance(items, list) or not 1 <= len(items) <= 20000:
        abort(400, "Envie de 1 a 20.000 registros por importação.")
    preview = request.path.endswith("-preview")
    with database() as db:
        db.execute("BEGIN" if preview else "BEGIN IMMEDIATE")
        rows, problems = import_rows(db, items)
        if preview:
            return jsonify(valid=[line for line, _, _ in rows], problems=problems)
        if problems:
            return jsonify(error="A importação mudou. Revise a planilha novamente.", problems=problems), 409
        db.executemany(
            "INSERT INTO records(record_key, payload, created_at, updated_at) VALUES (?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)",
            [(key, json.dumps(row, ensure_ascii=False)) for _, key, row in rows],
        )
        audit(db, "record.imported", str(len(rows)))
    return jsonify(imported=len(rows))


def normalize_photo(upload):
    if upload is None:
        abort(400, "Selecione uma foto.")
    return normalize_photo_bytes(upload.stream.read(PHOTO_LIMIT + 1))


def normalize_photo_bytes(raw):
    if len(raw) > PHOTO_LIMIT:
        abort(413, "A foto deve ter até 8 MB.")
    try:
        with Image.open(io.BytesIO(raw), formats=["JPEG", "PNG", "WEBP"]) as source:
            if source.width * source.height > 20_000_000:
                abort(413, "A resolução máxima é de 20 megapixels.")
            image = ImageOps.exif_transpose(source)
            image.thumbnail((1800, 1800))
            output = io.BytesIO()
            image.convert("RGB").save(output, format="JPEG", quality=86, optimize=True)
            return output.getvalue()
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError):
        abort(400, "Use uma foto válida em JPEG, PNG ou WebP.")


PHOTO_ARCHIVE_NAME = re.compile(r"([^#]{1,64})#([1-9][0-9]{0,5})?\.(?:jpe?g|png|webp)", re.IGNORECASE)
PHOTO_ARCHIVE_LIMIT = 23 * 1024 * 1024
PHOTO_ARCHIVE_UNPACKED_LIMIT = 40 * 1024 * 1024
RAR4_SIGNATURE = b"Rar!\x1a\x07\x00"
RAR5_SIGNATURE = b"Rar!\x1a\x07\x01\x00"


def check_photo_archive_limits(count, unpacked):
    if count > 80 or unpacked > PHOTO_ARCHIVE_UNPACKED_LIMIT:
        abort(413, "Divida o lote em arquivos de até 80 itens e 40 MB descompactados.")


def photo_candidate(filename, size, read_image, unsupported=None):
    if isinstance(filename, bytes):
        filename = filename.decode("utf-8", errors="replace")
    name = (filename or "").replace(chr(92), "/").rsplit("/", 1)[-1]
    item = {"arquivo": name[:180], "status": "ignorado"}
    match = PHOTO_ARCHIVE_NAME.fullmatch(name)
    if not match:
        item["motivo"] = "Nome fora do padrão matrícula# ou matrícula#número."
    elif unsupported:
        item["motivo"] = unsupported
    elif size < 0 or size > PHOTO_LIMIT:
        item["motivo"] = "A imagem deve ter até 8 MB."
    else:
        try:
            item["image"] = normalize_photo_bytes(read_image())
            item["matricula"] = match[1].strip()
            item["indice"] = match[2] or ""
        except HTTPException as error:
            item["motivo"] = error.description
    return item


def photos_from_zip(stream):
    def read_image(archive, entry):
        try:
            with archive.open(entry) as source:
                return source.read(PHOTO_LIMIT + 1)
        except (BadZipFile, RuntimeError, OSError, ValueError, zlib.error):
            abort(400, "Imagem danificada no ZIP.")

    try:
        with ZipFile(stream) as archive:
            files = [entry for entry in archive.infolist() if not entry.is_dir()]
            check_photo_archive_limits(len(files), sum(entry.file_size for entry in files))
            return [photo_candidate(
                entry.filename, entry.file_size, lambda: read_image(archive, entry),
                "Arquivo criptografado ou compactação incompatível."
                if entry.flag_bits & 1 or entry.compress_type not in (ZIP_STORED, ZIP_DEFLATED) else None
            ) for entry in files]
    except (BadZipFile, OSError, ValueError):
        abort(400, "O arquivo ZIP é inválido ou está danificado.")


def photos_from_rar(content, format_name):
    try:
        from libarchive import memory_reader
        from libarchive.exception import ArchiveError
    except (ImportError, OSError):
        abort(503, "O suporte a RAR requer o pacote python3-libarchive-c no servidor.")

    def read_image(entry):
        image = bytearray()
        for chunk in entry.get_blocks():
            if len(image) + len(chunk) > PHOTO_LIMIT:
                abort(413, "A foto deve ter até 8 MB.")
            image.extend(chunk)
        return bytes(image)

    candidates, unpacked = [], 0
    try:
        with memory_reader(content, format_name=format_name, filter_name="none") as archive:
            for entry in archive:
                if entry.isdir:
                    continue
                size = entry.size if entry.size is not None else -1
                unpacked += max(size, 0)
                check_photo_archive_limits(len(candidates) + 1, unpacked)
                regular = entry.isreg and not entry.islnk
                candidates.append(photo_candidate(
                    entry.pathname, size, lambda: read_image(entry),
                    None if regular else "O item não é um arquivo de imagem regular."
                ))
    except (ArchiveError, OSError, ValueError, TypeError):
        abort(400, "O RAR é inválido, está protegido por senha ou precisa de outro volume.")
    return candidates


def photos_from_archive(upload):
    if upload is None:
        abort(400, "Selecione um arquivo ZIP ou RAR.")
    stream = upload.stream
    signature = stream.read(8)
    if signature.startswith((RAR4_SIGNATURE, RAR5_SIGNATURE)):
        stream.seek(0)
        content = stream.read(PHOTO_ARCHIVE_LIMIT + 1)
        if len(content) > PHOTO_ARCHIVE_LIMIT:
            abort(413, "Divida o lote em arquivos de até 23 MB.")
        candidates = photos_from_rar(content, "rar5" if signature == RAR5_SIGNATURE else "rar")
    else:
        if not signature.startswith((b"PK\x03\x04", b"PK\x05\x06")):
            abort(400, "Envie um arquivo ZIP ou RAR válido.")
        stream.seek(0, os.SEEK_END)
        if stream.tell() > PHOTO_ARCHIVE_LIMIT:
            abort(413, "Divida o lote em arquivos de até 23 MB.")
        stream.seek(0)
        candidates = photos_from_zip(stream)
    if not candidates:
        abort(400, "O arquivo compactado está vazio.")
    return candidates


def plan_photo_import(db, candidates):
    resolved = {}
    for item in candidates:
        if "image" not in item:
            continue
        address = item["matricula"]
        if address not in resolved:
            row = db.execute("SELECT record_key, json_extract(payload, '$.nome') FROM records "
                             "WHERE record_key = ?", (record_key(address),)).fetchone()
            if row is None:
                query = "SELECT record_key, json_extract(payload, '$.nome') FROM records WHERE "
                alternatives = db.execute(query + "registration_key(record_key) = ? LIMIT 2",
                                          (registration_key(address),)).fetchall()
                if not alternatives and address.isascii() and address.isdecimal():
                    alternatives = db.execute(query + "compact(record_key) = ? LIMIT 2", (address,)).fetchall()
                row = alternatives[0] if len(alternatives) == 1 else None
                if len(alternatives) > 1:
                    resolved[address] = (None, "Mais de uma ficha corresponde à matrícula informada.")
            resolved.setdefault(address, (row, "Matrícula não encontrada."))
        row, failure = resolved[address]
        if row is None:
            item["motivo"] = failure
            continue
        item["key"], item["nome"] = row
        item["categoria"] = "tatuagem" if item["indice"] else "principal"
    counts = Counter((item["key"], item["indice"]) for item in candidates if "key" in item)
    seen_tattoos = set()
    for item in candidates:
        if "key" not in item:
            continue
        key, category, image = item["key"], item["categoria"], item["image"]
        if counts[key, item["indice"]] > 1:
            item["motivo"] = "Há mais de um arquivo para a mesma matrícula e posição."
            continue
        previous = db.execute("SELECT id, image FROM photos WHERE record_key = ? AND category = ? "
                              "AND (category = 'principal' OR image = ?) LIMIT 1",
                              (key, category, image)).fetchone()
        item["previous"] = previous["id"] if previous else None
        signature = key, hashlib.sha256(image).digest()
        if previous and image == previous["image"]:
            item["motivo"] = "Imagem já cadastrada."
        elif category == "tatuagem" and signature in seen_tattoos:
            item["motivo"] = "Imagem repetida no arquivo para a mesma ficha."
        else:
            item["status"] = "substituir" if previous else "novo"
            if category == "tatuagem":
                seen_tattoos.add(signature)
    fingerprint = []
    for item in candidates:
        row = {key: value for key, value in item.items() if key != "image"}
        if "image" in item:
            row["sha256"] = hashlib.sha256(item["image"]).hexdigest()
        fingerprint.append(row)
    digest = token_hash(json.dumps(fingerprint, sort_keys=True, ensure_ascii=False))
    return digest


@app.post("/api/photos/import-zip")
def import_photo_zip():
    contributor()
    mode = request.form.get("mode", "preview")
    if mode not in ("preview", "commit"):
        abort(400, "Etapa de importação inválida.")
    candidates = photos_from_archive(request.files.get("archive") or request.files.get("zip"))
    with database() as db:
        db.execute("BEGIN IMMEDIATE" if mode == "commit" else "BEGIN")
        digest = plan_photo_import(db, candidates)
        if mode == "preview":
            public_fields = ("arquivo", "matricula", "nome", "categoria", "status", "motivo")
            return jsonify(plan=digest, items=[{key: item[key] for key in public_fields if key in item}
                                              for item in candidates])
        if request.form.get("plan") != digest:
            abort(409, "O arquivo ou os destinos mudaram. Gere a prévia novamente.")
        replace = request.form.get("replace") == "1"
        total = 0
        for item in candidates:
            if item["status"] not in ("novo", "substituir") or (item["status"] == "substituir" and not replace):
                continue
            key, category, image = item["key"], item["categoria"], item["image"]
            if item["status"] == "substituir":
                db.execute("DELETE FROM photos WHERE id = ?", (item["previous"],))
            if category == "tatuagem" and db.execute(
                "SELECT 1 FROM photos WHERE record_key = ? AND category = 'tatuagem' AND image = ?", (key, image)
            ).fetchone():
                continue
            db.execute("INSERT INTO photos(record_key, category, location, description, image) VALUES (?, ?, '', '', ?)",
                       (key, category, image))
            audit(db, "photo.imported", key + ":" + category)
            total += 1
    return jsonify(imported=total, ignored=len(candidates) - total)


@app.route("/api/photos", methods=["GET", "POST"])
def photos():
    if request.method == "GET":
        key = record_key(request.args.get("matricula", "").strip())
        with database() as db:
            result = db.execute(
                "SELECT id, category, location, description, created_at, observed_on, tattoo_phase, image IS NOT NULL AS has_image FROM photos "
                "WHERE record_key = ? ORDER BY id DESC",
                (key,),
            ).fetchall()
        return jsonify([dict(item) for item in result])
    contributor()
    key = record_key(request.form.get("matricula", "").strip())
    category = request.form.get("category", "")
    location = request.form.get("location", "").strip()
    description = request.form.get("description", "").strip()
    if category not in PHOTO_CATEGORIES or len(location) > 300 or len(description) > 1000:
        abort(400, "Categoria, localização ou descrição inválida.")
    if category == "tatuagem" and (not location or not description):
        abort(400, "Informe a localização no corpo e a descrição da tatuagem.")
    observed_on = request.form.get("observed_on")
    observed_on = event_date(observed_on) if observed_on else None
    phase = request.form.get("tattoo_phase")
    if category == "tatuagem" and (phase not in ("inclusao", "unidade") or not observed_on):
        abort(400, "Informe a origem e a data da observação da tatuagem.")
    if category != "tatuagem":
        phase = None
    upload = request.files.get("photo")
    image = None if category == "tatuagem" and not upload else normalize_photo(upload)
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM records WHERE record_key = ?", (key,)).fetchone() is None:
            abort(404, "Ficha não encontrada.")
        if category == "principal":
            db.execute("DELETE FROM photos WHERE record_key = ? AND category = 'principal'", (key,))
        db.execute(
            "INSERT INTO photos(record_key, category, location, description, image, observed_on, tattoo_phase) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (key, category, location, description, image, observed_on, phase),
        )
        audit(db, "photo.added", key + ":" + category)
    return jsonify(ok=True), 201


def event_date(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        abort(400, "Informe uma data válida.")
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        abort(400, "Informe uma data válida.")


@app.post("/api/tattoo-classification")
def classify_tattoo():
    contributor()
    obj = json_object()
    phase, photo_id = obj.get("phase"), obj.get("id")
    if phase not in ("inclusao", "unidade") or type(photo_id) is not int or not 1 <= photo_id < 2**63:
        abort(400, "Informe uma classificação válida.")
    observed_on = event_date(obj["observed_on"]) if obj.get("observed_on") else None
    location, description = obj.get("location"), obj.get("description")
    if any(value is not None and (not isinstance(value, str) or len(value) > limit)
           for value, limit in ((location, 300), (description, 1000))):
        abort(400, "Localização ou descrição inválida.")
    with database() as db:
        result = db.execute(
            "UPDATE photos SET tattoo_phase = ?, observed_on = ?, location = COALESCE(?, location), "
            "description = COALESCE(?, description) "
            "WHERE id = ? AND category = 'tatuagem' AND tattoo_phase IS NULL",
            (phase, observed_on, location.strip() if location is not None else None,
             description.strip() if description is not None else None, photo_id),
        )
        if not result.rowcount:
            abort(409, "Esta tatuagem já foi classificada ou não está disponível.")
        audit(db, "photo.classified", str(photo_id))
    return jsonify(ok=True)


@app.route("/api/record-notes", methods=["GET", "POST"])
def record_notes():
    if request.method == "GET":
        with database() as db:
            rows = db.execute(
                "SELECT body, observed_on, created_at FROM record_notes WHERE record_key = ? "
                "ORDER BY observed_on DESC, id DESC", (request.args.get("key", ""),),
            ).fetchall()
        return jsonify([dict(row) for row in rows])
    contributor()
    obj = json_object()
    key, body = obj.get("key"), obj.get("body")
    observed_on = event_date(obj.get("observed_on"))
    if not isinstance(key, str) or not isinstance(body, str) or not body.strip() or len(body) > 30000:
        abort(400, "Informe o texto da anotação (até 30.000 caracteres).")
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        if not db.execute("SELECT 1 FROM records WHERE record_key = ?", (key,)).fetchone():
            abort(404, "Ficha não encontrada.")
        db.execute("INSERT INTO record_notes(record_key, observed_on, body) VALUES (?, ?, ?)",
                   (key, observed_on, body.strip()))
        audit(db, "record.note_added", key)
    return jsonify(ok=True), 201


@app.post("/api/photos/view")
def audit_photo_view():
    obj = json_object()
    key, photo_id = obj.get("key"), obj.get("id")
    if not isinstance(key, str) or not 1 <= len(key) <= 256 or type(photo_id) is not int or not 1 <= photo_id < 2**63:
        abort(400, "Imagem inválida.")
    with database() as db:
        photo = db.execute("SELECT 1 FROM photos WHERE id = ? AND record_key = ? AND image IS NOT NULL",
                           (photo_id, key)).fetchone()
        if photo is None:
            abort(404, "Imagem não encontrada nesta ficha.")
        audit(db, "photo.viewed", key + ":" + str(photo_id))
    return jsonify(ok=True)


@app.post("/api/photos/edit")
def edit_photo():
    contributor()
    key = record_key(request.form.get("matricula", "").strip())
    photo_id = request.form.get("id", type=int)
    location = request.form.get("location", "").strip()
    description = request.form.get("description", "").strip()
    phase = request.form.get("tattoo_phase") or None
    if not photo_id or not 1 <= photo_id < 2**63 or len(location) > 300 or len(description) > 1000:
        abort(400, "Imagem, localização ou descrição inválida.")
    if phase not in (None, "inclusao", "unidade"):
        abort(400, "Origem da tatuagem inválida.")
    date_value = request.form.get("observed_on")
    observed_on = event_date(date_value) if date_value else None
    upload = request.files.get("photo")
    image = normalize_photo(upload) if upload else None
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        previous = db.execute("SELECT category, tattoo_phase FROM photos WHERE id = ? AND record_key = ?",
                              (photo_id, key)).fetchone()
        if previous is None:
            abort(404, "Imagem não encontrada nesta ficha.")
        tattoo = previous["category"] == "tatuagem"
        db.execute("UPDATE photos SET description = ?, location = ?, observed_on = ?, "
                   "tattoo_phase = ?, image = COALESCE(?, image) WHERE id = ? AND record_key = ?",
                   (description, location if tattoo else "", observed_on,
                    (phase or previous["tattoo_phase"]) if tattoo else None, image, photo_id, key))
        audit(db, "photo.updated", key + ":" + str(photo_id))
    return jsonify(ok=True)


@app.post("/api/photos/delete")
def delete_photos():
    administrator()
    obj = json_object()
    key = obj.get("key")
    ids = obj.get("ids")
    if (not isinstance(key, str) or not key or len(key) > 256 or not isinstance(ids, list)
            or not 1 <= len(ids) <= 20000 or any(type(item) is not int or not 1 <= item < 2**63 for item in ids)
            or len(set(ids)) != len(ids)):
        abort(400, "Seleção de imagens inválida.")
    if obj.get("confirmation") != "EXCLUIR":
        abort(400, "Confirme a exclusão das imagens.")
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        result = db.execute("DELETE FROM photos WHERE record_key = ? "
                            "AND id IN (SELECT value FROM json_each(?))", (key, json.dumps(ids)))
        if result.rowcount != len(ids):
            abort(409, "Alguma imagem selecionada mudou ou não pertence à ficha. Atualize a seleção.")
        for photo_id in ids:
            audit(db, "photo.deleted", key + ":" + str(photo_id))
    return jsonify(count=len(ids))


@app.get("/api/photos/<int:photo_id>")
def get_photo(photo_id):
    with database() as db:
        row = db.execute("SELECT image FROM photos WHERE id = ?", (photo_id,)).fetchone()
    if row is None or row["image"] is None:
        abort(404, "Foto não encontrada.")
    return send_file(io.BytesIO(row["image"]), mimetype="image/jpeg", max_age=0)


def first_admin():
    initialize()
    with database() as db:
        if db.execute("SELECT 1 FROM users LIMIT 1").fetchone():
            print("Contas existentes preservadas.")
            return
    if not sys.stdin.isatty():
        raise SystemExit("Execute a instalação em um terminal interativo.")
    while True:
        try:
            username = username_key(input("Primeiro usuário administrador: "))
            password = getpass.getpass("Senha do administrador (mínimo de 6 caracteres): ")
            validate_credentials(username, password)
            if password != getpass.getpass("Confirme a senha: "):
                raise ValueError("As senhas não coincidem.")
        except ValueError as error:
            print(error)
            continue
        secret = password_hash(password)
        with database() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM users LIMIT 1").fetchone() is None:
                db.execute("INSERT INTO users(username, password_hash, role) VALUES (?, ?, 'admin')", (username, secret))
        print("Administrador inicial configurado.")
        break


if __name__ == "__main__":
    if sys.argv[1:] != ["init"]:
        raise SystemExit("Uso: python3 app.py init")
    first_admin()
