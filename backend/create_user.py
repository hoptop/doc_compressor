"""
create_user.py - Create/Update users in SQLite for DocCompress

Usage:
  python backend/create_user.py --username alice --password 'secret'
  python backend/create_user.py --username alice --password 'newsecret' --update
"""

import argparse
import base64
import hashlib
import os
import secrets
import sqlite3
from pathlib import Path


DEFAULT_DB = Path(__file__).parent / "users.db"
DEFAULT_ITERATIONS = int(os.environ.get("DOC_COMPRESSOR_PBKDF2_ITERATIONS", "200000"))


def b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def ensure_schema(con: sqlite3.Connection) -> None:
    con.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    cols = {row[1] for row in con.execute("PRAGMA table_info(users)").fetchall()}
    if "password_hash" not in cols:
        con.execute("ALTER TABLE users ADD COLUMN password_hash TEXT")
    if "salt" not in cols:
        con.execute("ALTER TABLE users ADD COLUMN salt TEXT")
    if "iterations" not in cols:
        con.execute("ALTER TABLE users ADD COLUMN iterations INTEGER")
    if "algo" not in cols:
        con.execute("ALTER TABLE users ADD COLUMN algo TEXT")
    con.commit()


def pbkdf2_hash(password: str, salt: bytes, iterations: int) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)


def upsert_user(con: sqlite3.Connection, username: str, password: str, iterations: int, allow_update: bool) -> None:
    salt = secrets.token_bytes(16)
    pwd_hash = pbkdf2_hash(password, salt, iterations)
    pwd_hash_b64 = b64url_encode(pwd_hash)
    salt_b64 = b64url_encode(salt)

    existing = con.execute("SELECT id FROM users WHERE username = ?", (username,)).fetchone()
    if existing and not allow_update:
        raise SystemExit(f"User already exists: {username!r}. Re-run with --update to change password.")

    if existing:
        con.execute(
            """
            UPDATE users
            SET password = ?, password_hash = ?, salt = ?, iterations = ?, algo = ?
            WHERE username = ?
            """,
            ("", pwd_hash_b64, salt_b64, iterations, "pbkdf2_sha256", username),
        )
    else:
        con.execute(
            """
            INSERT INTO users (username, password, password_hash, salt, iterations, algo)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (username, "", pwd_hash_b64, salt_b64, iterations, "pbkdf2_sha256"),
        )
    con.commit()


def main() -> None:
    parser = argparse.ArgumentParser(description="Create/Update DocCompress users in SQLite.")
    parser.add_argument("--db", default=str(DEFAULT_DB), help="Path to users.db (default: backend/users.db)")
    parser.add_argument("--username", required=True, help="Username")
    parser.add_argument("--password", required=True, help="Password (will be hashed with PBKDF2)")
    parser.add_argument("--iterations", type=int, default=DEFAULT_ITERATIONS, help="PBKDF2 iterations")
    parser.add_argument("--update", action="store_true", help="Update password if user already exists")
    args = parser.parse_args()

    db_path = Path(args.db)
    db_path.parent.mkdir(parents=True, exist_ok=True)

    con = sqlite3.connect(str(db_path))
    try:
        ensure_schema(con)
        upsert_user(con, args.username.strip(), args.password, int(args.iterations), bool(args.update))
    finally:
        con.close()

    print(f"OK: user {args.username!r} saved to {str(db_path)}")


if __name__ == "__main__":
    main()


