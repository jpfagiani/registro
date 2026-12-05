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
from contextlib import contextmanager
from pathlib import Path

from flask import Flask, abort, g, jsonify, request, send_file, send_from_directory
from PIL import Image, ImageOps, UnidentifiedImageError
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix

APP_DIR = Path(__file__).resolve().parent
DB = Path(os.environ.get("PAINEL_DB", "/var/lib/painel-registros/painel.sqlite3"))
COOKIE = "painel_sessao"
SESSION_SECONDS = 8 * 60 * 60
FIELDS = {
    "nome": 300, "matricula": 64, "vulgo": 1500, "vinculo": 512,
    "funcao": 12000, "local": 3000, "repercussao": 12000,
    "ocorrencias": 30000, "informacoes": 30000,
}
ROLES = ("admin", "consulta")
PHOTO_CATEGORIES = ("principal", "trajetoria", "tatuagem", "diversas")
PHOTO_LIMIT = 8 * 1024 * 1024
app = Flask(__name__, static_folder=None)
app.config["MAX_CONTENT_LENGTH"] = 24 * 1024 * 1024
app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1)


@contextmanager
def database():
    db = sqlite3.connect(DB, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    try:
        with db:
            yield db
    finally:
        db.close()


def initialize():
    with database() as db:
        db.execute("PRAGMA journal_mode = WAL")
        db.executescript("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('admin', 'consulta'))
            );
            CREATE TABLE IF NOT EXISTS sessions (
                token_hash TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                expires INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS records (
                record_key TEXT PRIMARY KEY, payload TEXT NOT NULL,
                version INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE IF NOT EXISTS photos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                record_key TEXT NOT NULL REFERENCES records(record_key) ON DELETE CASCADE,
                category TEXT NOT NULL CHECK(category IN ('principal', 'trajetoria', 'tatuagem', 'diversas')),
                location TEXT NOT NULL, description TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                image BLOB
            );
            CREATE INDEX IF NOT EXISTS photos_by_record ON photos(record_key, category, id);
            CREATE UNIQUE INDEX IF NOT EXISTS one_main_photo ON photos(record_key) WHERE category = 'principal';
        """)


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
    if not isinstance(password, str) or not 12 <= len(password) <= 256:
        raise ValueError("A senha deve ter de 12 a 256 caracteres.")


def record_key(value):
    normalized = unicodedata.normalize("NFD", value.casefold())
    return "".join(char for char in normalized if unicodedata.category(char) != "Mn")


def validate_record(obj):
    if not isinstance(obj, dict):
        raise ValueError("O registro deve conter os campos da ficha.")
    row = {}
    for field, limit in FIELDS.items():
        value = obj.get(field, "")
        if not isinstance(value, str) or len(value) > limit:
            raise ValueError("Campo inválido ou acima do limite: " + field + ".")
        row[field] = value.strip()
    if not all(row[field] for field in ("nome", "matricula", "local")):
        raise ValueError("Preencha nome, matrícula e localização.")
    return row


def json_object():
    value = request.get_json()
    if not isinstance(value, dict):
        abort(400, "Dados inválidos.")
    return value


def administrator():
    if g.user["role"] != "admin":
        abort(403, "Apenas administradores podem executar esta ação.")


def profile(user):
    return {"username": user["username"], "role": user["role"]}


@app.before_request
def authorize():
    if not request.path.startswith("/api/"):
        return
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        is_photo = request.path == "/api/photos" and request.mimetype == "multipart/form-data"
        if request.headers.get("X-Painel-Request") != "1" or not (request.is_json or is_photo):
            abort(403, "Solicitação inválida.")
    if request.path == "/api/login" and request.method == "POST":
        return
    token = request.cookies.get(COOKIE, "")
    if not 20 <= len(token) <= 128:
        abort(401, "Entre para acessar o painel.")
    g.token_hash = token_hash(token)
    with database() as db:
        g.user = db.execute(
            "SELECT users.* FROM users JOIN sessions ON sessions.user_id = users.id "
            "WHERE sessions.token_hash = ? AND sessions.expires > ?",
            (g.token_hash, int(time.time())),
        ).fetchone()
    if g.user is None:
        abort(401, "Sessão encerrada. Entre novamente.")


@app.after_request
def headers(response):
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@app.errorhandler(HTTPException)
def http_error(error):
    return jsonify(error=error.description), error.code


@app.errorhandler(ValueError)
def validation_error(error):
    return jsonify(error=str(error)), 400


@app.get("/")
def index():
    return send_from_directory(APP_DIR, "index.html")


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
        token = secrets.token_urlsafe(32)
        now = int(time.time())
        db.execute("DELETE FROM sessions WHERE expires <= ?", (now,))
        previous = request.cookies.get(COOKIE, "")
        if 20 <= len(previous) <= 128:
            db.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash(previous),))
        db.execute("INSERT INTO sessions VALUES (?, ?, ?)", (token_hash(token), user["id"], now + SESSION_SECONDS))
    response = jsonify(profile(user))
    response.set_cookie(COOKIE, token, max_age=SESSION_SECONDS, httponly=True,
                        samesite="Strict", secure=request.is_secure, path="/")
    return response


@app.get("/api/me")
def me():
    return jsonify(profile(g.user))


@app.post("/api/logout")
def logout():
    with database() as db:
        db.execute("DELETE FROM sessions WHERE token_hash = ?", (g.token_hash,))
    response = jsonify(ok=True)
    response.delete_cookie(COOKIE, httponly=True, samesite="Strict", secure=request.is_secure, path="/")
    return response


@app.route("/api/users", methods=["GET", "POST"])
def users():
    administrator()
    if request.method == "GET":
        with database() as db:
            return jsonify([profile(user) for user in db.execute("SELECT username, role FROM users ORDER BY username")])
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
    except sqlite3.IntegrityError:
        abort(409, "Já existe um usuário com esse nome.")
    return jsonify(username=username, role=role), 201


@app.get("/api/records")
def list_records():
    with database() as db:
        result = [dict(json.loads(row["payload"]), version=row["version"])
                  for row in db.execute("SELECT payload, version FROM records ORDER BY rowid")]
    return jsonify(result)


@app.post("/api/records")
def save_record():
    administrator()
    obj = json_object()
    row = validate_record(obj.get("record"))
    key = record_key(row["matricula"])
    version = obj.get("version")
    payload = json.dumps(row, ensure_ascii=False)
    if version is not None and (type(version) is not int or version < 1):
        abort(400, "Versão da ficha inválida.")
    try:
        with database() as db:
            if version is None:
                db.execute("INSERT INTO records(record_key, payload) VALUES (?, ?)", (key, payload))
                next_version = 1
            else:
                result = db.execute(
                    "UPDATE records SET payload = ?, version = version + 1 WHERE record_key = ? AND version = ?",
                    (payload, key, version),
                )
                if not result.rowcount:
                    abort(409, "A ficha mudou. Reabra a lista antes de editar novamente.")
                next_version = version + 1
    except sqlite3.IntegrityError:
        abort(409, "Já existe um registro com essa matrícula.")
    return jsonify(dict(row, version=next_version))


@app.post("/api/records/import")
def import_records():
    administrator()
    items = json_object().get("records")
    if not isinstance(items, list) or not 1 <= len(items) <= 20000:
        abort(400, "Envie de 1 a 20.000 registros por importação.")
    rows = [validate_record(item) for item in items]
    accepted = []
    with database() as db:
        for row in rows:
            result = db.execute(
                "INSERT INTO records(record_key, payload) VALUES (?, ?) ON CONFLICT(record_key) DO NOTHING",
                (record_key(row["matricula"]), json.dumps(row, ensure_ascii=False)),
            )
            if result.rowcount:
                accepted.append(dict(row, version=1))
    return jsonify(imported=len(accepted), skipped=len(rows) - len(accepted))


def normalize_photo(upload):
    if upload is None:
        abort(400, "Selecione uma foto.")
    raw = upload.stream.read(PHOTO_LIMIT + 1)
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


@app.route("/api/photos", methods=["GET", "POST"])
def photos():
    if request.method == "GET":
        key = record_key(request.args.get("matricula", "").strip())
        with database() as db:
            result = db.execute(
                "SELECT id, category, location, description, created_at, image IS NOT NULL AS has_image FROM photos "
                "WHERE record_key = ? ORDER BY id DESC",
                (key,),
            ).fetchall()
        return jsonify([dict(item) for item in result])
    administrator()
    key = record_key(request.form.get("matricula", "").strip())
    category = request.form.get("category", "")
    location = request.form.get("location", "").strip()
    description = request.form.get("description", "").strip()
    if category not in PHOTO_CATEGORIES or len(location) > 300 or len(description) > 1000:
        abort(400, "Categoria, localização ou descrição inválida.")
    if category == "tatuagem" and (not location or not description):
        abort(400, "Informe a localização no corpo e a descrição da tatuagem.")
    upload = request.files.get("photo")
    image = None if category == "tatuagem" and not upload else normalize_photo(upload)
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM records WHERE record_key = ?", (key,)).fetchone() is None:
            abort(404, "Ficha não encontrada.")
        if category == "principal":
            db.execute("DELETE FROM photos WHERE record_key = ? AND category = 'principal'", (key,))
        db.execute(
            "INSERT INTO photos(record_key, category, location, description, image) VALUES (?, ?, ?, ?, ?)",
            (key, category, location, description, image),
        )
    return jsonify(ok=True), 201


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
            password = getpass.getpass("Senha do administrador (mínimo de 12 caracteres): ")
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
