"""Create and verify a standalone SQLite snapshot."""
import os
import sqlite3
import sys
from contextlib import closing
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


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Uso: python3 backup.py ORIGEM DESTINO_NOVO")
    copy_database(Path(sys.argv[1]), Path(sys.argv[2]))
    print("Cópia verificada:", sys.argv[2])
