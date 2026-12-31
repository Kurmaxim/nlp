"""Запускаем API или тесты с временной базой PostgreSQL и удаляем её при выходе."""

import argparse
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

import psycopg

ROOT = Path(__file__).resolve().parents[1]


def pg_command(name):
    exe = shutil.which(name)
    if not exe:
        sys.exit(f"Не удалось найти {name}. Добавьте папку bin из PostgreSQL в PATH.")
    return exe


@contextmanager
def local_database():
    initdb, control = pg_command("initdb"), pg_command("pg_ctl")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    password = secrets.token_urlsafe(24)
    with tempfile.TemporaryDirectory(prefix="poetry_") as folder:
        work = Path(folder)
        secret = work / "init.pw"
        secret.write_text(password, encoding="ascii")
        data = work / "data"
        print("Создаём временную базу PostgreSQL...", flush=True)
        subprocess.run(
            [
                initdb,
                "-D",
                data,
                "-U",
                "postgres",
                "--locale=C",
                "-E",
                "UTF8",
                "-A",
                "scram-sha-256",
                "--pwfile",
                secret,
            ],
            check=True,
            cwd=work,
            stdout=subprocess.DEVNULL,
        )
        secret.unlink()
        pg = [control, "-D", data, "-w"]
        options = f"-h 127.0.0.1 -p {port} -c timezone=UTC -c shared_buffers=32MB"
        subprocess.run([*pg, "-l", work / "pg.log", "-o", options, "start"], cwd=work, check=True)
        try:
            url = f"postgresql://postgres:{password}@127.0.0.1:{port}/postgres"
            with psycopg.connect(url) as conn:
                for name in ("schema.sql", "seed.sql"):
                    conn.execute((ROOT / "tests" / name).read_text(encoding="utf-8"))
            yield url
        finally:
            subprocess.run([*pg, "-m", "fast", "stop"], cwd=work, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--test", action="store_true", help="запустить тесты в отдельной базе")
    args = parser.parse_args()
    with local_database() as url, tempfile.TemporaryDirectory() as work:
        env = dict(os.environ, DATABASE_URL=url, TEST_DATABASE_URL=url, PYTHONDONTWRITEBYTECODE="1")
        if args.test:
            env["COVERAGE_FILE"] = str(Path(work) / ".coverage")
            command = ["pytest", "-p", "no:cacheprovider", "-q", "--cov=app"]
        else:
            env.update(
                ADMIN_USER_ID="10000000-0000-0000-0000-000000000004",
                ADMIN_TOKEN="demo-admin",
                OWNER_USER_ID="10000000-0000-0000-0000-000000000005",
                OWNER_TOKEN="demo-owner",
                ADMIN_ROLE="admin",
                OWNER_ROLE="owner",
                MODERATOR_ROLE="moderator",
            )
            print("Откройте Swagger UI по адресу http://127.0.0.1:8000/docs", flush=True)
            print("Для 8.1 введите demo-admin, а для 8.2 используйте demo-owner.", flush=True)
            command = ["uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000"]
        return subprocess.call([sys.executable, "-m", *command], cwd=ROOT, env=env)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        pass
