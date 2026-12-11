"""Run a project-owned PostgreSQL cluster with separate app and test databases."""

import argparse
import os
from pathlib import Path
import secrets
import shutil
import subprocess

import psycopg
from dotenv import dotenv_values
from psycopg import sql
from sqlalchemy.engine import make_url


ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / ".local"
DATA = LOCAL / "pgdata"
ADMIN_PASSWORD = LOCAL / "pg-admin.pw"
ENV_FILE = ROOT / ".env"
PORT = 55432
ADMIN = "tracker_bootstrap"
DATABASES = {"DATABASE_URL": "tracker", "TEST_DATABASE_URL": "tracker_test"}


def pg_tool(name: str) -> str:
    directory = os.getenv("PG_BIN")
    command = shutil.which(name, path=directory) if directory else shutil.which(name)
    if not command:
        raise SystemExit(f"Укажите в PG_BIN каталог bin установки PostgreSQL ({name}).")
    return command


def write_private(path: Path, content: str) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
        stream.write(content)


def prepare_files() -> None:
    LOCAL.mkdir(exist_ok=True)
    if not ADMIN_PASSWORD.exists():
        if ENV_FILE.exists() or DATA.exists():
            raise SystemExit("Для собственного .env примените инструкции README по внешней БД.")
        write_private(ADMIN_PASSWORD, secrets.token_urlsafe(36) + "\n")
    if not ENV_FILE.exists():
        if (DATA / "PG_VERSION").exists():
            raise SystemExit("Восстановите .env с параметрами существующей локальной БД.")
        lines = [
            f"{key}=postgresql+psycopg://{name}:{secrets.token_urlsafe(32)}@127.0.0.1:{PORT}/{name}"
            for key, name in DATABASES.items()
        ]
        lines.append(f"JWT_SECRET={secrets.token_urlsafe(48)}")
        write_private(ENV_FILE, "\n".join(lines) + "\n")


def start() -> None:
    ctl, initdb = pg_tool("pg_ctl"), pg_tool("initdb")
    prepare_files()
    if not (DATA / "PG_VERSION").exists():
        subprocess.run([
            initdb, "-D", str(DATA), "-U", ADMIN, "--pwfile", str(ADMIN_PASSWORD),
            "--auth=scram-sha-256", "--encoding=UTF8", "--locale=C",
        ], check=True)
        with (DATA / "postgresql.conf").open("a", encoding="ascii") as stream:
            stream.write(f"\nlisten_addresses = '127.0.0.1'\nport = {PORT}\nunix_socket_directories = ''\n")
    if subprocess.run([ctl, "-D", str(DATA), "status"], stdout=subprocess.DEVNULL).returncode:
        subprocess.run([ctl, "-D", str(DATA), "-l", str(LOCAL / "postgres.log"), "-w", "start"], check=True)

    settings = dotenv_values(ENV_FILE)
    with psycopg.connect(
        host="127.0.0.1", port=PORT, user=ADMIN, dbname="postgres",
        password=ADMIN_PASSWORD.read_text(encoding="utf-8").strip(), autocommit=True,
    ) as connection:
        for key, name in DATABASES.items():
            url = make_url(settings[key])
            if (url.host, url.port, url.database, url.username) != ("127.0.0.1", PORT, name, name):
                raise SystemExit(f"Параметры {key} в .env указывают на другую БД.")
            identifier = sql.Identifier(name)
            if not connection.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (name,)).fetchone():
                connection.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                    identifier, sql.Literal(url.password)
                ))
            if not connection.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone():
                connection.execute(sql.SQL("CREATE DATABASE {} OWNER {}").format(identifier, identifier))
            connection.execute(sql.SQL("REVOKE CONNECT ON DATABASE {} FROM PUBLIC").format(identifier))
    print(f"PostgreSQL 127.0.0.1:{PORT} — tracker, tracker_test")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["start", "stop"])
    args = parser.parse_args()
    if args.action == "start":
        start()
    else:
        subprocess.run([pg_tool("pg_ctl"), "-D", str(DATA), "-m", "fast", "-w", "stop"], check=True)
