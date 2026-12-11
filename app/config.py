import os
from datetime import timedelta
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import ArgumentError


load_dotenv(Path(__file__).resolve().parent.parent / ".env")

JWT_LIFETIME = timedelta(hours=12)


def get_database_url() -> URL:
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        raise RuntimeError("Задайте DATABASE_URL для подключения к PostgreSQL.")
    try:
        url = make_url(database_url)
    except (ArgumentError, ValueError):
        raise RuntimeError("Проверьте формат DATABASE_URL.") from None
    if url.drivername != "postgresql+psycopg":
        raise RuntimeError("DATABASE_URL должен использовать схему postgresql+psycopg.")
    return url


def get_jwt_secret() -> str:
    secret = os.getenv("JWT_SECRET", "")
    if len(secret.strip()) < 32:
        raise RuntimeError("Задайте JWT_SECRET длиной не менее 32 символов.")
    return secret
