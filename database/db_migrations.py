"""Kontrollü ve sürümlü PostgreSQL migration çalıştırıcısı.

Migration'lar uygulama açılışında otomatik çalıştırılmaz.
Uygulamak için:
    python -m database.db_migrations --apply
"""
from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

from database.db_baglanti import get_connection

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"


def _row_version(row: object) -> str:
    if isinstance(row, dict):
        return str(row.get("version", ""))
    return str(row[0])  # type: ignore[index]


def run_pending_migrations() -> list[str]:
    if not MIGRATIONS_DIR.is_dir():
        raise FileNotFoundError(f"Migration klasörü bulunamadı: {MIGRATIONS_DIR}")

    applied_now: list[str] = []

    with get_connection() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS public.schema_migrations (
                version TEXT PRIMARY KEY,
                checksum TEXT,
                applied_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )

        applied = {
            _row_version(row)
            for row in conn.execute(
                "SELECT version FROM public.schema_migrations"
            ).fetchall()
        }

        for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
            version = path.name
            if version in applied:
                continue

            sql = path.read_text(encoding="utf-8").strip()
            if not sql:
                continue

            checksum = hashlib.sha256(sql.encode("utf-8")).hexdigest()

            # Migration ve kayıt aynı transaction içinde uygulanır.
            with conn.transaction():
                conn.execute(sql, prepare=False)
                conn.execute(
                    """
                    INSERT INTO public.schema_migrations (version, checksum)
                    VALUES (%s, %s)
                    """,
                    (version, checksum),
                )
            applied_now.append(version)

    return applied_now


def main() -> None:
    parser = argparse.ArgumentParser(description="AyhanMobil DB migration")
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Bekleyen migration dosyalarını uygula.",
    )
    args = parser.parse_args()

    if not args.apply:
        parser.error("Veritabanını değiştirmek için --apply parametresi gerekir.")

    applied = run_pending_migrations()
    if applied:
        print("Uygulanan migration:", ", ".join(applied))
    else:
        print("Bekleyen migration yok.")


if __name__ == "__main__":
    main()
