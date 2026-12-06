"""Smoke checks against a temporary SQLite database and Flask test client."""
import io
import sqlite3
import tempfile
import unittest
from pathlib import Path

from PIL import Image

import app as painel
from backup import copy_database


class Smoke(unittest.TestCase):
    def test_upgrade_and_user_flows(self):
        with tempfile.TemporaryDirectory() as directory:
            painel.DB = Path(directory) / "panel.sqlite3"
            with painel.database() as db:
                db.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL, "
                           "password_hash TEXT NOT NULL, role TEXT NOT NULL)")
                db.execute("CREATE TABLE records (record_key TEXT PRIMARY KEY, payload TEXT NOT NULL, "
                           "version INTEGER NOT NULL DEFAULT 1)")
                db.execute("INSERT INTO records VALUES (?, ?, ?)",
                           ("legacy", '{"nome":"Ficha anterior","matricula":"legacy","local":"A"}', 2))
                db.execute("INSERT INTO users VALUES (1, ?, ?, 'admin')",
                           ("gestor", painel.password_hash("gestor-teste-longo")))
            painel.initialize()
            painel.initialize()
            painel.app.testing = True
            admin = painel.app.test_client()
            reader = painel.app.test_client()
            headers = {"X-Painel-Request": "1"}

            def post(client, endpoint, **payload):
                return client.post("/api/" + endpoint, json=payload, headers=headers)

            self.assertEqual(admin.get("/healthz").status_code, 200)
            for asset in ("painel.js", "xlsx.js", "brasao-login.png"):
                with admin.get("/assets/" + asset) as response:
                    self.assertEqual(response.status_code, 200)
            self.assertEqual(reader.get("/api/records").status_code, 401)
            response = post(admin, "login", username="gestor", password="gestor-teste-longo")
            self.assertEqual(response.status_code, 200)
            self.assertIn("HttpOnly", response.headers["Set-Cookie"])
            self.assertEqual(admin.get("/api/record?key=legacy").json["version"], 2)
            self.assertEqual(post(admin, "users", username="leitor", password="leitor-teste-longo",
                                  role="consulta").status_code, 201)
            self.assertEqual(post(reader, "login", username="leitor", password="leitor-teste-longo").status_code, 200)
            self.assertEqual(post(reader, "exports", format="xlsx").status_code, 403)
            self.assertEqual(post(reader, "records", record={}).status_code, 403)
            self.assertEqual(admin.post("/api/logout", json={}).status_code, 403)

            row = {"nome": "Pessoa Fictícia", "matricula": "AB-001", "local": "A", "informacoes": "Texto de teste"}
            self.assertEqual(post(admin, "records", record=row).json["version"], 1)
            listed = reader.get("/api/records?mode=lookup&q=ab001").json
            self.assertEqual(listed["items"][0]["key"], "ab-001")
            self.assertNotIn("informacoes", listed["items"][0])
            self.assertEqual(reader.get("/api/record?key=ab-001").json["informacoes"], "Texto de teste")
            self.assertEqual(reader.get("/api/record-filters").json["local"], ["A"])
            self.assertEqual(post(admin, "records", record=row, version=1).json["version"], 2)
            self.assertEqual(post(admin, "records", record=row, version=1).status_code, 409)

            valid = [{"line": 2, "record": dict(row, matricula="B-" + str(i))} for i in range(51)]
            for line, item in enumerate(valid, 2):
                item["line"] = line
            invalid = {"line": 53, "record": dict(row, matricula="X" * 65)}
            preview = post(admin, "records/import-preview", records=[*valid, invalid]).json
            self.assertEqual(preview["valid"], list(range(2, 53)))
            self.assertEqual(preview["problems"][0]["line"], 53)
            self.assertEqual(post(admin, "records/import", records=[*valid, invalid]).status_code, 409)
            self.assertEqual(post(admin, "records/import", records=valid).json["imported"], 51)
            self.assertEqual(len(reader.get("/api/records").json["items"]), 50)
            self.assertEqual(len(reader.get("/api/records?page=2").json["items"]), 3)

            image = io.BytesIO()
            Image.new("RGB", (32, 32)).save(image, format="PNG")
            image.seek(0)
            self.assertEqual(admin.post("/api/photos", headers=headers, data={
                "matricula": "AB-001", "category": "principal", "photo": (image, "test.png"),
            }).status_code, 201)
            photos = reader.get("/api/photos?matricula=AB-001").json
            self.assertEqual(reader.get("/api/photos/" + str(photos[0]["id"])).mimetype, "image/jpeg")
            self.assertEqual(len(post(admin, "exports", format="csv", local="A").json["rows"]), 53)
            self.assertIsNotNone(reader.get("/api/record?key=ab-001").json["created_at"])
            self.assertIsNone(reader.get("/api/record?key=legacy").json["created_at"])
            tattoo = {"matricula": "AB-001", "category": "tatuagem", "location": "Braço",
                      "description": "Registro de teste", "observed_on": "2026-12-05"}
            self.assertEqual(admin.post("/api/photos", headers=headers, data=tattoo, content_type="multipart/form-data").status_code, 400)
            self.assertEqual(admin.post("/api/photos", headers=headers, data=dict(
                tattoo, tattoo_phase="inclusao"), content_type="multipart/form-data").status_code, 201)
            with painel.database() as db:
                photo_id = db.execute("INSERT INTO photos(record_key, category, location, description) "
                                      "VALUES ('ab-001', 'tatuagem', 'Perna', 'Legado')").lastrowid
            self.assertEqual(post(admin, "tattoo-classification", id=photo_id, phase="unidade").status_code, 200)
            self.assertEqual(post(admin, "tattoo-classification", id=photo_id, phase="inclusao").status_code, 409)
            items = reader.get("/api/photos?matricula=AB-001").json
            self.assertEqual([(item["tattoo_phase"], item["observed_on"]) for item in items if item["category"] == "tatuagem"],
                             [("unidade", None), ("inclusao", "2026-12-05")])
            note = dict(key="ab-001", body="Informação de teste", observed_on="2026-12-05")
            self.assertEqual(post(reader, "record-notes", **note).status_code, 403)
            self.assertEqual(post(admin, "record-notes", **dict(note, observed_on="2026-02-30")).status_code, 400)
            self.assertEqual(post(admin, "record-notes", **note).status_code, 201)
            self.assertEqual(reader.get("/api/record-notes?key=ab-001").json[0]["observed_on"], "2026-12-05")

            self.assertEqual(post(admin, "users/manage", username="leitor", action="disable").status_code, 200)
            self.assertEqual(reader.get("/api/me").status_code, 401)
            self.assertEqual(post(reader, "login", username="leitor", password="leitor-teste-longo").status_code, 401)
            self.assertEqual(post(admin, "users/manage", username="leitor", action="enable").status_code, 200)
            self.assertEqual(post(admin, "users/manage", username="leitor", action="password",
                                  password="outro-teste-longo").status_code, 200)
            self.assertEqual(post(reader, "login", username="leitor", password="outro-teste-longo").status_code, 200)

            target = Path(directory) / "backup.sqlite3"
            copy_database(painel.DB, target)
            with sqlite3.connect(target) as restored:
                self.assertEqual(restored.execute("SELECT count(*) FROM records").fetchone()[0], 53)
                self.assertEqual(restored.execute("SELECT count(*) FROM photos").fetchone()[0], 3)
                self.assertEqual(restored.execute("SELECT count(*) FROM audit WHERE action = 'export.csv'").fetchone()[0], 1)
            restored.close()


if __name__ == "__main__":
    unittest.main()
