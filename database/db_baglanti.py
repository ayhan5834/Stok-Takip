"""Supabase/PostgreSQL ortak bağlantı katmanı.

UI modülleri doğrudan psycopg/ConnectionPool kullanmamalı.
Servisler `with get_connection() as conn:` kalıbını kullanmalıdır.
Bağlam başarıyla biterse commit, hata oluşursa rollback otomatik yapılır.
"""
from __future__ import annotations

import atexit
import os
import threading
import tomllib
import traceback
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

try:
    from psycopg.pq import TransactionStatus
    from psycopg.rows import dict_row
    from psycopg_pool import ConnectionPool
except ImportError as exc:
    TransactionStatus = None
    dict_row = None
    ConnectionPool = None
    _PSYCOPG_IMPORT_ERROR = exc
else:
    _PSYCOPG_IMPORT_ERROR = None

_SECRET_KEYS = ("DATABASE_URL", "SUPABASE_DB_URL", "POSTGRES_URL", "database_url")
_SECRET_SECTIONS = ("postgres", "supabase", "database", "connections")
_SECTION_KEYS = ("url", "database_url", "dsn")

_POOL_LOCK = threading.Lock()
_POOLS: dict[str, ConnectionPool] = {}
_ATEXIT_REGISTERED = False


def _extract_dsn_from_mapping(mapping: object) -> str:
    if not hasattr(mapping, "get"):
        return ""
    for key in _SECRET_KEYS:
        value = mapping.get(key, "")
        if value and str(value).strip():
            return str(value).strip()
    for section_name in _SECRET_SECTIONS:
        section = mapping.get(section_name, {})
        if not hasattr(section, "get"):
            continue
        for key in _SECTION_KEYS:
            value = section.get(key, "")
            if value and str(value).strip():
                return str(value).strip()
    return ""


def get_database_url() -> str:
    """DATABASE_URL değerini güvenli ve proje konumundan bağımsız biçimde bulur."""
    try:
        import streamlit as st
        dsn = _extract_dsn_from_mapping(st.secrets)
        if dsn:
            return dsn
    except Exception:
        pass

    for key in ("DATABASE_URL", "SUPABASE_DB_URL", "POSTGRES_URL"):
        value = os.environ.get(key, "")
        if value and value.strip():
            return value.strip()

    project_dir = Path(__file__).resolve().parent.parent
    candidates = [
        project_dir / ".streamlit" / "secrets.toml",
        Path.cwd() / ".streamlit" / "secrets.toml",
        project_dir.parent / ".streamlit" / "secrets.toml",
        Path(r"D:\AyhanMobil\.streamlit\secrets.toml"),
    ]

    checked: set[Path] = set()
    for secrets_path in candidates:
        try:
            resolved = secrets_path.resolve()
        except OSError:
            continue
        if resolved in checked or not resolved.is_file():
            continue
        checked.add(resolved)
        try:
            with resolved.open("rb") as file:
                secrets_data = tomllib.load(file)
            dsn = _extract_dsn_from_mapping(secrets_data)
            if dsn:
                return dsn
        except (OSError, tomllib.TOMLDecodeError):
            continue

    expected_path = project_dir / ".streamlit" / "secrets.toml"
    raise RuntimeError(
        "DATABASE_URL bulunamadı. Aktif proje klasöründe şu dosyayı oluşturun: "
        f"{expected_path} (veya DATABASE_URL ortam değişkenini tanımlayın)."
    )


def _register_atexit_once() -> None:
    global _ATEXIT_REGISTERED
    if not _ATEXIT_REGISTERED:
        atexit.register(close_pool)
        _ATEXIT_REGISTERED = True


def _create_pool(dsn: str) -> ConnectionPool:
    if ConnectionPool is None or dict_row is None:
        raise RuntimeError(
            "PostgreSQL sürücüsü eksik. "
            "requirements.txt dosyasına psycopg[binary,pool] ekleyin."
        ) from _PSYCOPG_IMPORT_ERROR

    pool = ConnectionPool(
        conninfo=dsn,
        min_size=1,
        max_size=5,
        num_workers=2,
        kwargs={"row_factory": dict_row, "prepare_threshold": None},
        open=True,
        name="ayhanmobil-db-pool",
    )
    try:
        pool.wait(timeout=5.0)
    except Exception:
        pass
    _register_atexit_once()
    return pool


def get_pool(database_url: str | None = None) -> ConnectionPool:
    """Uygulama genelinde DSN bazlı bağlantı havuzu döndürür."""
    dsn = (database_url or get_database_url()).strip()
    with _POOL_LOCK:
        pool = _POOLS.get(dsn)
        if pool is None or getattr(pool, "closed", False):
            pool = _create_pool(dsn)
            _POOLS[dsn] = pool
        return pool


def _rollback_if_intrans(conn) -> None:
    try:
        info = getattr(conn, "info", None)
        status = getattr(info, "transaction_status", None)
        if (
            (TransactionStatus is not None and status == TransactionStatus.INTRANS)
            or str(status).endswith("INTRANS")
        ):
            print("[INTRANS-TRACE]", "".join(traceback.format_stack(limit=5)))
            conn.rollback()
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass


@contextmanager
def get_connection() -> Iterator:
    """Bir transaction kapsamında bağlantı sağlar; dönüşte INTRANS bırakmaz."""
    pool = get_pool()
    with pool.connection() as conn:
        try:
            yield conn
        except Exception:
            _rollback_if_intrans(conn)
            raise
        else:
            _rollback_if_intrans(conn)


@contextmanager
def transaction() -> Iterator:
    """Servislerde açıkça transaction niyetini belirten takma ad."""
    with get_connection() as conn:
        with conn.transaction():
            yield conn


def close_pool(timeout: float = 5.0) -> None:
    """Açık tüm havuzları zaman aşımıyla kapatır ve kayıt defterini temizler."""
    with _POOL_LOCK:
        pools = list(_POOLS.values())
        _POOLS.clear()

    for pool in pools:
        try:
            pool.close(timeout=timeout)
        except TypeError:
            try:
                pool.close()
            except Exception:
                pass
        except Exception:
            pass