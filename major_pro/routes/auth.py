from flask import Blueprint, abort, render_template, request, session, redirect, url_for, flash, current_app, send_file, jsonify
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
import random
import os
import json
import sqlite3
import hashlib
import hmac
import re
import uuid
import secrets
import time
from decimal import Decimal, InvalidOperation
import re
import uuid
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit
from datetime import datetime, timedelta
from pathlib import Path
from utils.security import generate_csrf_token, validate_csrf_token
from utils.backup import BackupError, create_backup, default_backup_root, validate_backup
from utils.password_reset_delivery import (
    PasswordResetDeliveryError,
    is_password_reset_delivery_configured,
    send_password_reset_otp,
)


auth_bp = Blueprint("auth", __name__)

_DELETED_LOGIN_IDENTIFIERS_SCHEMA = """
    CREATE TABLE IF NOT EXISTS deleted_login_identifiers (
        identifier_type TEXT NOT NULL CHECK (identifier_type IN ('name', 'email', 'phone')),
        identifier_digest TEXT NOT NULL,
        deleted_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (identifier_type, identifier_digest)
    )
"""
_PASSWORD_RESET_OTPS_SCHEMA = """
    CREATE TABLE IF NOT EXISTS password_reset_otps (
        reset_id TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL,
        method TEXT NOT NULL CHECK (method IN ('email', 'phone')),
        destination TEXT NOT NULL,
        otp_digest TEXT NOT NULL,
        expires_at INTEGER NOT NULL,
        attempts INTEGER NOT NULL DEFAULT 0,
        created_at INTEGER NOT NULL,
        last_sent_at INTEGER NOT NULL,
        send_count INTEGER NOT NULL DEFAULT 1,
        verified_at INTEGER
    )
"""
PASSWORD_RESET_OTP_TTL_SECONDS = 5 * 60
PASSWORD_RESET_RESEND_COOLDOWN_SECONDS = 60
PASSWORD_RESET_MAX_SENDS_PER_DAY = 5
PASSWORD_RESET_MAX_ATTEMPTS = 5
APPOINTMENT_SLOT_INTERVAL_MINUTES = 30

ADMIN_USER_NAME = "amrutha"
ADMIN_PASSWORD = "ammu@123"
PREFERRED_PET_TYPES = [
    {"name": "dog", "label": "Dog", "emoji": "🐶"},
    {"name": "cat", "label": "Cat", "emoji": "🐱"},
    {"name": "fish", "label": "Fish", "emoji": "🐟"},
    {"name": "turtle", "label": "Turtle", "emoji": "🐢"},
]
VET_QUALIFICATIONS = ("BVSc", "BVSc & AH", "MVSc", "Other")
VET_SPECIALIZATIONS = (
    "General Practice", "Surgery", "Dermatology", "Dentistry",
    "Internal Medicine", "Emergency Care", "Other",
)
VET_SERVICES = (
    "General Consultation", "Vaccination", "Surgery", "Dental Care",
    "Emergency Care", "Dermatology", "Other",
)
VET_ANIMALS = ("dog", "cat", "fish", "turtle")
VET_CONSULTATION_MODES = ("In-clinic", "Home Visit", "Online Consultation")
VET_WORKING_DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
VET_PRACTICE_TYPES = ("Own Clinic", "Veterinary Hospital", "Private Practice", "Visiting Veterinarian")
VET_PROFILE_PHOTO_MAX_BYTES = 5 * 1024 * 1024
VET_CERTIFICATE_MAX_BYTES = 10 * 1024 * 1024
ADOPTER_NOTIFICATION_EVENTS = {
    "adoption_approved",
    "adoption_rejected",
    "adoption_cancelled",
    "adoption_completed",
    "appointment_created",
    "appointment_cancelled",
    "appointment_completed",
}
VETERINARIAN_NOTIFICATION_EVENTS = {
    "appointment_assigned",
    "appointment_cancelled",
    "appointment_completed",
}
SHELTER_HUB_ITEMS = [
    {"key": "manage-pets", "title": "Manage Pets", "icon": "🐾", "description": "View and organize the pets in your shelter."},
    {"key": "adoption-requests", "title": "Adoption Requests", "icon": "📋", "description": "Review requests from people interested in adopting."},
    {"key": "adoption-management", "title": "Adoption Management", "icon": "🤝", "description": "Keep track of the adoption process for your pets."},
    {"key": "notifications", "title": "Notifications", "icon": "🔔", "description": "See important shelter updates and messages."},
    {"key": "my-profile", "title": "My Profile", "icon": "👤", "description": "Review your shelter account information."},
]
SHELTER_HUB_NAV = [
    {"key": "dashboard", "title": "Dashboard", "icon": "⌂", "description": "Overview and shortcuts for your shelter workspace."},
    *SHELTER_HUB_ITEMS,
]
ADOPTER_HUB_NAV = [
    {"key": "dashboard", "title": "My Pet Hub", "icon": "⌂", "endpoint": "auth.my_pet_hub"},
    {"key": "find-pet", "title": "Find a Pet", "icon": "🐾", "endpoint": "auth.find_pet"},
    {"key": "adoption-requests", "title": "My Adoption Requests", "icon": "♡", "endpoint": "auth.adoption_requests"},
    {"key": "my-pets", "title": "My Pets", "icon": "⌂", "endpoint": "auth.my_pets"},
    {"key": "pet-health", "title": "Pet Health", "icon": "+", "endpoint": "auth.pet_health"},
    {"key": "appointments", "title": "Appointments", "icon": "▦", "endpoint": "auth.appointments"},
    {"key": "care-planner", "title": "Care Planner", "icon": "✓", "endpoint": "auth.care_planner"},
    {"key": "notifications", "title": "Notifications", "icon": "♢", "endpoint": "auth.notifications"},
    {"key": "my-profile", "title": "My Profile", "icon": "○", "endpoint": "auth.my_profile"},
]
VETERINARIAN_HUB_NAV = [
    {"key": "dashboard", "title": "Dashboard", "icon": "⌂", "endpoint": "auth.veterinarian_dashboard"},
    {"key": "appointments", "title": "Appointments", "icon": "▦", "endpoint": "auth.veterinarian_appointments"},
    {"key": "medical-records", "title": "Pet Medical Records", "icon": "+", "endpoint": "auth.veterinarian_medical_records"},
    {"key": "vaccination-records", "title": "Vaccination Records", "icon": "✓", "endpoint": "auth.veterinarian_vaccination_records"},
    {"key": "notifications", "title": "Notifications", "icon": "♢", "endpoint": "notification.veterinarian_notifications"},
    {"key": "my-profile", "title": "My Profile", "icon": "○", "endpoint": "auth.veterinarian_profile"},
]


def generate_otp() -> str:
    return str(random.randint(100000, 999999))


def get_user_db_path() -> str:
    return os.path.join(current_app.instance_path, "users.db")


def _connect_database_file(path: str) -> sqlite3.Connection:
    database_uri = Path(path).resolve().as_uri() + "?mode=rw"
    conn = sqlite3.connect(database_uri, uri=True)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _create_database_schema(conn: sqlite3.Connection) -> None:
    statements = (
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            normalized_name TEXT NOT NULL UNIQUE,
            phone TEXT,
            email TEXT,
            password_hash TEXT,
            selected_role TEXT,
            profile TEXT
        )
        """,
        _DELETED_LOGIN_IDENTIFIERS_SCHEMA,
        _PASSWORD_RESET_OTPS_SCHEMA,
        """
        CREATE TABLE IF NOT EXISTS pets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            shelter_id INTEGER REFERENCES users(id),
            name TEXT NOT NULL,
            pet_type TEXT NOT NULL CHECK (pet_type IN ('dog', 'cat', 'fish', 'turtle')),
            description TEXT NOT NULL,
            image_path TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'Available'
                CHECK (status IN ('Available', 'Adopted', 'Unavailable')),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS adoption_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            adopter_id INTEGER NOT NULL REFERENCES users(id),
            pet_id INTEGER NOT NULL REFERENCES pets(id),
            requested_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            status TEXT NOT NULL DEFAULT 'Pending'
                CHECK (status IN ('Pending', 'Approved', 'Rejected', 'Cancelled', 'Completed'))
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS appointments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            adopter_id INTEGER NOT NULL REFERENCES users(id),
            pet_id INTEGER NOT NULL REFERENCES pets(id),
            veterinarian_id INTEGER REFERENCES users(id),
            appointment_date TEXT NOT NULL,
            appointment_time TEXT NOT NULL,
            reason TEXT NOT NULL,
            consultation_mode TEXT,
            notes TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'Scheduled'
                CHECK (status IN ('Scheduled', 'Completed', 'Cancelled')),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            service_type TEXT
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            shelter_id INTEGER REFERENCES users(id),
            adopter_id INTEGER REFERENCES users(id),
            veterinarian_id INTEGER REFERENCES users(id),
            adoption_request_id INTEGER REFERENCES adoption_requests(id),
            appointment_id INTEGER REFERENCES appointments(id),
            event_type TEXT NOT NULL,
            event_key TEXT NOT NULL UNIQUE,
            title TEXT NOT NULL,
            message TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            is_read INTEGER NOT NULL DEFAULT 0 CHECK (is_read IN (0, 1)),
            CHECK ((shelter_id IS NOT NULL AND adopter_id IS NULL AND veterinarian_id IS NULL)
                OR (shelter_id IS NULL AND adopter_id IS NOT NULL AND veterinarian_id IS NULL)
                OR (shelter_id IS NULL AND adopter_id IS NULL AND veterinarian_id IS NOT NULL))
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS care_tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            adopter_id INTEGER NOT NULL REFERENCES users(id),
            pet_id INTEGER NOT NULL REFERENCES pets(id),
            title TEXT NOT NULL,
            category TEXT NOT NULL CHECK (category IN ('Feeding', 'Grooming', 'Exercise/Walk', 'Medication', 'Veterinary Care', 'Other')),
            task_date TEXT NOT NULL,
            task_time TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'Pending' CHECK (status IN ('Pending', 'Completed')),
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS medical_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            pet_id INTEGER NOT NULL REFERENCES pets(id),
            veterinarian_id INTEGER REFERENCES users(id),
            consultation_date TEXT NOT NULL,
            reason TEXT NOT NULL,
            diagnosis TEXT NOT NULL,
            treatment TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            follow_up_date TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS vaccination_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            pet_id INTEGER NOT NULL REFERENCES pets(id),
            veterinarian_id INTEGER REFERENCES users(id),
            vaccine_name TEXT NOT NULL,
            vaccination_date TEXT NOT NULL,
            next_due_date TEXT,
            batch_number TEXT,
            dosage_notes TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """,
    )
    for statement in statements:
        conn.execute(statement)

    indexes = (
        "CREATE UNIQUE INDEX IF NOT EXISTS one_active_adoption_request_per_pet ON adoption_requests (adopter_id, pet_id) WHERE status IN ('Pending', 'Approved')",
        "CREATE INDEX IF NOT EXISTS notifications_by_shelter_created ON notifications (shelter_id, created_at DESC, id DESC)",
        "CREATE INDEX IF NOT EXISTS notifications_by_adopter_created ON notifications (adopter_id, created_at DESC, id DESC)",
        "CREATE INDEX IF NOT EXISTS notifications_by_veterinarian_created ON notifications (veterinarian_id, created_at DESC, id DESC)",
        "CREATE INDEX IF NOT EXISTS appointments_by_adopter_date ON appointments (adopter_id, appointment_date, appointment_time)",
        "CREATE INDEX IF NOT EXISTS appointments_by_veterinarian_date ON appointments (veterinarian_id, appointment_date, appointment_time)",
        "CREATE INDEX IF NOT EXISTS care_tasks_by_adopter_date ON care_tasks (adopter_id, task_date, task_time, id)",
        "CREATE INDEX IF NOT EXISTS medical_records_by_pet_date ON medical_records (pet_id, consultation_date DESC, id DESC)",
        "CREATE INDEX IF NOT EXISTS vaccination_records_by_pet_date ON vaccination_records (pet_id, vaccination_date DESC, id DESC)",
    )
    for statement in indexes:
        conn.execute(statement)


_REQUIRED_DATABASE_COLUMNS = {
    "users": {"id", "name", "normalized_name", "phone", "email", "password_hash", "selected_role", "profile"},
    "deleted_login_identifiers": {"identifier_type", "identifier_digest", "deleted_at"},
    "pets": {"id", "shelter_id", "name", "pet_type", "description", "image_path", "status", "created_at"},
    "adoption_requests": {"id", "adopter_id", "pet_id", "requested_at", "status"},
    "appointments": {
        "id", "adopter_id", "pet_id", "veterinarian_id", "appointment_date",
        "appointment_time", "reason", "consultation_mode", "notes", "status",
        "created_at", "service_type",
    },
    "notifications": {
        "id", "shelter_id", "adopter_id", "veterinarian_id", "adoption_request_id",
        "appointment_id", "event_type", "event_key", "title", "message", "created_at", "is_read",
    },
    "care_tasks": {"id", "adopter_id", "pet_id", "title", "category", "task_date", "task_time", "notes", "status", "created_at"},
    "medical_records": {
        "id", "pet_id", "veterinarian_id", "consultation_date", "reason", "diagnosis",
        "treatment", "notes", "follow_up_date", "created_at", "updated_at",
    },
    "vaccination_records": {
        "id", "pet_id", "veterinarian_id", "vaccine_name", "vaccination_date",
        "next_due_date", "batch_number", "dosage_notes", "notes", "created_at", "updated_at",
    },
}
_REQUIRED_DATABASE_INDEXES = {
    "one_active_adoption_request_per_pet",
    "notifications_by_shelter_created",
    "notifications_by_adopter_created",
    "notifications_by_veterinarian_created",
    "appointments_by_adopter_date",
    "appointments_by_veterinarian_date",
    "care_tasks_by_adopter_date",
    "medical_records_by_pet_date",
    "vaccination_records_by_pet_date",
}


def _database_is_current(conn: sqlite3.Connection) -> bool:
    tables = {
        row["name"] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        ).fetchall()
    }
    if not set(_REQUIRED_DATABASE_COLUMNS).issubset(tables):
        return False
    for table, required_columns in _REQUIRED_DATABASE_COLUMNS.items():
        actual_columns = {
            row["name"] for row in conn.execute(f'PRAGMA table_info("{table}")').fetchall()
        }
        if not required_columns.issubset(actual_columns):
            return False
    for table, column in (
        ("pets", "shelter_id"),
        ("appointments", "veterinarian_id"),
        ("medical_records", "veterinarian_id"),
        ("vaccination_records", "veterinarian_id"),
    ):
        column_info = {
            row["name"]: row
            for row in conn.execute(f'PRAGMA table_info("{table}")').fetchall()
        }
        if column_info[column]["notnull"]:
            return False
    indexes = {
        row["name"] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'index'"
        ).fetchall()
    }
    if not _REQUIRED_DATABASE_INDEXES.issubset(indexes):
        return False
    return True


def initialize_database(database_path: str | None = None) -> str:
    path = database_path or get_user_db_path()
    if os.path.exists(path):
        conn = _connect_database_file(path)
        try:
            if not _database_is_current(conn):
                raise RuntimeError(
                    "The existing PawConnect database needs an explicit migration. "
                    "Create and verify a backup, then call migrate_database(backup_path)."
                )
        finally:
            conn.close()
        return path

    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        conn.execute("BEGIN IMMEDIATE")
        _create_database_schema(conn)
        conn.commit()
    except sqlite3.Error:
        conn.rollback()
        raise
    finally:
        conn.close()
    return path


def _database_fingerprint(conn: sqlite3.Connection) -> str:
    digest = hashlib.sha256()
    schema_rows = conn.execute(
        """
        SELECT type, name, sql FROM sqlite_master
        WHERE name NOT LIKE 'sqlite_%'
        ORDER BY type, name
        """
    ).fetchall()
    for row in schema_rows:
        digest.update(repr(tuple(row)).encode("utf-8"))
    tables = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
    ).fetchall()
    for table_row in tables:
        table = table_row["name"]
        quoted_table = '"' + table.replace('"', '""') + '"'
        for row in conn.execute(f"SELECT * FROM {quoted_table} ORDER BY rowid"):
            digest.update(repr(tuple(row)).encode("utf-8"))
    return digest.hexdigest()


def migrate_database(backup_path: str, database_path: str | None = None) -> str:
    path = database_path or get_user_db_path()
    backup = os.path.abspath(backup_path)
    if not backup or os.path.abspath(path) == backup:
        raise ValueError("The backup path must be separate from the database.")
    if os.path.exists(backup):
        raise FileExistsError("The backup path already exists; choose a new backup path.")
    if not os.path.isfile(path):
        raise FileNotFoundError("The database does not exist; initialize a fresh database instead.")

    os.makedirs(os.path.dirname(backup), exist_ok=True)
    source = _connect_database_file(path)
    backup_conn = None
    try:
        backup_conn = sqlite3.connect(backup)
        source.backup(backup_conn)
        backup_conn.close()
        backup_conn = None
    finally:
        source.close()
        if backup_conn:
            backup_conn.close()

    verification = sqlite3.connect(Path(backup).resolve().as_uri() + "?mode=ro", uri=True)
    verification.row_factory = sqlite3.Row
    try:
        integrity = verification.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            raise RuntimeError("The database backup failed its integrity check.")
        backup_fingerprint = _database_fingerprint(verification)
    finally:
        verification.close()

    conn = _connect_database_file(path)
    try:
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("BEGIN IMMEDIATE")
        if _database_fingerprint(conn) != backup_fingerprint:
            conn.rollback()
            raise RuntimeError("The database changed after backup verification; no migration was applied.")
        _migrate_legacy_appointments(conn)
        _migrate_legacy_notifications(conn)
        _migrate_deletion_relationships(conn)
        _create_database_schema(conn)
        if not _database_is_current(conn):
            raise RuntimeError("The migration did not produce the required PawConnect schema.")
        foreign_key_violations = conn.execute("PRAGMA foreign_key_check").fetchall()
        if foreign_key_violations:
            raise RuntimeError(
                "The migration produced foreign-key violations: "
                f"{[tuple(row) for row in foreign_key_violations]}"
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        if conn.in_transaction:
            conn.rollback()
        conn.execute("PRAGMA foreign_keys = ON")
        conn.close()
    return backup


def _migrate_legacy_appointments(conn: sqlite3.Connection) -> None:
    tables = {
        row["name"] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        ).fetchall()
    }
    if "appointments" not in tables:
        conn.execute(
            """
            CREATE TABLE appointments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                adopter_id INTEGER NOT NULL REFERENCES users(id),
                pet_id INTEGER NOT NULL REFERENCES pets(id),
                veterinarian_id INTEGER REFERENCES users(id),
                appointment_date TEXT NOT NULL,
                appointment_time TEXT NOT NULL,
                reason TEXT NOT NULL,
                consultation_mode TEXT,
                notes TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'Scheduled'
                    CHECK (status IN ('Scheduled', 'Completed', 'Cancelled')),
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                service_type TEXT
            )
            """
        )
        return
    columns = {
        row["name"] for row in conn.execute("PRAGMA table_info(appointments)").fetchall()
    }
    if "service_type" not in columns:
        conn.execute("ALTER TABLE appointments ADD COLUMN service_type TEXT")
    if "consultation_mode" not in columns:
        conn.execute("ALTER TABLE appointments ADD COLUMN consultation_mode TEXT")


def _migrate_legacy_notifications(conn: sqlite3.Connection) -> None:
    tables = {
        row["name"] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        ).fetchall()
    }
    if "notifications" not in tables:
        return
    column_rows = conn.execute("PRAGMA table_info(notifications)").fetchall()
    columns = {row["name"]: row for row in column_rows}
    required = {"adopter_id", "veterinarian_id", "appointment_id"}
    needs_rebuild = (
        not required.issubset(columns)
        or columns.get("shelter_id", {"notnull": 0})["notnull"]
        or columns.get("adoption_request_id", {"notnull": 0})["notnull"]
    )
    if not needs_rebuild:
        return

    conn.execute("ALTER TABLE notifications RENAME TO notifications_legacy")
    conn.execute(
        """
        CREATE TABLE notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            shelter_id INTEGER REFERENCES users(id),
            adopter_id INTEGER REFERENCES users(id),
            veterinarian_id INTEGER REFERENCES users(id),
            adoption_request_id INTEGER REFERENCES adoption_requests(id),
            appointment_id INTEGER REFERENCES appointments(id),
            event_type TEXT NOT NULL,
            event_key TEXT NOT NULL UNIQUE,
            title TEXT NOT NULL,
            message TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            is_read INTEGER NOT NULL DEFAULT 0 CHECK (is_read IN (0, 1)),
            CHECK ((shelter_id IS NOT NULL AND adopter_id IS NULL AND veterinarian_id IS NULL)
                OR (shelter_id IS NULL AND adopter_id IS NOT NULL AND veterinarian_id IS NULL)
                OR (shelter_id IS NULL AND adopter_id IS NULL AND veterinarian_id IS NOT NULL))
        )
        """
    )
    old_columns = {
        row["name"] for row in conn.execute("PRAGMA table_info(notifications_legacy)").fetchall()
    }
    expressions = {
        "id": "id",
        "shelter_id": "shelter_id" if "shelter_id" in old_columns else "NULL",
        "adopter_id": "adopter_id" if "adopter_id" in old_columns else "NULL",
        "veterinarian_id": "veterinarian_id" if "veterinarian_id" in old_columns else "NULL",
        "adoption_request_id": "adoption_request_id" if "adoption_request_id" in old_columns else "NULL",
        "appointment_id": "appointment_id" if "appointment_id" in old_columns else "NULL",
        "event_type": "event_type" if "event_type" in old_columns else "'legacy'",
        "event_key": "event_key" if "event_key" in old_columns else "'legacy:' || id",
        "title": "title" if "title" in old_columns else "''",
        "message": "message" if "message" in old_columns else "''",
        "created_at": "created_at" if "created_at" in old_columns else "CURRENT_TIMESTAMP",
        "is_read": "is_read" if "is_read" in old_columns else "0",
    }
    target_columns = ", ".join(expressions)
    selected_values = ", ".join(expressions.values())
    conn.execute(
        f"INSERT INTO notifications ({target_columns}) "
        f"SELECT {selected_values} FROM notifications_legacy"
    )
    conn.execute("DROP TABLE notifications_legacy")


def _make_foreign_key_nullable(conn: sqlite3.Connection, table: str, column: str) -> None:
    table_sql = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?",
        (table,),
    ).fetchone()
    if not table_sql or not table_sql["sql"]:
        return

    column_info = {
        row["name"]: row
        for row in conn.execute(f"PRAGMA table_info({_quote_identifier(table)})").fetchall()
    }
    if column not in column_info or not column_info[column]["notnull"]:
        return

    create_sql = table_sql["sql"]
    temporary_table = f"{table}_nullable_migration"
    create_sql, table_replacements = re.subn(
        rf"^(CREATE TABLE\s+)(?:\"{re.escape(table)}\"|`{re.escape(table)}`|\[{re.escape(table)}\]|{re.escape(table)}\b)",
        lambda match: f"{match.group(1)}{_quote_identifier(temporary_table)}",
        create_sql,
        count=1,
        flags=re.IGNORECASE,
    )
    create_sql, column_replacements = re.subn(
        rf'(\b"?{re.escape(column)}"?\s+\w+)\s+NOT\s+NULL(\s+REFERENCES\s+users\s*\(\s*[^)]+\s*\))',
        r"\1\2",
        create_sql,
        count=1,
        flags=re.IGNORECASE,
    )
    if table_replacements != 1 or column_replacements != 1:
        raise sqlite3.DatabaseError(
            f"Unable to safely make {table}.{column} nullable during migration."
        )

    dependents = conn.execute(
        "SELECT type, sql FROM sqlite_master "
        "WHERE tbl_name = ? AND type IN ('index', 'trigger') AND sql IS NOT NULL",
        (table,),
    ).fetchall()
    columns = [
        row["name"]
        for row in conn.execute(f"PRAGMA table_info({_quote_identifier(table)})").fetchall()
    ]
    quoted_columns = ", ".join(_quote_identifier(name) for name in columns)
    conn.execute(create_sql)
    conn.execute(
        f"INSERT INTO {_quote_identifier(temporary_table)} ({quoted_columns}) "
        f"SELECT {quoted_columns} FROM {_quote_identifier(table)}"
    )
    conn.execute(f"DROP TABLE {_quote_identifier(table)}")
    conn.execute(
        f"ALTER TABLE {_quote_identifier(temporary_table)} "
        f"RENAME TO {_quote_identifier(table)}"
    )
    for dependent in dependents:
        conn.execute(dependent["sql"])


def _migrate_deletion_relationships(conn: sqlite3.Connection) -> None:
    for table, column in (
        ("pets", "shelter_id"),
        ("appointments", "veterinarian_id"),
        ("medical_records", "veterinarian_id"),
        ("vaccination_records", "veterinarian_id"),
    ):
        _make_foreign_key_nullable(conn, table, column)


def get_db_connection() -> sqlite3.Connection:
    path = get_user_db_path()
    if not os.path.isfile(path):
        raise FileNotFoundError(
            f"PawConnect database not found at {path}. "
            "Run the explicit database initialization before starting the app."
        )
    return _connect_database_file(path)


def _ensure_password_reset_schema(conn: sqlite3.Connection) -> None:
    conn.execute(_PASSWORD_RESET_OTPS_SCHEMA)


def _password_reset_otp_digest(reset_id: str, otp: str) -> str:
    pepper = _password_reset_pepper() or current_app.secret_key
    if not pepper:
        raise RuntimeError("Password recovery requires a Flask secret key.")
    pepper_bytes = pepper if isinstance(pepper, bytes) else str(pepper).encode("utf-8")
    message = f"{reset_id}:{otp}".encode("utf-8")
    return hmac.new(pepper_bytes, message, hashlib.sha256).hexdigest()


def _password_reset_pepper():
    return (
        current_app.config.get("PASSWORD_RESET_PEPPER")
        or os.environ.get("PAWCONNECT_PASSWORD_RESET_PEPPER")
    )


def _password_reset_account(method: str, contact: str) -> dict | None:
    normalized_contact = _normalized_login_identifier(method, contact)
    if not normalized_contact:
        return None

    conn = get_db_connection()
    try:
        _ensure_password_reset_schema(conn)
        conn.execute(
            "DELETE FROM password_reset_otps WHERE last_sent_at < ?",
            (int(time.time()) - 24 * 60 * 60,),
        )
        rows = conn.execute(
            """
            SELECT id, name, normalized_name, email, phone, password_hash,
                   selected_role, profile
            FROM users
            WHERE password_hash IS NOT NULL AND password_hash != ''
            """
        ).fetchall()
        conn.commit()
    finally:
        conn.close()

    matches = []
    for row in rows:
        try:
            profile = json.loads(row["profile"]) if row["profile"] else {}
        except (TypeError, ValueError):
            profile = {}
        if not isinstance(profile, dict):
            profile = {}
        identifiers = _account_login_identifiers(row, profile)
        if any(
            identifier_type == method
            and _normalized_login_identifier(identifier_type, value) == normalized_contact
            for identifier_type, value in identifiers
        ):
            matching_contact = next(
                value
                for identifier_type, value in identifiers
                if identifier_type == method
                and _normalized_login_identifier(identifier_type, value) == normalized_contact
            )
            account_data = dict(row)
            account_data["recovery_contact"] = matching_contact.strip()
            matches.append(account_data)

    return matches[0] if len(matches) == 1 else None


def _clear_password_reset_session() -> None:
    session.pop("password_reset_id", None)
    session.pop("password_reset_expires_at", None)


def _password_reset_record(reset_id: str):
    conn = get_db_connection()
    try:
        _ensure_password_reset_schema(conn)
        conn.execute(
            "DELETE FROM password_reset_otps WHERE last_sent_at < ?",
            (int(time.time()) - 24 * 60 * 60,),
        )
        conn.commit()
        return conn.execute(
            "SELECT * FROM password_reset_otps WHERE reset_id = ?",
            (reset_id,),
        ).fetchone()
    finally:
        conn.close()


def _save_veterinarian_upload(upload, kind):
    if not upload or not upload.filename:
        return None, None
    safe_original_name = secure_filename(upload.filename)
    extension = os.path.splitext(safe_original_name)[1].lower()
    allowed_extensions = {".jpg", ".jpeg", ".png"}
    maximum_size = VET_PROFILE_PHOTO_MAX_BYTES
    if kind == "registration_certificate":
        allowed_extensions.add(".pdf")
        maximum_size = VET_CERTIFICATE_MAX_BYTES
    if not safe_original_name or extension not in allowed_extensions:
        return None, "Choose a JPG, JPEG, PNG, or permitted PDF file."
    try:
        upload.stream.seek(0)
        contents = upload.stream.read(maximum_size + 1)
        upload.stream.seek(0)
    except (OSError, AttributeError):
        return None, "The uploaded file could not be read. Please try again."
    if len(contents) > maximum_size:
        return None, "The uploaded file exceeds the allowed size."
    is_valid_type = (
        (extension in {".jpg", ".jpeg"} and contents.startswith(b"\xff\xd8\xff"))
        or (extension == ".png" and contents.startswith(b"\x89PNG\r\n\x1a\n"))
        or (extension == ".pdf" and contents.startswith(b"%PDF-"))
    )
    if not is_valid_type:
        return None, "The uploaded file content does not match its extension."

    relative_directory = os.path.join("uploads", "veterinarians")
    directory = os.path.join(current_app.static_folder, relative_directory)
    os.makedirs(directory, exist_ok=True)
    stored_name = f"vet_{kind}_{uuid.uuid4().hex}{extension}"
    destination = os.path.join(directory, stored_name)
    try:
        with open(destination, "xb") as destination_file:
            destination_file.write(contents)
    except OSError:
        current_app.logger.exception("Unable to save veterinarian registration upload")
        return None, "The uploaded file could not be saved. Please try again."
    return {
        "path": "/".join(("uploads", "veterinarians", stored_name)),
        "filename": safe_original_name,
    }, None


def create_adopter_notification(
    conn: sqlite3.Connection,
    adopter_id: int,
    event_type: str,
    event_key: str,
    title: str,
    message: str,
    adoption_request_id: int | None = None,
) -> None:
    if event_type not in ADOPTER_NOTIFICATION_EVENTS:
        raise ValueError("Unsupported adopter notification event")
    conn.execute(
        """
        INSERT OR IGNORE INTO notifications
            (adopter_id, adoption_request_id, event_type, event_key, title, message)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (adopter_id, adoption_request_id, event_type, event_key, title, message),
    )


def create_veterinarian_notification(
    conn: sqlite3.Connection,
    veterinarian_id: int,
    appointment_id: int,
    event_type: str,
    title: str,
    message: str,
) -> None:
    if event_type not in VETERINARIAN_NOTIFICATION_EVENTS:
        raise ValueError("Unsupported veterinarian notification event")
    conn.execute(
        """
        INSERT OR IGNORE INTO notifications
            (veterinarian_id, appointment_id, event_type, event_key, title, message)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            veterinarian_id,
            appointment_id,
            event_type,
            f"veterinarian:{event_type}:{appointment_id}",
            title,
            message,
        ),
    )


def get_current_db_user() -> dict | None:
    user = session.get("user")
    if not isinstance(user, dict) or not user.get("name"):
        return None

    conn = get_db_connection()
    try:
        account_id = session.get("account_id")
        if isinstance(account_id, int) and account_id > 0:
            row = conn.execute(
                "SELECT id, name, selected_role FROM users WHERE id = ?",
                (account_id,),
            ).fetchone()
        else:
            normalized_name = user["name"].strip().lower()
            row = conn.execute(
                "SELECT id, name, selected_role FROM users WHERE normalized_name = ?",
                (normalized_name,),
            ).fetchone()
    finally:
        conn.close()
    if row and str(row["name"]).strip().casefold() != str(user["name"]).strip().casefold():
        return None
    return dict(row) if row else None


def require_session_role(role: str, allow_registration: bool = False):
    user = session.get("user")
    if not user:
        return redirect(url_for("auth.login"))
    db_user = get_current_db_user()
    if not db_user and role.casefold() in {"pet shelter", "veterinarian"}:
        session.clear()
        return redirect(url_for("auth.login"))
    if not db_user or (db_user.get("selected_role") or "").casefold() != role.casefold():
        from flask import abort
        abort(403)

    if role.casefold() in {"pet shelter", "veterinarian"}:
        stored_user = get_stored_user(db_user["name"])
        stored_profile = stored_user.get("profile", {}) if stored_user else {}
        if not isinstance(stored_profile, dict):
            stored_profile = {}

        if role.casefold() == "veterinarian":
            registration = stored_profile.get("veterinarian_registration")
            if not isinstance(registration, dict):
                registration = None
            if registration:
                if registration.get("submitted_at"):
                    if registration.get("verification_status") != "Verified" and not allow_registration:
                        return redirect(url_for("auth.registration_status"))
                elif not allow_registration:
                    try:
                        next_step = min(5, max(1, int(registration.get("last_completed_step", 0)) + 1))
                    except (TypeError, ValueError):
                        next_step = 1
                    return redirect(url_for("auth.veterinarian_registration", step=next_step))

        else:
            registration = stored_profile.get("shelter_registration")
            if not isinstance(registration, dict):
                registration = None
            if registration:
                if (
                    registration.get("registration_complete") is True
                    and registration.get("submitted_at")
                ):
                    if registration.get("verification_status") != "Approved":
                        if allow_registration:
                            return None
                        return redirect(url_for("auth.registration_status"))
                elif not allow_registration:
                    try:
                        next_step = min(6, max(1, int(session.get("shelter_registration", {}).get("last_completed_step", 0)) + 1))
                    except (AttributeError, TypeError, ValueError):
                        next_step = 1
                    return redirect(url_for("auth.shelter_registration", step=next_step))

    if role.casefold() == "veterinarian":
        stored_user = get_stored_user(db_user["name"])
        stored_profile = stored_user.get("profile", {}) if stored_user else {}
        if _normalize_status_value(
            stored_profile.get("account_status") or stored_profile.get("status")
        ) == "deactivated":
            from flask import abort
            abort(403)
    return None


def get_stored_user(name: str) -> dict | None:
    normalized = (name or "").strip().lower()
    if not normalized:
        return None
    conn = get_db_connection()
    row = conn.execute(
        "SELECT * FROM users WHERE normalized_name = ?",
        (normalized,)
    ).fetchone()
    conn.close()
    if not row:
        return None

    profile = {}
    if row["profile"]:
        try:
            profile = json.loads(row["profile"])
        except (TypeError, ValueError):
            profile = {}
    if not isinstance(profile, dict):
        profile = {}

    return {
        "id": row["id"],
        "name": row["name"],
        "phone": row["phone"],
        "email": row["email"],
        "password_hash": row["password_hash"],
        "selected_role": row["selected_role"],
        "profile": profile,
    }


def build_profile_from_stored_user(stored_user: dict) -> dict:
    profile = dict(stored_user.get("profile") or {})
    profile.setdefault("name", stored_user.get("name"))
    profile.setdefault("email", stored_user.get("email"))
    profile.setdefault("mobile", stored_user.get("phone"))
    profile.setdefault("selected_role", stored_user.get("selected_role"))
    return profile


def find_password_login_user(identifier: str) -> tuple[dict | None, bool]:
    normalized_identifier = (identifier or "").strip()
    if not normalized_identifier:
        return None, False

    conn = get_db_connection()
    try:
        rows = conn.execute(
            """
            SELECT id, name, normalized_name, phone, email, password_hash, selected_role, profile
            FROM users
            """
        ).fetchall()
    finally:
        conn.close()
    matches = []
    normalized_value = normalized_identifier.casefold()
    for row in rows:
        profile = {}
        if row["profile"]:
            try:
                profile = json.loads(row["profile"])
            except (TypeError, ValueError):
                profile = {}
        if not isinstance(profile, dict):
            profile = {}

        matches_name = any(
            isinstance(account_name, str)
            and account_name.strip().casefold() == normalized_value
            for account_name in (row["normalized_name"], row["name"])
        )
        stored_emails = (row["email"], profile.get("email"))
        matches_email = any(
            isinstance(email, str) and email.strip().casefold() == normalized_value
            for email in stored_emails
        )
        matches_shelter_alias = (
            isinstance(row["selected_role"], str)
            and row["selected_role"].strip().casefold() == "pet shelter"
            and any(
                isinstance(alias, str) and alias.strip().casefold() == normalized_value
                for alias in (profile.get("shelter_name"), profile.get("contact_person"))
            )
        )
        if not matches_name and not matches_email and not matches_shelter_alias:
            continue

        matches.append({
            "id": row["id"],
            "name": row["name"],
            "phone": row["phone"],
            "email": row["email"] or profile.get("email"),
            "password_hash": row["password_hash"],
            "selected_role": row["selected_role"],
            "profile": profile,
        })

    if len(matches) != 1:
        return None, len(matches) > 1
    return matches[0], False


def _normalized_login_identifier(identifier_type, value):
    if not isinstance(value, str):
        return ""
    cleaned = value.strip()
    if identifier_type == "phone":
        return "".join(character for character in cleaned if character.isdigit())
    if identifier_type in {"name", "email"}:
        return " ".join(cleaned.casefold().split())
    return ""


def _login_identifier_digest(identifier_type, value):
    normalized = _normalized_login_identifier(identifier_type, value)
    if not normalized:
        return None
    secret = current_app.secret_key
    secret_bytes = secret if isinstance(secret, bytes) else str(secret).encode("utf-8")
    message = f"{identifier_type}:{normalized}".encode("utf-8")
    return hmac.new(secret_bytes, message, hashlib.sha256).hexdigest()


def _is_deleted_login_identifier(conn, identifier_type, value):
    digest = _login_identifier_digest(identifier_type, value)
    if not digest:
        return False
    table_exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'deleted_login_identifiers'"
    ).fetchone()
    if not table_exists:
        return False
    return conn.execute(
        "SELECT 1 FROM deleted_login_identifiers "
        "WHERE identifier_type = ? AND identifier_digest = ?",
        (identifier_type, digest),
    ).fetchone() is not None


def _profile_login_identifiers(profile):
    identifiers = {"name": set(), "email": set(), "phone": set()}
    if not isinstance(profile, dict):
        return identifiers

    name_fields = {"name", "shelter_name", "contact_person", "contact_name", "full_name"}
    email_fields = {"email"}
    phone_fields = {"phone", "mobile"}

    def visit(value):
        if isinstance(value, dict):
            for key, child in value.items():
                normalized_key = str(key).casefold()
                if isinstance(child, str):
                    if normalized_key in name_fields:
                        identifiers["name"].add(child)
                    elif normalized_key in email_fields:
                        identifiers["email"].add(child)
                    elif normalized_key in phone_fields:
                        identifiers["phone"].add(child)
                    elif normalized_key == "account_email_mobile":
                        identifier_type = "email" if "@" in child else "phone"
                        identifiers[identifier_type].add(child)
                else:
                    visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)

    visit(profile)
    return identifiers


def _account_login_identifiers(row, profile):
    identifiers = _profile_login_identifiers(profile)
    identifiers["name"].add(row["name"])
    identifiers["name"].add(row["normalized_name"])
    identifiers["email"].add(row["email"])
    identifiers["phone"].add(row["phone"])
    return {
        (identifier_type, value)
        for identifier_type, values in identifiers.items()
        for value in values
        if _normalized_login_identifier(identifier_type, value)
    }


def _other_account_uses_identifier(conn, account_id, identifier_type, value):
    normalized = _normalized_login_identifier(identifier_type, value)
    rows = conn.execute(
        "SELECT id, name, normalized_name, email, phone, profile FROM users WHERE id != ?",
        (account_id,),
    ).fetchall()
    for row in rows:
        if identifier_type == "name":
            if any(
                _normalized_login_identifier("name", candidate) == normalized
                for candidate in (row["name"], row["normalized_name"])
            ):
                return True
        if identifier_type == "email" and _normalized_login_identifier("email", row["email"]) == normalized:
            return True
        if identifier_type == "phone" and _normalized_login_identifier("phone", row["phone"]) == normalized:
            return True
        try:
            profile = json.loads(row["profile"]) if row["profile"] else {}
        except (TypeError, ValueError):
            profile = {}
        for candidate in _profile_login_identifiers(profile)[identifier_type]:
            if _normalized_login_identifier(identifier_type, candidate) == normalized:
                return True
    return False


def save_user_profile(name: str, profile: dict):
    if not name or profile is None:
        return

    normalized = name.strip().lower()
    profile_data = json.dumps(profile, indent=2)
    phone = profile.get("mobile") or profile.get("phone") or ""
    email = profile.get("email", "")
    password_hash = profile.get("password_hash", "")
    selected_role = profile.get("selected_role", "")

    conn = get_db_connection()
    try:
        synthetic_row = {
            "name": name.strip(),
            "normalized_name": normalized,
            "email": email,
            "phone": phone,
        }
        for identifier_type, value in _account_login_identifiers(synthetic_row, profile):
            if _is_deleted_login_identifier(conn, identifier_type, value):
                return None
        conn.execute(
            """
            INSERT INTO users (name, normalized_name, phone, email, password_hash, selected_role, profile)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(normalized_name) DO UPDATE SET
                name = excluded.name,
                phone = excluded.phone,
                email = excluded.email,
                password_hash = excluded.password_hash,
                selected_role = excluded.selected_role,
                profile = excluded.profile
            """,
            (name.strip(), normalized, phone, email, password_hash, selected_role, profile_data),
        )
        conn.commit()
        row = conn.execute(
            "SELECT id FROM users WHERE normalized_name = ?",
            (normalized,),
        ).fetchone()
        return row["id"] if row else None
    finally:
        conn.close()


def redirect_for_role(role: str):
    if role == "Adopter":
        return redirect(url_for("auth.my_pet_hub"))
    if role == "Pet Shelter":
        return redirect(url_for("auth.shelter_dashboard"))
    if role == "Veterinarian":
        return redirect(url_for("auth.veterinarian_dashboard"))
    return redirect(url_for("auth.dashboard"))


def _veterinarian_registration_values(profile, account):
    saved = profile.get("veterinarian_registration")
    registration = dict(saved) if isinstance(saved, dict) else {}
    files = registration.get("files")
    registration["files"] = dict(files) if isinstance(files, dict) else {}
    registration.setdefault("qualification", profile.get("qualification", ""))
    registration.setdefault("qualification_other", "")
    registration.setdefault("specialization", profile.get("specialization") or profile.get("speciality") or profile.get("specialized_in") or "")
    registration.setdefault("specialization_other", "")
    registration.setdefault("years_experience", str(profile.get("years_of_experience") or profile.get("experience") or ""))
    registration.setdefault("graduation_year", "")
    registration.setdefault("professional_designation", profile.get("professional_designation", ""))
    registration.setdefault("council_registration_number", profile.get("council_registration_number", ""))
    registration.setdefault("issuing_council", profile.get("issuing_council", ""))
    registration.setdefault("declaration_accuracy", False)
    registration.setdefault("practice_type", profile.get("practice_type", ""))
    registration.setdefault("clinic_name", profile.get("clinic_name", ""))
    registration.setdefault("clinic_phone", profile.get("clinic_phone", ""))
    registration.setdefault("clinic_address", profile.get("clinic_address", ""))
    registration.setdefault("clinic_city", profile.get("clinic_city", ""))
    registration.setdefault("clinic_state", profile.get("clinic_state", ""))
    registration.setdefault("clinic_postal_code", profile.get("clinic_postal_code", ""))
    for field in ("services", "animals_treated", "working_days", "consultation_modes"):
        value = registration.get(field, profile.get(field, []))
        registration[field] = value if isinstance(value, list) else []
    registration.setdefault("service_other", "")
    registration.setdefault("availability_start", "")
    registration.setdefault("availability_end", "")
    registration.setdefault("consultation_fee", "")
    registration.setdefault("availability_note", "")
    registration.setdefault("email_editable", not bool(account["email"]))
    registration.setdefault("mobile_editable", not bool(account["phone"]))
    registration.setdefault("last_completed_step", 0)
    return registration


def _veterinarian_profile_upload(upload, file_kind):
    if not upload or not upload.filename:
        return None, None
    original_name = secure_filename(upload.filename)
    extension = os.path.splitext(original_name)[1].lower()
    if file_kind == "profile_photo":
        allowed_extensions = {".jpg", ".jpeg", ".png"}
        maximum_bytes = VET_PROFILE_PHOTO_MAX_BYTES
    else:
        allowed_extensions = {".pdf", ".jpg", ".jpeg", ".png"}
        maximum_bytes = VET_CERTIFICATE_MAX_BYTES
    if not original_name or extension not in allowed_extensions:
        return None, "Choose a permitted JPG, JPEG, PNG, or PDF file."
    try:
        upload.stream.seek(0)
        contents = upload.stream.read(maximum_bytes + 1)
        upload.stream.seek(0)
    except (AttributeError, OSError):
        return None, "The uploaded file could not be read."
    if len(contents) > maximum_bytes:
        return None, "The uploaded file exceeds the maximum allowed size."
    valid_content = (
        (extension in {".jpg", ".jpeg"} and contents.startswith(b"\xff\xd8\xff"))
        or (extension == ".png" and contents.startswith(b"\x89PNG\r\n\x1a\n"))
        or (extension == ".pdf" and contents.startswith(b"%PDF-"))
    )
    if not valid_content:
        return None, "The uploaded file content does not match its extension."

    directory = os.path.join(current_app.instance_path, "uploads", "veterinarians")
    os.makedirs(directory, exist_ok=True)
    stored_name = f"vet_{file_kind}_{uuid.uuid4().hex}{extension}"
    destination = os.path.join(directory, stored_name)
    try:
        with open(destination, "xb") as file_handle:
            file_handle.write(contents)
    except OSError:
        current_app.logger.exception("Unable to store veterinarian registration upload")
        return None, "The uploaded file could not be saved."
    return {"storage_key": stored_name, "filename": original_name}, None


def _valid_registration_date(value, maximum=None):
    try:
        parsed = datetime.strptime(value, "%Y-%m-%d").date()
        if parsed.isoformat() != value or (maximum is not None and parsed > maximum):
            return None
        return parsed
    except (TypeError, ValueError):
        return None


def _veterinarian_registration_from_user(row):
    try:
        profile = json.loads(row["profile"] or "{}")
    except (TypeError, ValueError):
        profile = {}
    if not isinstance(profile, dict):
        profile = {}
    registration = profile.get("veterinarian_registration")
    return registration if isinstance(registration, dict) else None


def _veterinarian_appointment_schedule(row):
    registration = _veterinarian_registration_from_user(row)
    if registration and registration.get("submitted_at"):
        return registration, True

    profile = _profile_from_row(row)
    availability = profile.get("availability")
    availability = availability if isinstance(availability, dict) else {}
    start_time = availability.get("start_time") or profile.get("availability_start")
    end_time = availability.get("end_time") or profile.get("availability_end")
    if not start_time or not end_time:
        return None, False
    return {
        "working_days": availability.get("working_days", profile.get("working_days", [])),
        "availability_start": start_time,
        "availability_end": end_time,
        "animals_treated": profile.get("animals_treated", []),
        "services": profile.get("services", []),
        "consultation_modes": profile.get("consultation_modes", []),
    }, False


def _veterinarian_registration_supports_pet_and_slot(row, pet_type, appointment_at=None):
    registration = _veterinarian_registration_from_user(row)
    is_submitted_registration = bool(registration and registration.get("submitted_at"))
    if is_submitted_registration:
        if registration.get("verification_status") != "Verified":
            return False
        animals = registration.get("animals_treated")
        if not isinstance(animals, list) or pet_type not in animals:
            return False
    else:
        registration, _ = _veterinarian_appointment_schedule(row)
        if not registration:
            return appointment_at is None
        animals = registration.get("animals_treated")
        if isinstance(animals, list) and animals and pet_type not in animals:
            return False
    if appointment_at is None:
        return True
    working_days = registration.get("working_days")
    if not isinstance(working_days, list) or appointment_at.strftime("%A") not in working_days:
        return False
    try:
        start_time = datetime.strptime(registration.get("availability_start", ""), "%H:%M").time()
        end_time = datetime.strptime(registration.get("availability_end", ""), "%H:%M").time()
    except ValueError:
        return False
    return start_time <= appointment_at.time() < end_time


def _veterinarian_supports_appointment(row, pet_type, appointment_at, service_type="", consultation_mode=""):
    registration, is_submitted_registration = _veterinarian_appointment_schedule(row)
    if not registration:
        return False
    if not _veterinarian_registration_supports_pet_and_slot(row, pet_type, appointment_at):
        return False
    if appointment_at.minute % APPOINTMENT_SLOT_INTERVAL_MINUTES or appointment_at.second or appointment_at.microsecond:
        return False
    if not is_submitted_registration:
        return not service_type and not consultation_mode
    services = registration.get("services")
    services = services if isinstance(services, list) else []
    offered_services = {service for service in services if service != "Other"}
    if "Other" in services and registration.get("service_other"):
        offered_services.add(registration["service_other"])
    if not service_type or service_type not in offered_services:
        return False
    modes = registration.get("consultation_modes")
    if not isinstance(modes, list) or not modes:
        return False
    if not consultation_mode or consultation_mode not in modes:
        return False
    return True


def _validate_veterinarian_registration_step(step, registration, account, submitted_email=None, submitted_mobile=None):
    errors = []
    today = datetime.now().date()
    if step in (1, 5):
        full_name = str(registration.get("full_name") or "").strip()
        email = str(submitted_email if submitted_email is not None else account["email"] or "").strip()
        mobile = str(submitted_mobile if submitted_mobile is not None else account["phone"] or "").strip()
        if not full_name or len(full_name) > 150:
            errors.append("Full name is required and must be 150 characters or fewer.")
        if registration.get("gender") not in {"Male", "Female", "Other"}:
            errors.append("Select a valid gender.")
        if not _valid_registration_date(registration.get("dob"), today):
            errors.append("Enter a valid date of birth that is not in the future.")
        if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
            errors.append("Enter a valid email address.")
        if not re.fullmatch(r"\+?[0-9][0-9 ()-]{6,20}", mobile):
            errors.append("Enter a valid mobile number.")
        if account["email"] and email.casefold() != account["email"].casefold():
            errors.append("Email address is a protected account identifier and cannot be changed here.")
        if account["phone"] and mobile != account["phone"]:
            errors.append("Mobile number is a protected account identifier and cannot be changed here.")

    if step in (2, 5):
        if registration.get("qualification") not in VET_QUALIFICATIONS:
            errors.append("Select a valid veterinary qualification.")
        qualification_other = str(registration.get("qualification_other") or "").strip()
        if len(qualification_other) > 120:
            errors.append("Other veterinary qualification must be 120 characters or fewer.")
        if registration.get("qualification") == "Other" and not qualification_other:
            errors.append("Specify the other veterinary qualification.")
        if registration.get("specialization") not in VET_SPECIALIZATIONS:
            errors.append("Select a valid specialization.")
        specialization_other = str(registration.get("specialization_other") or "").strip()
        if len(specialization_other) > 120:
            errors.append("Other specialization must be 120 characters or fewer.")
        if registration.get("specialization") == "Other" and not specialization_other:
            errors.append("Specify the other specialization.")
        years = str(registration.get("years_experience", "")).strip()
        if not years.isdigit() or int(years) > 80:
            errors.append("Years of experience must be a whole number from 0 to 80.")
        graduation_year = str(registration.get("graduation_year", "")).strip()
        if not graduation_year.isdigit() or not 1900 <= int(graduation_year) <= today.year:
            errors.append("Enter a valid year of graduation.")
        designation = str(registration.get("professional_designation") or "").strip()
        if not designation or len(designation) > 120:
            errors.append("Professional designation is required and must be 120 characters or fewer.")
        council_number = str(registration.get("council_registration_number", "")).strip()
        if not council_number or len(council_number) > 100:
            errors.append("Veterinary council registration number is required and must be 100 characters or fewer.")
        issuing_council = str(registration.get("issuing_council") or "").strip()
        if not issuing_council or len(issuing_council) > 150:
            errors.append("Issuing veterinary council/state is required and must be 150 characters or fewer.")
        if not registration.get("files", {}).get("registration_certificate"):
            errors.append("Upload the veterinary registration certificate.")
        if not registration.get("declaration_accuracy"):
            errors.append("Confirm that your professional information is accurate.")

    if step in (3, 5):
        if registration.get("practice_type") not in VET_PRACTICE_TYPES:
            errors.append("Select a valid practice type.")
        requires_clinic = registration.get("practice_type") in {"Own Clinic", "Veterinary Hospital"}
        for field, label, limit in (
            ("clinic_name", "Clinic/practice name", 150),
            ("clinic_address", "Clinic address", 500),
            ("clinic_city", "Clinic city", 100),
            ("clinic_state", "Clinic state", 100),
            ("clinic_postal_code", "Clinic postal code", 30),
        ):
            value = str(registration.get(field, "")).strip()
            if requires_clinic and not value:
                errors.append(f"{label} is required for this practice type.")
            if len(value) > limit:
                errors.append(f"{label} must be {limit} characters or fewer.")
        clinic_phone = str(registration.get("clinic_phone", "")).strip()
        if clinic_phone and not re.fullmatch(r"\+?[0-9][0-9 ()-]{6,20}", clinic_phone):
            errors.append("Enter a valid clinic contact number.")
        for field, label, limit in (
            ("address", "Contact address", 500),
            ("city", "Contact city", 100),
            ("state", "Contact state", 100),
            ("pin_code", "Contact postal code", 30),
        ):
            if len(str(registration.get(field, ""))) > limit:
                errors.append(f"{label} must be {limit} characters or fewer.")

    if step in (4, 5):
        services = registration.get("services") if isinstance(registration.get("services"), list) else []
        animals = registration.get("animals_treated") if isinstance(registration.get("animals_treated"), list) else []
        modes = registration.get("consultation_modes") if isinstance(registration.get("consultation_modes"), list) else []
        days = registration.get("working_days") if isinstance(registration.get("working_days"), list) else []
        if not services or any(value not in VET_SERVICES for value in services):
            errors.append("Select at least one valid service.")
        service_other = str(registration.get("service_other") or "").strip()
        if len(service_other) > 120:
            errors.append("Other service must be 120 characters or fewer.")
        if "Other" in services and not service_other:
            errors.append("Specify the other service.")
        if not animals:
            errors.append("Select at least one animal type you treat.")
        elif any(value not in VET_ANIMALS for value in animals):
            errors.append("Select only supported animal types.")
        if not modes or any(value not in VET_CONSULTATION_MODES for value in modes):
            errors.append("Select at least one consultation mode.")
        if not days or any(value not in VET_WORKING_DAYS for value in days):
            errors.append("Select at least one working day.")
        if len(str(registration.get("availability_note") or "")) > 200:
            errors.append("Availability notes must be 200 characters or fewer.")
        start_time = str(registration.get("availability_start", ""))
        end_time = str(registration.get("availability_end", ""))
        try:
            start = datetime.strptime(start_time, "%H:%M").time()
            end = datetime.strptime(end_time, "%H:%M").time()
            if start.strftime("%H:%M") != start_time or end.strftime("%H:%M") != end_time or end <= start:
                raise ValueError
        except ValueError:
            errors.append("Enter valid working hours with an end time after the start time.")
        fee = str(registration.get("consultation_fee", "")).strip()
        if fee:
            try:
                if not Decimal(fee).is_finite() or Decimal(fee) < 0:
                    raise InvalidOperation
            except (InvalidOperation, ValueError):
                errors.append("Consultation fee must be a non-negative number.")
    return errors


def persist_profile():
    user = session.get("user")
    profile = session.get("profile")
    if not user or not profile:
        return
    if session.get("selected_role"):
        profile["selected_role"] = session["selected_role"]
    if not profile.get("name"):
        profile["name"] = user.get("name")
    if not profile.get("phone"):
        profile["phone"] = user.get("phone")
    account_id = save_user_profile(user.get("name", ""), profile)
    if not account_id:
        session.clear()
        flash("This account cannot be restored with previously removed login details.", "error")
        return
    session["account_id"] = account_id
    session.pop("registration_pending", None)


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        phone = request.form.get("phone", "").strip()

        if not name or not phone:
            flash("Please enter both your name and phone number.", "error")
        else:
            conn = get_db_connection()
            try:
                removed_identifier = (
                    _is_deleted_login_identifier(conn, "name", name)
                    or _is_deleted_login_identifier(conn, "email", name)
                    or _is_deleted_login_identifier(conn, "phone", phone)
                )
            finally:
                conn.close()
            if removed_identifier:
                flash("This account is no longer available. Please use different registration details.", "error")
            else:
                stored_user = get_stored_user(name)
                if stored_user and stored_user.get("password_hash"):
                    flash("Already a registered user? Login with name and password.", "error")
                elif stored_user and (stored_user.get("phone") or "").strip() != phone:
                    flash("The name and phone number do not match an active account.", "error")
                else:
                    session["login_name"] = name
                    session["login_phone"] = phone
                    session["login_otp"] = generate_otp()
                    if stored_user:
                        session["login_account_id"] = stored_user["id"]
                        session.pop("registration_pending", None)
                    else:
                        session.pop("login_account_id", None)
                        session["registration_pending"] = True
                    return redirect(url_for("auth.verify_otp"))

    return render_template("login.html")


@auth_bp.route("/admin-login", methods=["GET", "POST"])
def admin_login():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        password = request.form.get("password", "").strip()
        if name == ADMIN_USER_NAME and password == ADMIN_PASSWORD:
            session["user"] = {
                "name": ADMIN_USER_NAME,
                "phone": "admin",
            }
            session["profile"] = {"name": ADMIN_USER_NAME, "role": "Administrator"}
            session["profile"]["selected_role"] = "Admin"
            session["is_admin"] = True
            return redirect(url_for("auth.admin_dashboard"))

        flash("Invalid username or password.", "error")

    return render_template("admin_login.html")


@auth_bp.route("/password-login", methods=["GET", "POST"])
def password_login():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        password = request.form.get("password", "")

        if not name or not password:
            flash("Please enter both name and password.", "error")
        else:
            conn = get_db_connection()
            try:
                removed_identifier = (
                    _is_deleted_login_identifier(conn, "name", name)
                    or _is_deleted_login_identifier(conn, "email", name)
                )
            finally:
                conn.close()
            stored_user, ambiguous_identifier = (
                (None, False) if removed_identifier
                else find_password_login_user(name)
            )

            if removed_identifier:
                flash("This account is no longer available.", "error")
            elif ambiguous_identifier:
                flash("This name matches multiple accounts. Use your registered email or unique account name.", "error")
            elif not stored_user:
                flash("No account found. Use name and phone to register.", "error")
            elif stored_user.get("password_hash") and check_password_hash(stored_user["password_hash"], password):
                session["user"] = {
                    "name": stored_user.get("name", name),
                    "phone": stored_user.get("mobile") or stored_user.get("phone"),
                }
                session["account_id"] = stored_user["id"]
                session.pop("registration_pending", None)
                session["profile"] = build_profile_from_stored_user(stored_user)
                session["selected_role"] = stored_user.get("selected_role")
                return redirect_for_role(stored_user.get("selected_role"))
            else:
                flash("Invalid name or password.", "error")

    return render_template("password_login.html")


@auth_bp.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    if request.method == "GET":
        return render_template(
            "forgot_password.html",
            csrf_token=generate_csrf_token(),
        )

    if not validate_csrf_token(request.form.get("csrf_token")):
        flash("Your request could not be verified. Please try again.", "error")
        return redirect(url_for("auth.forgot_password"))

    method = request.form.get("method", "").strip().casefold()
    contact = request.form.get("contact", "").strip()
    normalized_contact = _normalized_login_identifier(method, contact)
    if method not in {"email", "phone"} or not contact or not normalized_contact:
        flash("Choose a delivery method and enter the registered contact information.", "error")
        return render_template("forgot_password.html", csrf_token=generate_csrf_token())
    if method == "email" and ("@" not in contact or len(contact) > 254):
        flash("Enter a valid registered email address.", "error")
        return render_template("forgot_password.html", csrf_token=generate_csrf_token())
    if method == "phone" and not 7 <= len(normalized_contact) <= 15:
        flash("Enter a valid registered mobile number.", "error")
        return render_template("forgot_password.html", csrf_token=generate_csrf_token())
    if not is_password_reset_delivery_configured(method):
        flash(
            "Password recovery delivery is not configured. Please contact support.",
            "error",
        )
        return render_template("forgot_password.html", csrf_token=generate_csrf_token())
    account = _password_reset_account(method, contact)
    now = int(time.time())
    _clear_password_reset_session()
    if not account:
        session["password_reset_id"] = secrets.token_urlsafe(32)
        session["password_reset_expires_at"] = now + PASSWORD_RESET_OTP_TTL_SECONDS
        flash(
            "If the details match an account, check the selected contact for a code; otherwise try again later.",
            "info",
        )
        return redirect(url_for("auth.verify_password_reset_otp"))

    conn = get_db_connection()
    try:
        _ensure_password_reset_schema(conn)
        recent_sends = conn.execute(
            """
            SELECT COALESCE(SUM(send_count), 0)
            FROM password_reset_otps
            WHERE user_id = ? AND last_sent_at >= ?
            """,
            (account["id"], now - 24 * 60 * 60),
        ).fetchone()[0]
        if recent_sends >= PASSWORD_RESET_MAX_SENDS_PER_DAY:
            active = conn.execute(
                """
                SELECT reset_id, expires_at FROM password_reset_otps
                WHERE user_id = ? AND expires_at > ? AND attempts < ?
                ORDER BY last_sent_at DESC LIMIT 1
                """,
                (account["id"], now, PASSWORD_RESET_MAX_ATTEMPTS),
            ).fetchone()
            if active:
                session["password_reset_id"] = active["reset_id"]
                session["password_reset_expires_at"] = active["expires_at"]
                flash(
                    "If the details match an account, check the selected contact for a code; otherwise try again later.",
                    "info",
                )
                return redirect(url_for("auth.verify_password_reset_otp"))
            flash(
                "If the details match an account, check the selected contact for a code; otherwise try again later.",
                "info",
            )
            session["password_reset_id"] = secrets.token_urlsafe(32)
            session["password_reset_expires_at"] = now + PASSWORD_RESET_OTP_TTL_SECONDS
            return redirect(url_for("auth.verify_password_reset_otp"))

        recent = conn.execute(
            """
            SELECT reset_id, expires_at, last_sent_at
            FROM password_reset_otps
            WHERE user_id = ? AND last_sent_at > ?
            ORDER BY last_sent_at DESC LIMIT 1
            """,
            (account["id"], now - PASSWORD_RESET_RESEND_COOLDOWN_SECONDS),
        ).fetchone()
        if recent:
            session["password_reset_id"] = recent["reset_id"]
            session["password_reset_expires_at"] = recent["expires_at"]
            flash(
                "If the details match an account, check the selected contact for a code; otherwise try again later.",
                "info",
            )
            return redirect(url_for("auth.verify_password_reset_otp"))

        reset_id = secrets.token_urlsafe(32)
        otp = str(secrets.randbelow(900000) + 100000)
        expires_at = now + PASSWORD_RESET_OTP_TTL_SECONDS
        conn.execute(
            """
            UPDATE password_reset_otps SET attempts = ?
            WHERE user_id = ? AND attempts < ?
            """,
            (PASSWORD_RESET_MAX_ATTEMPTS, account["id"], PASSWORD_RESET_MAX_ATTEMPTS),
        )
        conn.execute(
            """
            INSERT INTO password_reset_otps
                (reset_id, user_id, method, destination, otp_digest, expires_at, created_at, last_sent_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                reset_id,
                account["id"],
                method,
                account["recovery_contact"],
                _password_reset_otp_digest(reset_id, otp),
                expires_at,
                now,
                now,
            ),
        )
        conn.commit()
    finally:
        conn.close()

    try:
        send_password_reset_otp(method, account["recovery_contact"], otp)
    except PasswordResetDeliveryError:
        conn = get_db_connection()
        try:
            _ensure_password_reset_schema(conn)
            conn.execute("DELETE FROM password_reset_otps WHERE reset_id = ?", (reset_id,))
            conn.commit()
        finally:
            conn.close()
        session["password_reset_id"] = secrets.token_urlsafe(32)
        session["password_reset_expires_at"] = int(time.time()) + PASSWORD_RESET_OTP_TTL_SECONDS
        flash(
            "If the details match an account, check the selected contact for a code; otherwise try again later.",
            "info",
        )
        return redirect(url_for("auth.verify_password_reset_otp"))

    session["password_reset_id"] = reset_id
    session["password_reset_expires_at"] = expires_at
    flash(
        "If the details match an account, check the selected contact for a code; otherwise try again later.",
        "info",
    )
    return redirect(url_for("auth.verify_password_reset_otp"))


@auth_bp.route("/verify-password-reset-otp", methods=["GET", "POST"])
def verify_password_reset_otp():
    reset_id = session.get("password_reset_id")
    if not isinstance(reset_id, str) or not reset_id:
        return redirect(url_for("auth.forgot_password"))

    if request.method == "POST":
        if not validate_csrf_token(request.form.get("csrf_token")):
            flash("Your request could not be verified. Please try again.", "error")
        else:
            entered_otp = request.form.get("otp", "").strip()
            record = _password_reset_record(reset_id)
            now = int(time.time())
            if (
                not record
                or record["verified_at"] is not None
                or record["attempts"] >= PASSWORD_RESET_MAX_ATTEMPTS
            ):
                flash("This code is invalid or has expired. Request a new code.", "error")
            elif record["expires_at"] <= now:
                flash("This code has expired. Request a new code.", "error")
            elif not re.fullmatch(r"\d{6}", entered_otp):
                conn = get_db_connection()
                try:
                    conn.execute(
                        "UPDATE password_reset_otps SET attempts = attempts + 1 WHERE reset_id = ?",
                        (reset_id,),
                    )
                    conn.commit()
                finally:
                    conn.close()
                flash("Invalid code. Please try again.", "error")
            elif hmac.compare_digest(
                record["otp_digest"],
                _password_reset_otp_digest(reset_id, entered_otp),
            ):
                conn = get_db_connection()
                try:
                    conn.execute(
                        "UPDATE password_reset_otps SET verified_at = ?, expires_at = ? WHERE reset_id = ?",
                        (now, now + PASSWORD_RESET_OTP_TTL_SECONDS, reset_id),
                    )
                    conn.commit()
                finally:
                    conn.close()
                session["password_reset_expires_at"] = now + PASSWORD_RESET_OTP_TTL_SECONDS
                return redirect(url_for("auth.reset_password"))
            else:
                conn = get_db_connection()
                try:
                    conn.execute(
                        "UPDATE password_reset_otps SET attempts = attempts + 1 WHERE reset_id = ?",
                        (reset_id,),
                    )
                    conn.commit()
                finally:
                    conn.close()
                flash("Invalid code. Please try again.", "error")

    return render_template(
        "verify_password_reset_otp.html",
        csrf_token=generate_csrf_token(),
        expires_at=session.get("password_reset_expires_at", 0),
        max_attempts=PASSWORD_RESET_MAX_ATTEMPTS,
    )


@auth_bp.route("/forgot-password/resend", methods=["POST"])
def resend_password_reset_otp():
    reset_id = session.get("password_reset_id")
    if not isinstance(reset_id, str) or not reset_id:
        return redirect(url_for("auth.forgot_password"))
    if not validate_csrf_token(request.form.get("csrf_token")):
        flash("Your request could not be verified. Please try again.", "error")
        return redirect(url_for("auth.verify_password_reset_otp"))

    record = _password_reset_record(reset_id)
    if not record or record["verified_at"] is not None:
        flash(
            "If a code was delivered, you can enter it here. Request another after the cooldown.",
            "info",
        )
        return redirect(url_for("auth.verify_password_reset_otp"))
    if not is_password_reset_delivery_configured(record["method"]):
        flash("Password recovery delivery is not configured. Please contact support.", "error")
        return redirect(url_for("auth.verify_password_reset_otp"))
    now = int(time.time())
    if now - record["last_sent_at"] < PASSWORD_RESET_RESEND_COOLDOWN_SECONDS:
        flash(
            "If a code was delivered, you can enter it here. Request another after the cooldown.",
            "info",
        )
        return redirect(url_for("auth.verify_password_reset_otp"))

    conn = get_db_connection()
    try:
        _ensure_password_reset_schema(conn)
        recent_sends = conn.execute(
            """
            SELECT COALESCE(SUM(send_count), 0)
            FROM password_reset_otps
            WHERE user_id = ? AND last_sent_at >= ?
            """,
            (record["user_id"], now - 24 * 60 * 60),
        ).fetchone()[0]
        if recent_sends >= PASSWORD_RESET_MAX_SENDS_PER_DAY:
            flash(
                "If a code was delivered, you can enter it here. Request another after the cooldown.",
                "info",
            )
            return redirect(url_for("auth.verify_password_reset_otp"))

        account_row = conn.execute(
            "SELECT id FROM users WHERE id = ?",
            (record["user_id"],),
        ).fetchone()
        if not account_row:
            _clear_password_reset_session()
            flash("This recovery request is no longer available.", "error")
            return redirect(url_for("auth.forgot_password"))
        otp = str(secrets.randbelow(900000) + 100000)
        expires_at = now + PASSWORD_RESET_OTP_TTL_SECONDS
        conn.execute(
            """
            UPDATE password_reset_otps
            SET otp_digest = ?, expires_at = ?, attempts = 0,
                last_sent_at = ?, send_count = send_count + 1, verified_at = NULL
            WHERE reset_id = ?
            """,
            (_password_reset_otp_digest(reset_id, otp), expires_at, now, reset_id),
        )
        conn.commit()
    finally:
        conn.close()

    try:
        send_password_reset_otp(record["method"], record["destination"], otp)
    except PasswordResetDeliveryError:
        conn = get_db_connection()
        try:
            conn.execute(
                "UPDATE password_reset_otps SET attempts = ? WHERE reset_id = ?",
                (PASSWORD_RESET_MAX_ATTEMPTS, reset_id),
            )
            conn.commit()
        finally:
            conn.close()
        flash(
            "If a code was delivered, you can enter it here. Request another after the cooldown.",
            "info",
        )
        return redirect(url_for("auth.verify_password_reset_otp"))

    session["password_reset_expires_at"] = expires_at
    flash(
        "If a code was delivered, you can enter it here. Request another after the cooldown.",
        "info",
    )
    return redirect(url_for("auth.verify_password_reset_otp"))


@auth_bp.route("/reset-password", methods=["GET", "POST"])
def reset_password():
    reset_id = session.get("password_reset_id")
    record = _password_reset_record(reset_id) if isinstance(reset_id, str) else None
    now = int(time.time())
    if (
        not record
        or record["verified_at"] is None
        or record["expires_at"] <= now
        or session.get("password_reset_expires_at", 0) <= now
    ):
        flash("Verify a valid code before resetting your password.", "error")
        return redirect(url_for("auth.forgot_password"))

    if request.method == "POST":
        if not validate_csrf_token(request.form.get("csrf_token")):
            flash("Your request could not be verified. Please try again.", "error")
        else:
            password = request.form.get("password", "")
            confirm_password = request.form.get("confirm_password", "")
            if not password or not confirm_password:
                flash("Both password fields are required.", "error")
            elif password != confirm_password:
                flash("The passwords do not match.", "error")
            elif len(password) < 8:
                flash("Password must be at least 8 characters long.", "error")
            elif len(password) > 128:
                flash("Password must be no longer than 128 characters.", "error")
            else:
                password_hash = generate_password_hash(password)
                conn = get_db_connection()
                try:
                    _ensure_password_reset_schema(conn)
                    conn.execute("BEGIN IMMEDIATE")
                    account = conn.execute(
                        "SELECT profile FROM users WHERE id = ?",
                        (record["user_id"],),
                    ).fetchone()
                    if not account:
                        conn.rollback()
                        _clear_password_reset_session()
                        flash("This recovery request is no longer available.", "error")
                        return redirect(url_for("auth.forgot_password"))
                    try:
                        profile = json.loads(account["profile"]) if account["profile"] else {}
                    except (TypeError, ValueError):
                        profile = {}
                    if not isinstance(profile, dict):
                        profile = {}
                    profile["password_hash"] = password_hash
                    conn.execute(
                        "UPDATE users SET password_hash = ?, profile = ? WHERE id = ?",
                        (password_hash, json.dumps(profile), record["user_id"]),
                    )
                    conn.execute(
                        "DELETE FROM password_reset_otps WHERE user_id = ?",
                        (record["user_id"],),
                    )
                    conn.commit()
                except sqlite3.Error:
                    if conn.in_transaction:
                        conn.rollback()
                    raise
                finally:
                    conn.close()
                _clear_password_reset_session()
                flash("Your password has been reset. Please sign in with your new password.", "success")
                return redirect(url_for("auth.password_login"))

    return render_template(
        "reset_password.html",
        csrf_token=generate_csrf_token(),
    )


@auth_bp.route("/verify-otp", methods=["GET", "POST"])
def verify_otp():
    if "login_otp" not in session:
        return redirect(url_for("auth.login"))

    if request.method == "POST":
        entered_otp = request.form.get("otp", "").strip()
        if entered_otp == session.get("login_otp"):
            user_name = session.get("login_name", "")
            stored_user = get_stored_user(user_name)
            expected_account_id = session.get("login_account_id")
            if expected_account_id is not None and (
                not stored_user
                or stored_user.get("id") != expected_account_id
                or (stored_user.get("phone") or "").strip() != session.get("login_phone")
            ):
                for key in ("login_name", "login_phone", "login_otp", "login_account_id"):
                    session.pop(key, None)
                session.pop("registration_pending", None)
                flash("This account is no longer available. Please sign in again.", "error")
                return redirect(url_for("auth.login"))

            session["user"] = {
                "name": user_name,
                "phone": session.get("login_phone"),
            }
            if stored_user:
                session["account_id"] = stored_user["id"]
                session["profile"] = build_profile_from_stored_user(stored_user)
                session.pop("registration_pending", None)
            for key in ("login_name", "login_phone", "login_otp", "login_account_id"):
                session.pop(key, None)
            return redirect(url_for("auth.role_choice"))

        flash("Invalid OTP. Please try again.", "error")

    return render_template(
        "verify_otp.html",
        name=session.get("login_name"),
        phone=session.get("login_phone"),
    )


@auth_bp.route("/dashboard")
def dashboard():
    user = session.get("user")
    if not user:
        return redirect(url_for("auth.login"))
    profile = session.get("profile")
    profile = profile if isinstance(profile, dict) else {}
    role = str(session.get("selected_role") or profile.get("selected_role") or "").casefold()
    if role in {"pet shelter", "veterinarian"} and not get_current_db_user():
        session.clear()
        return redirect(url_for("auth.login"))
    return render_template("dashboard.html", user=user, profile=profile)


@auth_bp.route("/admin-dashboard")
def admin_dashboard():
    user = session.get("user")
    if not user or not session.get("is_admin"):
        return redirect(url_for("auth.admin_login"))
    return render_template("admin_dashboard.html", user=user)


@auth_bp.route("/admin/adopters")
def admin_adopters():
    user = session.get("user")
    if not user or not session.get("is_admin"):
        return redirect(url_for("auth.admin_login"))

    adopters = []
    conn = get_db_connection()
    rows = conn.execute(
        "SELECT name, phone, email, profile FROM users "
        "WHERE lower(selected_role) = ? ORDER BY name",
        ("adopter",),
    ).fetchall()
    conn.close()

    for row in rows:
        profile = {}
        if row["profile"]:
            try:
                profile = json.loads(row["profile"])
            except (TypeError, ValueError):
                profile = {}

        adopted_pet = profile.get("adopted_pet")
        adopters.append({
            "name": profile.get("name") or row["name"] or "Not provided",
            "age": profile.get("age") or "Not provided",
            "gender": profile.get("gender") or "Not provided",
            "email": profile.get("email") or row["email"] or "Not provided",
            "mobile": profile.get("mobile") or profile.get("phone") or row["phone"] or "Not provided",
            "location": ", ".join(filter(None, [profile.get("city"), profile.get("state")])) or "Not provided",
            "status": "Registered",
            "adopted_pet": adopted_pet if isinstance(adopted_pet, dict) else None,
        })

    return render_template("admin_adopters.html", user=user, adopters=adopters)


def _quote_identifier(value):
    return '"' + value.replace('"', '""') + '"'


def _is_path_within(path, parent):
    try:
        return os.path.commonpath((parent, path)) == parent
    except ValueError:
        return False


def _account_deletion_rows(conn, account_id):
    table_names = [
        row["name"]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
    ]
    primary_keys = {}
    foreign_keys = {}
    foreign_key_targets = {
        row["table"]
        for table in table_names
        for row in conn.execute(f"PRAGMA foreign_key_list({_quote_identifier(table)})").fetchall()
    }
    for table in table_names:
        quoted_table = _quote_identifier(table)
        columns = conn.execute(f"PRAGMA table_info({quoted_table})").fetchall()
        primary_key_columns = [column["name"] for column in columns if column["pk"]]
        if len(primary_key_columns) == 1:
            primary_keys[table] = primary_key_columns[0]
        elif table not in foreign_key_targets:
            primary_keys[table] = "rowid"
        else:
            raise sqlite3.DatabaseError(
                f"Safe account deletion cannot identify referenced rows in table {table}."
            )
        foreign_keys[table] = conn.execute(
            f"PRAGMA foreign_key_list({quoted_table})"
        ).fetchall()

    rows_to_delete = {table: set() for table in table_names}
    rows_to_delete["users"].add(account_id)
    changed = True
    while changed:
        changed = False
        for child_table, constraints in foreign_keys.items():
            if child_table == "users":
                continue
            quoted_child = _quote_identifier(child_table)
            child_pk = _quote_identifier(primary_keys[child_table])
            for constraint in constraints:
                parent_table = constraint["table"]
                if parent_table not in rows_to_delete:
                    raise sqlite3.DatabaseError(
                        f"Unsupported foreign-key target in table {child_table}."
                    )
                parent_pk = primary_keys[parent_table]
                parent_column = constraint["to"] or parent_pk
                if parent_column != parent_pk:
                    raise sqlite3.DatabaseError(
                        f"Safe account deletion cannot resolve the foreign key in table {child_table}."
                    )
                parent_values = rows_to_delete[parent_table]
                if not parent_values:
                    continue
                child_column = _quote_identifier(constraint["from"])
                for offset in range(0, len(parent_values), 400):
                    values = list(parent_values)[offset:offset + 400]
                    placeholders = ", ".join("?" for _ in values)
                    matches = conn.execute(
                        f"SELECT {child_pk} FROM {quoted_child} "
                        f"WHERE {child_column} IN ({placeholders})",
                        values,
                    ).fetchall()
                    before = len(rows_to_delete[child_table])
                    rows_to_delete[child_table].update(match[0] for match in matches)
                    changed = changed or len(rows_to_delete[child_table]) != before

    children_by_parent = {table: set() for table in table_names}
    for child_table, constraints in foreign_keys.items():
        for constraint in constraints:
            parent_table = constraint["table"]
            if parent_table in children_by_parent and parent_table != child_table:
                children_by_parent[parent_table].add(child_table)

    ordered_tables = []
    visiting = set()
    visited = set()

    def visit(table):
        if table in visiting:
            raise sqlite3.DatabaseError("Safe account deletion cannot process cyclic foreign keys.")
        if table in visited:
            return
        visiting.add(table)
        for child_table in children_by_parent[table]:
            visit(child_table)
        visiting.remove(table)
        visited.add(table)
        ordered_tables.append(table)

    for table in table_names:
        visit(table)
    return rows_to_delete, primary_keys, ordered_tables


def _collect_upload_references(value, references, key=""):
    if isinstance(value, dict):
        for child_key, child_value in value.items():
            _collect_upload_references(child_value, references, str(child_key))
        return
    if isinstance(value, list):
        for child_value in value:
            _collect_upload_references(child_value, references, key)
        return
    if not isinstance(value, str):
        return

    if key == "storage_key" and re.fullmatch(
        r"vet_(?:profile_photo|registration_certificate)_[0-9a-f]{32}\.(?:jpg|jpeg|png|pdf)",
        value,
    ):
        references.add(f"instance/uploads/veterinarians/{value}")
        return

    path = value.replace("\\", "/")
    if path.startswith("/static/uploads/"):
        path = path.lstrip("/")
    elif path.startswith("/uploads/"):
        path = f"static{path}"
    elif path.startswith("uploads/"):
        path = f"static/{path}"
    if path.startswith("static/uploads/") or path.startswith("instance/uploads/veterinarians/"):
        parts = path.split("/")
        if all(part not in {"", ".", ".."} for part in parts) and ":" not in parts[0]:
            references.add("/".join(parts))


def _exclusive_upload_paths(conn, account_id, profile, rows_to_delete):
    references_to_remove = set()
    _collect_upload_references(profile, references_to_remove)

    deleted_pet_ids = rows_to_delete.get("pets", set())
    if deleted_pet_ids:
        for pet_id in deleted_pet_ids:
            row = conn.execute("SELECT image_path FROM pets WHERE id = ?", (pet_id,)).fetchone()
            if row:
                _collect_upload_references(row["image_path"], references_to_remove, "image_path")

    retained_references = set()
    other_users = conn.execute(
        "SELECT profile FROM users WHERE id != ?",
        (account_id,),
    ).fetchall()
    for row in other_users:
        try:
            other_profile = json.loads(row["profile"]) if row["profile"] else {}
        except (TypeError, ValueError):
            other_profile = {}
        _collect_upload_references(other_profile, retained_references)

    for row in conn.execute("SELECT id, image_path FROM pets").fetchall():
        if row["id"] not in deleted_pet_ids:
            _collect_upload_references(row["image_path"], retained_references, "image_path")

    project_root = os.path.realpath(current_app.config.get("ACCOUNT_DELETION_PROJECT_ROOT", current_app.root_path))
    roots = {
        "static/uploads": os.path.realpath(os.path.join(current_app.static_folder, "uploads")),
        "instance/uploads/veterinarians": os.path.realpath(
            os.path.join(current_app.instance_path, "uploads", "veterinarians")
        ),
    }
    owned_paths = []
    for relative_path in references_to_remove - retained_references:
        root_key = next(
            (key for key in roots if relative_path.startswith(key + "/")),
            None,
        )
        if not root_key:
            continue
        root = roots[root_key]
        suffix = relative_path[len(root_key) + 1:].split("/")
        candidate = os.path.realpath(os.path.join(root, *suffix))
        if (
            _is_path_within(candidate, root)
            and _is_path_within(candidate, project_root)
            and os.path.isfile(candidate)
            and not os.path.islink(candidate)
        ):
            owned_paths.append(candidate)
    return owned_paths


def _verified_deletion_backup():
    backup_root = current_app.config.get("ACCOUNT_DELETION_BACKUP_ROOT") or default_backup_root()
    project_root = current_app.config.get("ACCOUNT_DELETION_PROJECT_ROOT", current_app.root_path)
    result = create_backup(get_user_db_path(), project_root, backup_root)
    manifest = validate_backup(result["backup_dir"])
    if not result.get("complete") or manifest.get("complete") is not True:
        raise BackupError("The pre-deletion backup is incomplete.")
    return result["backup_dir"]


def _preserve_account_history(conn, account_id, role):
    if role.casefold() == "pet shelter":
        affected_requests = conn.execute(
            """
            SELECT ar.id, ar.adopter_id, p.name AS pet_name
            FROM adoption_requests AS ar
            JOIN pets AS p ON p.id = ar.pet_id
            WHERE p.shelter_id = ? AND ar.status IN ('Pending', 'Approved')
            """,
            (account_id,),
        ).fetchall()
        conn.execute(
            """
            UPDATE adoption_requests SET status = 'Cancelled'
            WHERE status IN ('Pending', 'Approved')
              AND pet_id IN (SELECT id FROM pets WHERE shelter_id = ?)
            """,
            (account_id,),
        )
        for request in affected_requests:
            create_adopter_notification(
                conn,
                request["adopter_id"],
                "adoption_cancelled",
                f"adoption:cancelled:shelter-removal:{request['id']}",
                "Adoption request cancelled",
                f"Your request for {request['pet_name']} was cancelled because the shelter account is no longer available.",
                request["id"],
            )
        conn.execute(
            """
            UPDATE pets
            SET shelter_id = NULL,
                status = CASE WHEN status = 'Available' THEN 'Unavailable' ELSE status END
            WHERE shelter_id = ?
            """,
            (account_id,),
        )
    elif role.casefold() == "veterinarian":
        affected_appointments = conn.execute(
            """
            SELECT id, adopter_id, appointment_date, appointment_time
            FROM appointments
            WHERE veterinarian_id = ? AND status = 'Scheduled'
            """,
            (account_id,),
        ).fetchall()
        conn.execute(
            """
            UPDATE appointments
            SET veterinarian_id = NULL,
                status = CASE WHEN status = 'Scheduled' THEN 'Cancelled' ELSE status END
            WHERE veterinarian_id = ?
            """,
            (account_id,),
        )
        conn.execute(
            "UPDATE medical_records SET veterinarian_id = NULL WHERE veterinarian_id = ?",
            (account_id,),
        )
        conn.execute(
            "UPDATE vaccination_records SET veterinarian_id = NULL WHERE veterinarian_id = ?",
            (account_id,),
        )
        for appointment in affected_appointments:
            create_adopter_notification(
                conn,
                appointment["adopter_id"],
                "appointment_cancelled",
                f"appointment:cancelled:veterinarian-removal:{appointment['id']}",
                "Appointment cancelled",
                "Your veterinary appointment was cancelled because the veterinarian account is no longer available.",
            )


def _delete_admin_account(account_id, expected_role):
    conn = get_db_connection()
    staged_files = []
    staging_directory = None
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT id, name, normalized_name, email, phone, selected_role, profile FROM users WHERE id = ?",
            (account_id,),
        ).fetchone()
        if not row or (row["selected_role"] or "").casefold() != expected_role.casefold():
            conn.rollback()
            return "missing", []

        profile = _profile_from_row(row)
        _preserve_account_history(conn, account_id, expected_role)
        rows_to_delete, primary_keys, ordered_tables = _account_deletion_rows(conn, account_id)
        upload_paths = _exclusive_upload_paths(conn, account_id, profile, rows_to_delete)
        conn.execute(_DELETED_LOGIN_IDENTIFIERS_SCHEMA)
        for identifier_type, value in _account_login_identifiers(row, profile):
            if _other_account_uses_identifier(conn, account_id, identifier_type, value):
                continue
            digest = _login_identifier_digest(identifier_type, value)
            if digest:
                conn.execute(
                    "INSERT OR IGNORE INTO deleted_login_identifiers "
                    "(identifier_type, identifier_digest) VALUES (?, ?)",
                    (identifier_type, digest),
                )
        staging_directory = os.path.join(
            current_app.instance_path,
            f".account-deletion-{uuid.uuid4().hex}",
        )
        os.makedirs(staging_directory)
        for file_path in upload_paths:
            staged_path = os.path.join(staging_directory, f"{len(staged_files)}-{os.path.basename(file_path)}")
            os.replace(file_path, staged_path)
            staged_files.append((staged_path, file_path))

        for table in ordered_tables:
            identifiers = rows_to_delete[table]
            quoted_table = _quote_identifier(table)
            quoted_pk = _quote_identifier(primary_keys[table])
            identifier_values = list(identifiers)
            for offset in range(0, len(identifier_values), 400):
                values = identifier_values[offset:offset + 400]
                if not values:
                    continue
                placeholders = ", ".join("?" for _ in values)
                conn.execute(
                    f"DELETE FROM {quoted_table} WHERE {quoted_pk} IN ({placeholders})",
                    values,
                )
        conn.commit()
    except (OSError, sqlite3.Error):
        conn.rollback()
        for staged_path, original_path in reversed(staged_files):
            try:
                os.replace(staged_path, original_path)
            except OSError:
                current_app.logger.exception("Unable to restore an upload after a failed account deletion")
        current_app.logger.exception("Unable to permanently delete an administrator-selected account")
        return "error", []
    finally:
        conn.close()

    failed_upload_removals = 0
    for staged_path, _ in staged_files:
        try:
            os.remove(staged_path)
        except OSError:
            failed_upload_removals += 1
            current_app.logger.exception("Unable to remove staged account upload after deletion")
    if staging_directory:
        try:
            os.rmdir(staging_directory)
        except OSError:
            current_app.logger.exception("Unable to clean up account deletion staging directory")
    return "deleted", failed_upload_removals


def _admin_delete_account_response(account_id, expected_role, endpoint):
    if not session.get("user") or not session.get("is_admin"):
        return redirect(url_for("auth.admin_login"))
    if not validate_csrf_token(request.form.get("csrf_token")):
        abort(400, description="Invalid CSRF token.")
    if account_id <= 0:
        abort(400)

    try:
        _verified_deletion_backup()
    except (BackupError, OSError, sqlite3.Error, ValueError):
        current_app.logger.exception("Unable to verify the required pre-deletion backup")
        flash("The account was not deleted because a verified safety backup could not be created.", "error")
        return redirect(url_for(endpoint))

    result, details = _delete_admin_account(account_id, expected_role)
    label = "shelter" if expected_role.casefold() == "pet shelter" else "veterinarian"
    if result == "deleted":
        if details:
            flash(
                f"The {label} account was deleted, but {details} associated upload(s) could not be removed.",
                "warning",
            )
        else:
            flash(f"The {label.capitalize()} account was permanently deleted.", "success")
    elif result == "missing":
        abort(404)
    else:
        flash(f"The {label} account could not be deleted safely. Please try again.", "error")
    return redirect(url_for(endpoint))


@auth_bp.route("/admin/shelters/<int:shelter_id>/delete", methods=["POST"])
def admin_delete_shelter(shelter_id):
    return _admin_delete_account_response(shelter_id, "Pet Shelter", "auth.admin_shelters")


@auth_bp.route("/admin/veterinarians/<int:veterinarian_id>/delete", methods=["POST"])
def admin_delete_veterinarian(veterinarian_id):
    return _admin_delete_account_response(veterinarian_id, "Veterinarian", "auth.admin_veterinarians")


@auth_bp.route("/admin/shelters", methods=["GET", "POST"])
def admin_shelters():
    user = session.get("user")
    if not user or not session.get("is_admin"):
        return redirect(url_for("auth.admin_login"))

    if request.method == "POST":
        if not validate_csrf_token(request.form.get("csrf_token")):
            abort(400, description="Invalid CSRF token.")
        shelter_id = request.form.get("shelter_id", type=int)
        target_status = request.form.get("verification_status", "")
        rejection_reason = request.form.get("rejection_reason", "").strip()
        if not shelter_id or target_status not in {"Approved", "Rejected"}:
            abort(400)
        if target_status == "Rejected" and not rejection_reason:
            flash("A rejection reason is required.", "error")
            return redirect(url_for("auth.admin_shelters"))

        review_updated = False
        conn = get_db_connection()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT profile FROM users WHERE id = ? AND lower(selected_role) = ?",
                (shelter_id, "pet shelter"),
            ).fetchone()
            if not row:
                conn.rollback()
                abort(404)
            profile = _profile_from_row(row)
            if not isinstance(profile, dict):
                profile = {}
            registration = profile.get("shelter_registration")
            if (
                not isinstance(registration, dict)
                or registration.get("registration_complete") is not True
                or not registration.get("submitted_at")
            ):
                conn.rollback()
                abort(404)
            if registration.get("verification_status") != "Pending":
                conn.rollback()
                flash("Only pending shelter registrations can be reviewed.", "warning")
                return redirect(url_for("auth.admin_shelters"))

            registration["verification_status"] = target_status
            registration["reviewed_at"] = datetime.now().isoformat(timespec="seconds")
            registration["reviewed_by"] = user.get("name", "Administrator")
            registration.pop("rejection_reason", None)
            if target_status == "Rejected":
                registration["rejection_reason"] = rejection_reason
            cursor = conn.execute(
                "UPDATE users SET profile = ? WHERE id = ? AND lower(selected_role) = ?",
                (json.dumps(profile), shelter_id, "pet shelter"),
            )
            if cursor.rowcount != 1:
                conn.rollback()
                abort(404)
            conn.commit()
            review_updated = True
        except sqlite3.Error:
            conn.rollback()
            current_app.logger.exception("Unable to review shelter registration")
            flash("The shelter registration could not be reviewed. Please try again.", "error")
        finally:
            conn.close()
        if review_updated:
            flash(f"Shelter registration marked {target_status.lower()}.", "success")
        return redirect(url_for("auth.admin_shelters"))

    shelters = []
    conn = get_db_connection()
    rows = conn.execute(
        "SELECT id, name, phone, email, selected_role, profile FROM users "
        "WHERE lower(selected_role) = ? ORDER BY name",
        ("pet shelter",),
    ).fetchall()
    conn.close()

    for row in rows:
        profile = {}
        if row["profile"]:
            try:
                profile = json.loads(row["profile"])
            except (TypeError, ValueError):
                profile = {}

        if not isinstance(profile, dict):
            profile = {}
        verification = profile.get("verification")
        if not isinstance(verification, dict):
            verification = {}
        registration = profile.get("shelter_registration")
        if not isinstance(registration, dict):
            registration = {}
        registration_complete = (
            registration.get("registration_complete") is True
            and bool(registration.get("submitted_at"))
        )
        verification_status = registration.get("verification_status")
        if not registration_complete:
            status = "Incomplete" if registration else "Legacy"
        elif isinstance(verification_status, str) and verification_status in {"Pending", "Approved", "Rejected"}:
            status = verification_status
        else:
            status = "Legacy"
        pet_counts = profile.get("pet_counts")
        if not isinstance(pet_counts, dict):
            pet_counts = {}
        pet_types = profile.get("pet_types")
        if not isinstance(pet_types, list):
            pet_types = []
        shelters.append({
            "id": row["id"],
            "name": profile.get("shelter_name") or profile.get("name") or row["name"] or "Not provided",
            "shelter_type": profile.get("shelter_type") or "Not provided",
            "organization_id": profile.get("organization_id") or "Not provided",
            "pets_housed": profile.get("pets_housed") or "Not provided",
            "pet_types": ", ".join(str(pet_type) for pet_type in pet_types) or "Not provided",
            "pet_counts": pet_counts,
            "contact_person": profile.get("contact_person") or profile.get("contact_name") or profile.get("name") or "Not provided",
            "address": profile.get("address") or "Not provided",
            "location": ", ".join(filter(None, [profile.get("city"), profile.get("state")])) or "Not provided",
            "pin_code": profile.get("pin_code") or "Not provided",
            "location_link": profile.get("location_link") or "",
            "phone": profile.get("mobile") or profile.get("phone") or row["phone"] or "Not provided",
            "email": profile.get("email") or row["email"] or "Not provided",
            "account_email_mobile": profile.get("account_email_mobile") or "Not provided",
            "registration_certificate": profile.get("registration_certificate") or verification.get("registration_certificate") or "",
            "representative_id": verification.get("representative_id") or "",
            "address_proof": verification.get("address_proof") or "",
            "shelter_photograph": verification.get("shelter_photograph") or "",
            "agreement_accuracy": verification.get("agreement_accuracy", False),
            "agreement_guidelines": verification.get("agreement_guidelines", False),
            "registration_complete": registration_complete,
            "verification_status": status,
            "reviewed_at": registration.get("reviewed_at") or "",
            "reviewed_by": registration.get("reviewed_by") or "",
            "rejection_reason": registration.get("rejection_reason") or "",
            "review_available": registration_complete and verification_status == "Pending",
        })

    return render_template(
        "admin_shelters.html",
        user=user,
        shelters=shelters,
        csrf_token=generate_csrf_token(),
    )


@auth_bp.route("/admin/veterinarians", methods=["GET", "POST"])
def admin_veterinarians():
    user = session.get("user")
    if not user or not session.get("is_admin"):
        return redirect(url_for("auth.admin_login"))

    if request.method == "POST":
        if not validate_csrf_token(request.form.get("csrf_token")):
            abort(400, description="Invalid CSRF token.")
        veterinarian_id = request.form.get("veterinarian_id", type=int)
        target_status = request.form.get("verification_status", "")
        if not veterinarian_id or target_status not in {"Verified", "Rejected"}:
            abort(400)
        rejection_reason = request.form.get("rejection_reason", "").strip()
        if target_status == "Rejected" and not rejection_reason:
            flash("A rejection reason is required.", "error")
            return redirect(url_for("auth.admin_veterinarians"))
        if len(rejection_reason) > 1000:
            flash("The rejection reason must be 1000 characters or fewer.", "error")
            return redirect(url_for("auth.admin_veterinarians"))
        review_updated = False
        conn = get_db_connection()
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT profile FROM users WHERE id = ? AND lower(selected_role) = ?",
                (veterinarian_id, "veterinarian"),
            ).fetchone()
            if not row:
                conn.rollback()
                abort(404)
            profile = _profile_from_row(row)
            if not isinstance(profile, dict):
                profile = {}
            registration = profile.get("veterinarian_registration")
            if not isinstance(registration, dict) or not registration.get("submitted_at"):
                conn.rollback()
                abort(404)
            if registration.get("verification_status") != "Pending":
                conn.rollback()
                flash("Only pending veterinarian registrations can be reviewed.", "warning")
                return redirect(url_for("auth.admin_veterinarians"))
            registration["verification_status"] = target_status
            registration["reviewed_at"] = datetime.now().isoformat(timespec="seconds")
            registration["reviewed_by"] = user.get("name", "Administrator")
            if target_status == "Rejected":
                registration["rejection_reason"] = rejection_reason
            else:
                registration.pop("rejection_reason", None)
            cursor = conn.execute(
                "UPDATE users SET profile = ? WHERE id = ? AND lower(selected_role) = ?",
                (json.dumps(profile), veterinarian_id, "veterinarian"),
            )
            if cursor.rowcount != 1:
                conn.rollback()
                abort(404)
            conn.commit()
            review_updated = True
        except sqlite3.Error:
            conn.rollback()
            current_app.logger.exception("Unable to review veterinarian registration")
            flash("The veterinarian registration could not be reviewed. Please try again.", "error")
        finally:
            conn.close()
        if review_updated:
            flash(f"Veterinarian registration marked {target_status.lower()}.", "success")
        return redirect(url_for("auth.admin_veterinarians"))

    veterinarians = []
    conn = get_db_connection()
    rows = conn.execute(
        "SELECT id, name, phone, email, selected_role, profile FROM users "
        "WHERE lower(selected_role) = ? ORDER BY name",
        ("veterinarian",),
    ).fetchall()
    conn.close()

    for row in rows:
        profile = {}
        if row["profile"]:
            try:
                profile = json.loads(row["profile"])
            except (TypeError, ValueError):
                profile = {}
        if not isinstance(profile, dict):
            profile = {}
        if _normalize_status_value(profile.get("account_status") or profile.get("status")) == "deactivated":
            continue
        registration = profile.get("veterinarian_registration")
        if not isinstance(registration, dict):
            registration = None
        if registration is None:
            status = "Legacy"
            registration = {}
        elif not registration.get("submitted_at"):
            status = "Incomplete"
        elif registration.get("verification_status") in {"Pending", "Verified", "Rejected"}:
            status = registration["verification_status"]
        else:
            status = "Legacy"
        qualification = registration.get("qualification_other") if registration.get("qualification") == "Other" else registration.get("qualification")
        specialization = registration.get("specialization_other") if registration.get("specialization") == "Other" else registration.get("specialization")
        files = registration.get("files")
        files = files if isinstance(files, dict) else {}
        certificate = files.get("registration_certificate")
        certificate = certificate if isinstance(certificate, dict) else {}
        contact_email = registration.get("email") or profile.get("email") or row["email"]
        clinic_address = ", ".join(filter(None, (
            registration.get("clinic_address"),
            registration.get("clinic_city"),
            registration.get("clinic_state"),
            registration.get("clinic_postal_code"),
        )))

        veterinarians.append({
            "id": row["id"],
            "name": registration.get("full_name") or profile.get("name") or row["name"] or "Not provided",
            "age": profile.get("age") or "Not provided",
            "gender": registration.get("gender") or profile.get("gender") or "Not provided",
            "qualification": qualification or profile.get("qualification") or "Not provided",
            "specialization": specialization or profile.get("specialization") or profile.get("speciality") or profile.get("specialized_in") or "Not provided",
            "experience": registration.get("years_experience") or profile.get("experience") or profile.get("years_of_experience") or "Not provided",
            "contact": profile.get("mobile") or profile.get("phone") or row["phone"] or "Not provided",
            "email": contact_email or "Not provided",
            "practice_type": registration.get("practice_type") or "Not provided",
            "clinic_name": registration.get("clinic_name") or "Not provided",
            "clinic_phone": registration.get("clinic_phone") or "Not provided",
            "clinic_address": clinic_address or registration.get("address") or profile.get("address") or "Not provided",
            "services": registration.get("services") if isinstance(registration.get("services"), list) else [],
            "submitted_at": registration.get("submitted_at") or "",
            "verification_status": status,
            "reviewed_at": registration.get("reviewed_at") or "",
            "reviewed_by": registration.get("reviewed_by") or "",
            "rejection_reason": registration.get("rejection_reason") or "",
            "registration_number": registration.get("council_registration_number") or profile.get("council_registration_number") or "Not provided",
            "certificate_filename": certificate.get("filename"),
            "review_available": bool(registration.get("submitted_at") and registration.get("verification_status") == "Pending"),
        })
    return render_template(
        "admin_veterinarians.html",
        user=user,
        veterinarians=veterinarians,
        csrf_token=generate_csrf_token(),
    )


def _profile_from_row(row):
    profile = {}
    if row["profile"]:
        try:
            profile = json.loads(row["profile"])
        except (TypeError, ValueError):
            profile = {}
    return profile


def _normalize_status_value(value):
    if not value:
        return ""
    cleaned = str(value).strip().lower().replace(" ", "_")
    if cleaned in {"fresh_registered", "fresh-registered", "new", "newly_registered"}:
        return "fresh_registered"
    if cleaned in {"deactivated", "inactive", "disabled"}:
        return "deactivated"
    if cleaned in {"active", "enabled", "verified", "approved"}:
        return "active"
    return cleaned


@auth_bp.route("/admin/analytics/users")
@auth_bp.route("/admin/analytics/users/<status>")
def admin_analytics_users(status="active"):
    user = session.get("user")
    if not user or not session.get("is_admin"):
        return redirect(url_for("auth.admin_login"))

    allowed_statuses = {
        "active": "ACTIVE",
        "fresh_registered": "FRESH REGISTERED",
        "fresh-registered": "FRESH REGISTERED",
        "deactivated": "DEACTIVATED",
    }
    status_key = status.lower().replace(" ", "_")
    status_key = "fresh_registered" if status_key in {"fresh_registered", "fresh-registered"} else status_key
    selected_status = allowed_statuses.get(status_key, "ACTIVE")

    conn = get_db_connection()
    rows = conn.execute(
        "SELECT id, name, selected_role, profile FROM users ORDER BY id"
    ).fetchall()
    conn.close()

    category_map = {
        "adopter": {"label": "ADOPTER", "items": []},
        "shelter": {"label": "SHELTER", "items": []},
        "veterinarian": {"label": "VETERINARIAN", "items": []},
    }

    counts = {"adopter": 0, "shelter": 0, "veterinarian": 0}
    all_items = {"adopter": [], "shelter": [], "veterinarian": []}
    active_users = []

    for row in rows:
        profile = _profile_from_row(row)
        if not isinstance(profile, dict):
            profile = {}
        role = (row["selected_role"] or "").strip().lower()
        if role == "adopter":
            category_key = "adopter"
            role_label = "Adopter"
            name = str(profile.get("name") or row["name"] or "Not provided").strip()
        elif role in {"pet shelter", "shelter", "pet_shelter"}:
            category_key = "shelter"
            role_label = "Shelter"
            name = str(profile.get("shelter_name") or profile.get("name") or row["name"] or "Not provided").strip()
        elif role == "veterinarian":
            category_key = "veterinarian"
            role_label = "Veterinarian"
            name = str(profile.get("name") or row["name"] or "Not provided").strip()
        else:
            continue

        verification = profile.get("verification")
        verification = verification if isinstance(verification, dict) else {}
        if status_key == "active":
            status_value = profile.get("account_status") or profile.get("status") or verification.get("status")
            account_status = _normalize_status_value(status_value or "active")
            include = account_status == "active"
        else:
            account_status = _normalize_status_value(
                profile.get("account_status") or profile.get("status") or verification.get("status") or "active"
            )
            if account_status == "":
                account_status = "active"
            if status_key == "fresh_registered":
                include = account_status == "fresh_registered" or (account_status == "active" and row["id"] >= max(1, len(rows) - 5))
            else:
                include = account_status == "deactivated"

        if include:
            all_items[category_key].append(name)
            counts[category_key] += 1
            if status_key == "active":
                fields = []
                location = ", ".join(filter(None, [
                    str(profile.get("city") or "").strip(),
                    str(profile.get("state") or "").strip(),
                ]))
                if category_key == "adopter":
                    if location:
                        fields.append({"label": "Location", "value": location})
                elif category_key == "shelter":
                    shelter_type = profile.get("shelter_type")
                    if shelter_type:
                        fields.append({"label": "Shelter type", "value": str(shelter_type)})
                    if location:
                        fields.append({"label": "Location", "value": location})
                    pets_housed = profile.get("pets_housed")
                    if pets_housed not in (None, ""):
                        fields.append({"label": "Pets housed", "value": str(pets_housed)})
                else:
                    registration = profile.get("veterinarian_registration")
                    registration = registration if isinstance(registration, dict) else {}
                    qualification = registration.get("qualification_other") if registration.get("qualification") == "Other" else registration.get("qualification")
                    specialization = registration.get("specialization_other") if registration.get("specialization") == "Other" else registration.get("specialization")
                    qualification = qualification or profile.get("qualification")
                    specialization = specialization or profile.get("specialization") or profile.get("speciality")
                    practice_type = registration.get("practice_type") or profile.get("practice_type")
                    clinic_name = registration.get("clinic_name") or profile.get("clinic_name")
                    for label, value in (
                        ("Qualification", qualification),
                        ("Specialization", specialization),
                        ("Practice", practice_type),
                        ("Clinic", clinic_name),
                        ("Location", location),
                    ):
                        if value not in (None, ""):
                            fields.append({"label": label, "value": str(value)})
                active_users.append({
                    "name": name,
                    "role": category_key,
                    "role_label": role_label,
                    "details": fields,
                })

    for key, data in category_map.items():
        data["items"] = all_items[key][:5]

    total = sum(counts.values())
    pie_gradient = ""
    if total:
        start = 0.0
        segments = []
        palette = ["#7cc8a1", "#7db9e8", "#dfeefb"]
        for idx, key in enumerate(["adopter", "shelter", "veterinarian"]):
            value = counts[key]
            if value <= 0:
                continue
            end = start + (value / total) * 100
            segments.append(f"{palette[idx]} {start:.2f}% {end:.2f}%")
            start = end
        pie_gradient = "conic-gradient(" + ", ".join(segments) + ")"
    else:
        pie_gradient = "conic-gradient(#e6eef8 0% 100%)"

    if status_key == "active":
        return render_template(
            "admin_active_users.html",
            user=user,
            counts=counts,
            active_users=active_users,
            pie_gradient=pie_gradient,
            total=total,
        )

    return render_template(
        "admin_analytics_users.html",
        user=user,
        status_key=status_key,
        selected_status=selected_status,
        category_map=category_map,
        counts=counts,
        pie_gradient=pie_gradient,
        total=total,
    )


def _veterinarian_upload_path(registration, document_type):
    files = registration.get("files")
    upload = files.get(document_type) if isinstance(files, dict) else None
    storage_key = upload.get("storage_key") if isinstance(upload, dict) else None
    if not isinstance(storage_key, str):
        abort(404)
    filename = os.path.basename(storage_key)
    if filename != storage_key or not re.fullmatch(
        rf"vet_{re.escape(document_type)}_[0-9a-f]{{32}}\.(?:jpg|jpeg|png|pdf)",
        filename,
    ):
        abort(404)
    base_directory = os.path.realpath(os.path.join(current_app.instance_path, "uploads", "veterinarians"))
    full_path = os.path.realpath(os.path.join(base_directory, filename))
    if os.path.commonpath((base_directory, full_path)) != base_directory or not os.path.isfile(full_path):
        abort(404)
    return full_path, upload.get("filename") or filename


@auth_bp.route("/admin/veterinarians/<int:veterinarian_id>/certificate")
def admin_veterinarian_certificate(veterinarian_id):
    if not session.get("user") or not session.get("is_admin"):
        return redirect(url_for("auth.admin_login"))
    conn = get_db_connection()
    try:
        row = conn.execute(
            "SELECT profile FROM users WHERE id = ? AND lower(selected_role) = ?",
            (veterinarian_id, "veterinarian"),
        ).fetchone()
    finally:
        conn.close()
    if not row:
        abort(404)
    profile = _profile_from_row(row)
    registration = profile.get("veterinarian_registration")
    if not isinstance(registration, dict):
        abort(404)
    file_path, download_name = _veterinarian_upload_path(registration, "registration_certificate")
    mime_type = "application/pdf" if file_path.lower().endswith(".pdf") else "application/octet-stream"
    return send_file(file_path, mimetype=mime_type, as_attachment=True, download_name=download_name)


@auth_bp.route("/role-choice")
def role_choice():
    user = session.get("user")
    if not user:
        return redirect(url_for("auth.login"))

    session["role_selection_required"] = True
    return render_template("dashboard.html", user=user, profile=session.get("profile"))


def _veterinarian_license_in_use(conn, registration_number, veterinarian_id):
    normalized_number = registration_number.strip().casefold()
    rows = conn.execute(
        "SELECT id, profile FROM users WHERE lower(selected_role) = ? AND id != ?",
        ("veterinarian", veterinarian_id),
    ).fetchall()
    for row in rows:
        other_profile = _profile_from_row(row)
        other_registration = other_profile.get("veterinarian_registration")
        if not isinstance(other_registration, dict):
            other_registration = {}
        other_number = (
            other_registration.get("council_registration_number")
            or other_profile.get("council_registration_number")
            or other_profile.get("license_number")
            or ""
        )
        if str(other_number).strip().casefold() == normalized_number:
            return True
    return False


def _persist_veterinarian_registration(veterinarian_id, profile, registration, personal=None, password_hash=None):
    updated_profile = dict(profile)
    updated_profile["veterinarian_registration"] = registration
    if personal:
        dob = personal["dob"]
        birth_date = _valid_registration_date(dob, datetime.now().date())
        today = datetime.now().date()
        updated_profile.update({
            "name": personal["name"],
            "gender": personal["gender"],
            "dob": dob,
            "age": max(0, today.year - birth_date.year - ((today.month, today.day) < (birth_date.month, birth_date.day))),
            "email": personal["email"],
            "mobile": personal["mobile"],
        })
        for field in ("address", "city", "state", "pin_code"):
            if field in personal:
                updated_profile[field] = personal[field]

    for field in ("address", "city", "state", "pin_code"):
        if field in registration:
            updated_profile[field] = registration[field]

    specialization = registration.get("specialization")
    if specialization == "Other":
        specialization = registration.get("specialization_other")
    if specialization:
        updated_profile["specialization"] = specialization
    if registration.get("years_experience") != "":
        updated_profile["years_of_experience"] = registration["years_experience"]
    if registration.get("qualification"):
        updated_profile["qualification"] = (
            registration.get("qualification_other")
            if registration["qualification"] == "Other"
            else registration["qualification"]
        )
    updated_profile["professional_designation"] = registration.get("professional_designation", "")
    updated_profile["council_registration_number"] = registration.get("council_registration_number", "")
    updated_profile["issuing_council"] = registration.get("issuing_council", "")
    updated_profile["practice_type"] = registration.get("practice_type", "")
    updated_profile["clinic_name"] = registration.get("clinic_name", "")
    updated_profile["clinic_phone"] = registration.get("clinic_phone", "")
    updated_profile["clinic_location"] = registration.get("clinic_address", "")
    updated_profile["clinic_address"] = registration.get("clinic_address", "")
    updated_profile["clinic_city"] = registration.get("clinic_city", "")
    updated_profile["clinic_state"] = registration.get("clinic_state", "")
    updated_profile["clinic_postal_code"] = registration.get("clinic_postal_code", "")
    updated_profile["services"] = registration.get("services", [])
    updated_profile["animals_treated"] = registration.get("animals_treated", [])
    updated_profile["availability"] = {
        "working_days": registration.get("working_days", []),
        "start_time": registration.get("availability_start", ""),
        "end_time": registration.get("availability_end", ""),
    }
    updated_profile["consultation_modes"] = registration.get("consultation_modes", [])
    updated_profile["consultation_fee"] = registration.get("consultation_fee", "")
    updated_profile.setdefault("selected_role", "Veterinarian")

    full_name = personal["name"] if personal else registration.get("full_name") or updated_profile.get("name", "")
    email = personal["email"] if personal else updated_profile.get("email", "")
    mobile = personal["mobile"] if personal else updated_profile.get("mobile") or updated_profile.get("phone", "")
    conn = get_db_connection()
    try:
        cursor = conn.execute(
            """
            UPDATE users
            SET name = ?, normalized_name = ?, email = ?, phone = ?, password_hash = ?, profile = ?
            WHERE id = ? AND lower(selected_role) = ?
            """,
            (
                full_name,
                full_name.strip().lower(),
                email,
                mobile,
                password_hash,
                json.dumps(updated_profile),
                veterinarian_id,
                "veterinarian",
            ),
        )
        if cursor.rowcount != 1:
            conn.rollback()
            abort(404)
        conn.commit()
    except sqlite3.Error:
        conn.rollback()
        current_app.logger.exception("Unable to save veterinarian registration")
        raise
    finally:
        conn.close()
    return updated_profile


@auth_bp.route("/veterinarian-registration", methods=["GET", "POST"])
def veterinarian_registration():
    denied = require_session_role("Veterinarian", allow_registration=True)
    if denied:
        return denied
    veterinarian = get_current_db_user()
    if not veterinarian:
        abort(403)
    conn = get_db_connection()
    try:
        account = conn.execute(
            "SELECT id, name, email, phone, password_hash, selected_role, profile FROM users WHERE id = ? AND lower(selected_role) = ?",
            (veterinarian["id"], "veterinarian"),
        ).fetchone()
    finally:
        conn.close()
    if not account:
        abort(404)

    profile = _profile_from_row(account)
    registration = profile.get("veterinarian_registration")
    if not isinstance(registration, dict):
        registration = {}
    registration = _veterinarian_registration_values(profile, account)
    if registration.get("submitted_at") and request.method == "GET" and request.args.get("edit") != "1":
        flash(f"Your veterinarian registration is {registration.get('verification_status', 'Pending').lower()}.", "info")
        return redirect(url_for("auth.veterinarian_dashboard"))

    try:
        step = int(request.args.get("step", request.form.get("current_step", 1)))
    except (TypeError, ValueError):
        step = 1
    step = max(1, min(5, step))
    completed_step = max(0, min(4, int(registration.get("last_completed_step", 0) or 0)))
    step = min(step, max(1, completed_step + 1))
    errors = []
    personal = None
    password_hash = account["password_hash"]
    submitted_email = account["email"] or profile.get("email", "")
    submitted_mobile = account["phone"] or profile.get("mobile", "")

    if request.method == "POST":
        if not validate_csrf_token(request.form.get("csrf_token")):
            abort(400, description="Invalid CSRF token.")
        direction = request.form.get("direction", "next")
        if direction not in {"next", "back", "submit"}:
            abort(400)

        if step == 1:
            registration["full_name"] = request.form.get("name", "").strip()
            registration["gender"] = request.form.get("gender", "").strip()
            registration["dob"] = request.form.get("dob", "").strip()
            submitted_email = (account["email"] or request.form.get("email", "")).strip()
            submitted_mobile = (account["phone"] or request.form.get("mobile", "")).strip()
            if account["email"] and request.form.get("email", account["email"]).strip().casefold() != account["email"].casefold():
                errors.append("Email address is a protected account identifier and cannot be changed here.")
            if account["phone"] and request.form.get("mobile", account["phone"]).strip() != account["phone"]:
                errors.append("Mobile number is a protected account identifier and cannot be changed here.")
            uploaded, upload_error = _veterinarian_profile_upload(request.files.get("profile_photo"), "profile_photo")
            if upload_error:
                errors.append(upload_error)
            elif uploaded:
                registration["files"]["profile_photo"] = uploaded
            if direction != "back":
                errors.extend(_validate_veterinarian_registration_step(1, registration, account, submitted_email, submitted_mobile))
                if not errors:
                    identity_conn = get_db_connection()
                    try:
                        if identity_conn.execute(
                            "SELECT 1 FROM users WHERE normalized_name = ? AND id != ?",
                            (registration["full_name"].strip().lower(), veterinarian["id"]),
                        ).fetchone():
                            errors.append("That full name is already used by another account.")
                        if submitted_email and identity_conn.execute(
                            "SELECT 1 FROM users WHERE lower(email) = lower(?) AND id != ?",
                            (submitted_email, veterinarian["id"]),
                        ).fetchone():
                            errors.append("That email address is already used by another account.")
                        if submitted_mobile and identity_conn.execute(
                            "SELECT 1 FROM users WHERE phone = ? AND id != ?",
                            (submitted_mobile, veterinarian["id"]),
                        ).fetchone():
                            errors.append("That mobile number is already used by another account.")
                    finally:
                        identity_conn.close()
                if not account["password_hash"]:
                    password = request.form.get("password", "")
                    confirm_password = request.form.get("confirm_password", "")
                    if len(password) < 8:
                        errors.append("Set a password of at least 8 characters.")
                    if password != confirm_password:
                        errors.append("Passwords do not match.")
                    if password and password == confirm_password and len(password) >= 8:
                        password_hash = generate_password_hash(password)
            if not errors:
                personal = {
                    "name": registration["full_name"],
                    "gender": registration["gender"],
                    "dob": registration["dob"],
                    "email": submitted_email,
                    "mobile": submitted_mobile,
                }

        elif step == 2:
            previous_registration = profile.get("veterinarian_registration")
            protected_credentials = bool(
                isinstance(previous_registration, dict)
                and previous_registration.get("submitted_at")
                and previous_registration.get("verification_status") == "Verified"
            )
            reviewed_fields = {
                "qualification", "qualification_other", "specialization", "specialization_other",
                "graduation_year", "professional_designation", "council_registration_number",
                "issuing_council",
            }
            for field in (
                "qualification", "qualification_other", "specialization", "specialization_other",
                "years_experience", "graduation_year", "professional_designation",
                "council_registration_number", "issuing_council",
            ):
                submitted_value = request.form.get(field, "").strip()
                if protected_credentials and field in reviewed_fields:
                    previous_value = str(previous_registration.get(field) or "")
                    if field in request.form and submitted_value != previous_value:
                        errors.append("Verified professional credentials cannot be changed here.")
                    registration[field] = previous_value
                else:
                    registration[field] = submitted_value
            registration["declaration_accuracy"] = request.form.get("declaration_accuracy") == "on"
            certificate_upload = request.files.get("registration_certificate")
            if protected_credentials and certificate_upload and certificate_upload.filename:
                errors.append("The verified registration certificate cannot be replaced here.")
            else:
                uploaded, upload_error = _veterinarian_profile_upload(
                    certificate_upload,
                    "registration_certificate",
                )
                if upload_error:
                    errors.append(upload_error)
                elif uploaded:
                    registration["files"]["registration_certificate"] = uploaded
            if direction != "back":
                errors.extend(_validate_veterinarian_registration_step(2, registration, account))

        elif step == 3:
            for field in (
                "practice_type", "clinic_name", "clinic_phone", "clinic_address",
                "clinic_city", "clinic_state", "clinic_postal_code",
                "address", "city", "state", "pin_code",
            ):
                registration[field] = request.form.get(field, "").strip()
            if direction != "back":
                errors.extend(_validate_veterinarian_registration_step(3, registration, account))

        elif step == 4:
            registration["services"] = request.form.getlist("services")
            registration["service_other"] = request.form.get("service_other", "").strip()
            registration["animals_treated"] = request.form.getlist("animals_treated")
            registration["working_days"] = request.form.getlist("working_days")
            registration["availability_start"] = request.form.get("availability_start", "").strip()
            registration["availability_end"] = request.form.get("availability_end", "").strip()
            registration["consultation_modes"] = request.form.getlist("consultation_modes")
            registration["consultation_fee"] = request.form.get("consultation_fee", "").strip()
            registration["availability_note"] = request.form.get("availability_note", "").strip()
            if direction != "back":
                errors.extend(_validate_veterinarian_registration_step(4, registration, account))

        if direction == "submit":
            if step != 5:
                abort(400)
            if request.form.get("confirm_accuracy") != "on":
                errors.append("Confirm that all submitted information is accurate.")
            for validation_step in range(1, 5):
                errors.extend(_validate_veterinarian_registration_step(
                    validation_step,
                    registration,
                    account,
                    submitted_email,
                    submitted_mobile,
                ))
            if not account["password_hash"] and not password_hash:
                errors.append("Set a password in Personal Information before submitting.")
            registration_number = registration.get("council_registration_number", "").strip()
            check_conn = get_db_connection()
            try:
                if registration_number and _veterinarian_license_in_use(check_conn, registration_number, veterinarian["id"]):
                    errors.append("That veterinary council registration number is already registered.")
            finally:
                check_conn.close()

        if not errors:
            if direction == "next":
                registration["last_completed_step"] = max(completed_step, step)
            if direction == "submit":
                previous = profile.get("veterinarian_registration")
                previous = previous if isinstance(previous, dict) else {}
                status = previous.get("verification_status")
                if not previous.get("submitted_at"):
                    status = "Pending"
                registration["verification_status"] = status
                registration["submitted_at"] = datetime.now().isoformat(timespec="seconds")
                registration["last_completed_step"] = 5
                registration["final_accuracy"] = True
            try:
                updated_profile = _persist_veterinarian_registration(
                    veterinarian["id"],
                    profile,
                    registration,
                    personal=personal,
                    password_hash=password_hash,
                )
            except sqlite3.Error:
                errors.append("Your veterinarian registration could not be saved. Please try again.")
            else:
                if personal:
                    session_user = dict(session.get("user") or {})
                    session_user["name"] = personal["name"]
                    session["user"] = session_user
                session["profile"] = updated_profile
                if direction == "back":
                    step = max(1, step - 1)
                elif direction == "next":
                    step = min(5, step + 1)
                else:
                    flash(f"Veterinarian registration submitted. Verification status: {registration['verification_status']}.", "success")
                    return redirect(url_for("auth.veterinarian_dashboard"))
                return redirect(url_for("auth.veterinarian_registration", step=step))

    values = {
        **registration,
        "name": registration.get("full_name") or account["name"] or "",
        "email": submitted_email,
        "mobile": submitted_mobile,
        "gender": registration.get("gender") or profile.get("gender") or "",
        "dob": registration.get("dob") or profile.get("dob") or "",
        "address": registration.get("address") or profile.get("address") or "",
        "city": registration.get("city") or profile.get("city") or "",
        "state": registration.get("state") or profile.get("state") or "",
        "pin_code": registration.get("pin_code") or profile.get("pin_code") or "",
    }
    return render_template(
        "veterinarian_registration.html",
        user={"name": account["name"]},
        registration=values,
        step=step,
        errors=errors,
        has_password=bool(account["password_hash"] or password_hash),
        csrf_token=generate_csrf_token(),
        pet_types=VET_ANIMALS,
        qualifications=VET_QUALIFICATIONS,
        specializations=VET_SPECIALIZATIONS,
        services=VET_SERVICES,
        consultation_modes=VET_CONSULTATION_MODES,
        working_days=VET_WORKING_DAYS,
        practice_types=VET_PRACTICE_TYPES,
        today=datetime.now().date().isoformat(),
        current_year=datetime.now().year,
    )


@auth_bp.route("/create-profile", methods=["GET", "POST"])
def create_profile():
    user = session.get("user")
    if not user:
        return redirect(url_for("auth.login"))

    db_user = get_current_db_user()
    if db_user and (db_user.get("selected_role") or "").casefold() == "veterinarian":
        return redirect(url_for("auth.veterinarian_registration", step=1))

    profile = session.get("profile", {}) or {}
    if request.method == "POST":
        name = request.form.get("name", profile.get("name", user.get("name") if user else "")).strip()
        gender = request.form.get("gender", profile.get("gender", ""))
        dob = request.form.get("dob", profile.get("dob", ""))
        age = request.form.get("age", profile.get("age", ""))
        email = request.form.get("email", profile.get("email", "")).strip()
        mobile = request.form.get("mobile", profile.get("mobile", "")).strip()
        password = request.form.get("password", "")
        confirm = request.form.get("confirm_password", "")

        if password != confirm:
            flash("Passwords do not match.", "error")
            return render_template(
                "create_profile.html",
                name=name,
                gender=gender,
                dob=dob,
                age=age,
                email=email,
                mobile=mobile,
            )

        if not profile.get("password_hash") and not password:
            flash("Please set a password so you can login directly next time.", "error")
            return render_template(
                "create_profile.html",
                name=name,
                gender=gender,
                dob=dob,
                age=age,
                email=email,
                mobile=mobile,
            )

        if password:
            profile["password_hash"] = generate_password_hash(password)

        profile.update({
            "name": name,
            "gender": gender,
            "dob": dob,
            "age": age,
            "email": email,
            "mobile": mobile,
        })
        session["profile"] = profile
        persist_profile()
        # proceed to address details after personal info
        return redirect(url_for("auth.address_details"))

    return render_template(
        "create_profile.html",
        name=profile.get("name", user.get("name") if user else ""),
        gender=profile.get("gender", ""),
        dob=profile.get("dob", ""),
        age=profile.get("age", ""),
        email=profile.get("email", ""),
        mobile=profile.get("mobile", ""),
    )



@auth_bp.route("/address-details", methods=["GET", "POST"])
def address_details():
    user = session.get("user")
    if not user:
        return redirect(url_for("auth.login"))

    profile = session.get("profile", {}) or {}

    if request.method == "POST":
        address = request.form.get("address", "").strip()
        city = request.form.get("city", "").strip()
        state = request.form.get("state", "").strip()
        pin_code = request.form.get("pin_code", "").strip()

        profile.update({
            "address": address,
            "city": city,
            "state": state,
            "pin_code": pin_code,
        })
        session["profile"] = profile
        persist_profile()
        db_user = get_current_db_user()
        if db_user and (db_user.get("selected_role") or "").casefold() == "veterinarian":
            return redirect(url_for("auth.veterinarian_dashboard"))
        return redirect(url_for("auth.adoption_info"))

    return render_template(
        "address_details.html",
        address=profile.get("address", ""),
        city=profile.get("city", ""),
        state=profile.get("state", ""),
        pin_code=profile.get("pin_code", ""),
    )



@auth_bp.route("/adoption-info", methods=["GET", "POST"])
def adoption_info():
    user = session.get("user")
    if not user:
        return redirect(url_for("auth.login"))
    db_user = get_current_db_user()
    if db_user and (db_user.get("selected_role") or "").casefold() == "veterinarian":
        return redirect(url_for("auth.veterinarian_dashboard"))

    profile = session.get("profile", {})

    pet_types = PREFERRED_PET_TYPES

    if request.method == "POST":
        pet_type = request.form.get("pet_type", "")
        if pet_type not in {pet["name"] for pet in pet_types}:
            return redirect(url_for("auth.adoption_info"))
        preferred_breed = request.form.get("preferred_breed", "").strip()
        preferred_age = request.form.get("preferred_age", "").strip()
        preferred_gender = request.form.get("preferred_gender", "").strip()

        profile.setdefault("adoption_preferences", {})
        profile["adoption_preferences"].update({
            "pet_type": pet_type,
            "preferred_breed": preferred_breed,
            "preferred_age": preferred_age,
            "preferred_gender": preferred_gender,
        })
        session["profile"] = profile
        persist_profile()
        # next step: lifestyle & compatibility
        return redirect(url_for("auth.lifestyle_info"))

    return render_template(
        "adoption_info.html",
        pet_types=pet_types,
        pref=profile.get("adoption_preferences", {}),
    )



@auth_bp.route("/lifestyle-info", methods=["GET", "POST"])
def lifestyle_info():
    user = session.get("user")
    if not user:
        return redirect(url_for("auth.login"))

    profile = session.get("profile", {})
    pref = profile.get("lifestyle", {})

    if request.method == "POST":
        residence_type = request.form.get("residence_type", "")
        ownership = request.form.get("ownership", "")
        has_yard = request.form.get("has_yard", "")
        family_members = request.form.get("family_members", "")
        has_children = request.form.get("has_children", "")
        other_pets = request.form.get("other_pets", "")
        time_available = request.form.get("time_available", "")
        activity_level = request.form.get("activity_level", "")
        experience = request.form.get("experience", "")
        preferred_gender = request.form.get("preferred_gender", "")

        profile.setdefault("lifestyle", {})
        profile["lifestyle"].update({
            "residence_type": residence_type,
            "ownership": ownership,
            "has_yard": has_yard,
            "family_members": family_members,
            "has_children": has_children,
            "other_pets": other_pets,
            "time_available": time_available,
            "activity_level": activity_level,
            "experience": experience,
            "preferred_gender": preferred_gender,
        })
        session["profile"] = profile
        persist_profile()
        # proceed to verification after lifestyle info
        return redirect(url_for("auth.verification"))

    return render_template("lifestyle_info.html", pref=pref)



@auth_bp.route("/adoption-guidelines", methods=["GET", "POST"])
def adoption_guidelines():
    user = session.get("user")
    if not user:
        return redirect(url_for("auth.login"))

    profile = session.get("profile", {})
    verification = profile.setdefault("verification", {})
    agreed = verification.get("agreed", False)

    if request.method == "POST":
        if request.form.get("guidelines") == "on":
            verification["agreed"] = True
            session["profile"] = profile
            persist_profile()
            return redirect(url_for("auth.verification"))
        flash("Please agree to the adoption guidelines to continue.", "error")

    return render_template("adoption_guidelines.html", agreed=agreed)


@auth_bp.route("/verification", methods=["GET", "POST"])
def verification():
    user = session.get("user")
    if not user:
        return redirect(url_for("auth.login"))

    profile = session.get("profile", {})

    if request.method == "POST":
        # handle file uploads
        upload_dir = os.path.join(current_app.root_path, 'static', 'uploads')
        os.makedirs(upload_dir, exist_ok=True)

        saved = {}
        for field in ("profile_photo", "id_proof", "address_proof"):
            f = request.files.get(field)
            if f and getattr(f, 'filename', None):
                filename = secure_filename(f.filename)
                dest = os.path.join(upload_dir, filename)
                f.save(dest)
                saved[field] = url_for('static', filename='uploads/' + filename)

        agreed = True if request.form.get('guidelines') == 'on' else False
        if not agreed:
            flash("You must agree to the adoption guidelines before proceeding.", "error")
            return render_template("verification.html", files=saved, agreed=agreed)

        profile.setdefault('verification', {})
        profile['verification'].update({
            'files': saved,
            'agreed': agreed,
        })
        session['profile'] = profile
        persist_profile()
        role = session.get('selected_role')
        if role:
            return redirect_for_role(role)
        return redirect(url_for('auth.select_companion'))

    return render_template('verification.html', files=profile.get('verification', {}).get('files', {}), agreed=profile.get('verification', {}).get('agreed', False))



@auth_bp.route("/my-pet-hub", methods=["GET", "POST"])
@auth_bp.route("/adopter-dashboard", methods=["GET", "POST"])
def my_pet_hub():
    user = session.get("user")
    if not user:
        return redirect(url_for("auth.login"))

    profile = session.get("profile", {})
    pet_types = PREFERRED_PET_TYPES

    if request.method == "POST":
        pet_type = request.form.get("pet_type", "")
        valid_pet_types = {pet["name"] for pet in pet_types}
        if pet_type in valid_pet_types:
            profile.setdefault("adoption_preferences", {})["pet_type"] = pet_type
            session["profile"] = profile
            persist_profile()
            flash("Your preferred pet has been updated.", "success")
        return redirect(url_for("auth.my_pet_hub"))

    adopted_pet_type = profile.get("adoption_preferences", {}).get("pet_type", "") or "dog"

    return render_template(
        "my_pet_hub.html",
        user=user,
        adopted_pet_type=adopted_pet_type,
        pet_types=pet_types,
    )


def _render_hub_action_page(user, title, subtitle, description, icon):
    return render_template(
        "hub_action_page.html",
        user=user,
        page_title=title,
        page_subtitle=subtitle,
        page_description=description,
        page_icon=icon,
    )


@auth_bp.route("/find-pet")
def find_pet():
    user = session.get("user")
    if not user:
        return redirect(url_for("auth.login"))

    profile = session.get("profile", {}) or {}
    preferences = profile.get("adoption_preferences", {})
    saved_pet_type = preferences.get("pet_type", "") if isinstance(preferences, dict) else ""
    valid_pet_types = {pet_type["name"] for pet_type in PREFERRED_PET_TYPES}

    # A saved profile preference takes precedence. New adopters can select a
    # category from this page until they save a preference on their dashboard.
    selected_pet_type = (
        saved_pet_type
        if isinstance(saved_pet_type, str) and saved_pet_type in valid_pet_types
        else ""
    )
    if not selected_pet_type:
        requested_pet_type = request.args.get("pet_type", "").strip().lower()
        if requested_pet_type in valid_pet_types:
            selected_pet_type = requested_pet_type

    selected_pet_label = next(
        (pet_type["label"] for pet_type in PREFERRED_PET_TYPES if pet_type["name"] == selected_pet_type),
        "",
    )
    pet_listings = []
    has_available_pets = False
    db_user = get_current_db_user()
    adopter_id = (
        db_user["id"]
        if db_user and (db_user.get("selected_role") or "").casefold() == "adopter"
        else None
    )
    if selected_pet_type:
        conn = get_db_connection()
        listing_rows = conn.execute(
            """
            SELECT p.*,
                   ar.id AS request_id,
                   ar.status AS request_status
            FROM pets AS p
            LEFT JOIN adoption_requests AS ar
              ON ar.id = (
                  SELECT MAX(latest.id)
                  FROM adoption_requests AS latest
                  WHERE latest.pet_id = p.id AND latest.adopter_id = ?
              )
            WHERE p.pet_type = ? AND p.status = 'Available'
            ORDER BY p.id DESC
            """,
            (adopter_id if adopter_id is not None else -1, selected_pet_type),
        ).fetchall()
        conn.close()
        pet_listings = [dict(row) for row in listing_rows]
        for pet in pet_listings:
            pet["image_exists"] = os.path.isfile(
                os.path.join(current_app.static_folder, pet["image_path"])
            )
        has_available_pets = bool(pet_listings)
    else:
        conn = get_db_connection()
        has_available_pets = conn.execute(
            "SELECT 1 FROM pets WHERE status = 'Available' LIMIT 1"
        ).fetchone() is not None
        conn.close()

    return render_template(
        "find_pet.html",
        user=user,
        pet_types=PREFERRED_PET_TYPES,
        selected_pet_type=selected_pet_type,
        selected_pet_label=selected_pet_label,
        pet_listings=pet_listings,
        has_available_pets=has_available_pets,
        is_adopter=adopter_id is not None,
        csrf_token=generate_csrf_token(),
    )


@auth_bp.route("/adoption-requests")
def adoption_requests():
    user = session.get("user")
    if not user:
        return redirect(url_for("auth.login"))
    denied = require_session_role("Adopter")
    if denied:
        return denied
    adopter = get_current_db_user()
    if not adopter:
        from flask import abort
        abort(403)

    conn = get_db_connection()
    rows = conn.execute(
        """
        SELECT ar.id, ar.requested_at, ar.status,
               p.name AS pet_name, p.pet_type, p.image_path
        FROM adoption_requests AS ar
        JOIN pets AS p ON p.id = ar.pet_id
        WHERE ar.adopter_id = ?
        ORDER BY ar.id DESC
        """,
        (adopter["id"],),
    ).fetchall()
    conn.close()

    adopter_requests = []
    for row in rows:
        item = dict(row)
        item["image_exists"] = os.path.isfile(
            os.path.join(current_app.static_folder, item["image_path"])
        )
        adopter_requests.append(item)

    adoption_success_message = session.pop("adoption_request_success_message", None)

    return render_template(
        "adoption_requests.html",
        user=user,
        requests=adopter_requests,
        csrf_token=generate_csrf_token(),
        adoption_success_message=adoption_success_message,
    )


@auth_bp.route("/my-pets")
def my_pets():
    user = session.get("user")
    if not user:
        return redirect(url_for("auth.login"))
    denied = require_session_role("Adopter")
    if denied:
        return denied
    adopter = get_current_db_user()
    if not adopter:
        abort(403)

    conn = get_db_connection()
    try:
        rows = conn.execute(
            """
            SELECT ar.id AS adoption_request_id, p.id, p.name, p.pet_type,
                   p.description, p.image_path, p.status
            FROM adoption_requests AS ar
            JOIN pets AS p ON p.id = ar.pet_id
            WHERE ar.adopter_id = ? AND ar.status = 'Completed'
            ORDER BY ar.id DESC
            """,
            (adopter["id"],),
        ).fetchall()
    finally:
        conn.close()

    pets = [dict(row) for row in rows]
    for pet in pets:
        pet["image_exists"] = os.path.isfile(
            os.path.join(current_app.static_folder, pet["image_path"])
        )

    return render_template(
        "hub_action_page.html",
        user=user,
        page_title="My Pets",
        page_subtitle="View your completed adoptions.",
        page_description="Pets appear here after their adoption has been finalized.",
        page_icon="🏠",
        pets=pets,
    )


@auth_bp.route("/pet-health")
def pet_health():
    user = session.get("user")
    if not user:
        return redirect(url_for("auth.login"))
    denied = require_session_role("Adopter")
    if denied:
        return denied
    adopter = get_current_db_user()
    if not adopter:
        abort(403)

    conn = get_db_connection()
    try:
        pets = conn.execute(
            """
            SELECT DISTINCT p.id, p.name, p.pet_type
            FROM pets AS p
            WHERE EXISTS (
                SELECT 1 FROM adoption_requests AS ar
                WHERE ar.pet_id = p.id AND ar.adopter_id = ? AND ar.status = 'Completed'
            )
            ORDER BY p.name, p.id
            """,
            (adopter["id"],),
        ).fetchall()
        rows = conn.execute(
            """
            SELECT vr.id, vr.pet_id, vr.vaccine_name, vr.vaccination_date,
                   vr.next_due_date, COALESCE(u.name, 'Former veterinarian') AS veterinarian_name
            FROM vaccination_records AS vr
            LEFT JOIN users AS u ON u.id = vr.veterinarian_id
            WHERE EXISTS (
                SELECT 1 FROM adoption_requests AS ar
                WHERE ar.pet_id = vr.pet_id AND ar.adopter_id = ? AND ar.status = 'Completed'
            )
            ORDER BY vr.vaccination_date DESC, vr.id DESC
            """,
            (adopter["id"],),
        ).fetchall()
    finally:
        conn.close()

    vaccinations_by_pet = {}
    for row in rows:
        vaccinations_by_pet.setdefault(row["pet_id"], []).append(dict(row))
    return render_template(
        "adopter_pet_health.html",
        user=user,
        pets=[dict(pet) for pet in pets],
        vaccinations_by_pet=vaccinations_by_pet,
    )


@auth_bp.route("/appointments/availability")
def appointment_availability():
    if not session.get("user"):
        return jsonify({"slots": [], "message": "Please sign in as an adopter to view appointment availability."}), 401
    denied = require_session_role("Adopter")
    if denied:
        return jsonify({"slots": [], "message": "Only adopters can view appointment availability."}), 403
    adopter = get_current_db_user()
    if not adopter:
        return jsonify({"slots": [], "message": "Your adopter account could not be verified."}), 403

    pet_id = request.args.get("pet_id", type=int)
    veterinarian_id = request.args.get("veterinarian_id", type=int)
    date_value = request.args.get("date", "")
    service_type = request.args.get("service_type", "").strip()
    consultation_mode = request.args.get("consultation_mode", "").strip()
    try:
        appointment_date = datetime.strptime(date_value, "%Y-%m-%d").date()
        if appointment_date.isoformat() != date_value:
            raise ValueError
    except ValueError:
        return jsonify({"slots": [], "message": "Choose a valid appointment date."}), 400
    if not pet_id or not veterinarian_id:
        return jsonify({"slots": [], "message": "Select a pet and veterinarian to view available times."}), 400

    conn = get_db_connection()
    try:
        pet = conn.execute(
            """
            SELECT p.id, p.pet_type
            FROM pets AS p JOIN adoption_requests AS ar ON ar.pet_id = p.id
            WHERE p.id = ? AND ar.adopter_id = ? AND ar.status = 'Completed'
            LIMIT 1
            """,
            (pet_id, adopter["id"]),
        ).fetchone()
        veterinarian = conn.execute(
            "SELECT id, name, profile FROM users WHERE id = ? AND lower(selected_role) = ?",
            (veterinarian_id, "veterinarian"),
        ).fetchone()
        if not pet or not veterinarian:
            return jsonify({"slots": [], "message": "The selected pet or veterinarian is not available."}), 404

        profile = _profile_from_row(veterinarian)
        if _normalize_status_value(profile.get("account_status") or profile.get("status")) == "deactivated":
            return jsonify({"slots": [], "message": "This veterinarian is not available for appointments."}), 404
        registration, is_submitted_registration = _veterinarian_appointment_schedule(veterinarian)
        if not registration:
            return jsonify({
                "slots": [],
                "message": "This veterinarian has not configured working hours. Please choose another veterinarian or contact the clinic.",
            })
        if is_submitted_registration and registration.get("verification_status") != "Verified":
            return jsonify({"slots": [], "message": "This veterinarian is not verified for appointments."}), 404

        try:
            start_time = datetime.strptime(registration.get("availability_start", ""), "%H:%M").time()
            end_time = datetime.strptime(registration.get("availability_end", ""), "%H:%M").time()
            if end_time <= start_time:
                raise ValueError
        except (TypeError, ValueError):
            return jsonify({
                "slots": [],
                "message": "This veterinarian has not configured working hours. Please choose another veterinarian or contact the clinic.",
            })

        working_days = registration.get("working_days")
        if not isinstance(working_days, list) or not working_days:
            return jsonify({
                "slots": [],
                "message": "This veterinarian has not configured working days. Please choose another veterinarian or contact the clinic.",
            })
        schedule = {
            "veterinarian": veterinarian["name"],
            "working_days": working_days,
            "start": start_time.strftime("%H:%M"),
            "end": end_time.strftime("%H:%M"),
            "consultation_modes": registration.get("consultation_modes", []),
        }
        if not _veterinarian_registration_supports_pet_and_slot(
            veterinarian,
            pet["pet_type"],
            datetime.combine(appointment_date, start_time),
        ):
            return jsonify({
                "slots": [],
                "schedule": schedule,
                "message": "This veterinarian is not available for the selected pet or date. Please choose another date or veterinarian.",
            })

        if is_submitted_registration:
            services = registration.get("services")
            services = services if isinstance(services, list) else []
            offered_services = {service for service in services if service != "Other"}
            if "Other" in services and registration.get("service_other"):
                offered_services.add(registration["service_other"])
            modes = registration.get("consultation_modes")
            modes = modes if isinstance(modes, list) else []
            if service_type and service_type not in offered_services:
                return jsonify({"slots": [], "schedule": schedule, "message": "This veterinarian does not offer the selected service."})
            if consultation_mode and consultation_mode not in modes:
                return jsonify({"slots": [], "schedule": schedule, "message": "This veterinarian does not offer the selected consultation mode."})

        existing_rows = conn.execute(
            """
            SELECT appointment_time
            FROM appointments
            WHERE appointment_date = ? AND status != 'Cancelled'
              AND (veterinarian_id = ? OR adopter_id = ?)
            """,
            (date_value, veterinarian_id, adopter["id"]),
        ).fetchall()
        booked_times = {row["appointment_time"] for row in existing_rows}

        slot = datetime.combine(appointment_date, start_time)
        end = datetime.combine(appointment_date, end_time)
        now = datetime.now()
        slots = []
        while slot < end:
            slot_value = slot.strftime("%H:%M")
            if slot > now and slot_value not in booked_times:
                slots.append({
                    "value": slot_value,
                    "label": slot.strftime("%I:%M %p").lstrip("0"),
                })
            slot += timedelta(minutes=APPOINTMENT_SLOT_INTERVAL_MINUTES)
    finally:
        conn.close()

    message = "" if slots else "No available appointment slots for this date. Please choose another date or veterinarian."
    return jsonify({"slots": slots, "schedule": schedule, "message": message})


@auth_bp.route("/appointments", methods=["GET", "POST"])
def appointments():
    user = session.get("user")
    if not user:
        return redirect(url_for("auth.login"))
    denied = require_session_role("Adopter")
    if denied:
        return denied
    adopter = get_current_db_user()
    if not adopter:
        abort(403)

    values = {
        "pet_id": request.form.get("pet_id", ""),
        "veterinarian_id": request.form.get("veterinarian_id", ""),
        "appointment_date": request.form.get("appointment_date", ""),
        "appointment_time": request.form.get("appointment_time", ""),
        "service_type": request.form.get("service_type", "").strip(),
        "consultation_mode": request.form.get("consultation_mode", "").strip(),
        "reason": request.form.get("reason", "").strip(),
        "notes": request.form.get("notes", "").strip(),
    }
    errors = []

    if request.method == "POST":
        if not validate_csrf_token(request.form.get("csrf_token")):
            abort(400, description="Invalid CSRF token.")
        pet_id = request.form.get("pet_id", type=int)
        veterinarian_id = request.form.get("veterinarian_id", type=int)
        appointment_at = None
        if not pet_id:
            errors.append("Select one of your completed-adoption pets.")
        if not veterinarian_id:
            errors.append("Select a registered veterinarian.")
        if not values["appointment_date"] or not values["appointment_time"]:
            errors.append("Appointment date and time are required.")
        else:
            try:
                appointment_at = datetime.strptime(
                    f"{values['appointment_date']} {values['appointment_time']}",
                    "%Y-%m-%d %H:%M",
                )
            except ValueError:
                errors.append("Enter a valid appointment date and time.")
            else:
                if appointment_at <= datetime.now():
                    errors.append("Appointments must be scheduled in the future.")
        if not values["reason"] or len(values["reason"]) > 500:
            errors.append("Enter a reason of no more than 500 characters.")
        if len(values["notes"]) > 2000:
            errors.append("Additional notes must be 2000 characters or fewer.")

        if not errors:
            conn = get_db_connection()
            try:
                conn.execute("BEGIN IMMEDIATE")
                owned_pet = conn.execute(
                    """
                    SELECT p.id, p.name, p.pet_type FROM pets AS p
                    JOIN adoption_requests AS ar ON ar.pet_id = p.id
                    WHERE p.id = ? AND ar.adopter_id = ? AND ar.status = 'Completed'
                    LIMIT 1
                    """,
                    (pet_id, adopter["id"]),
                ).fetchone()
                veterinarian = conn.execute(
                    "SELECT id, profile FROM users WHERE id = ? AND lower(selected_role) = ?",
                    (veterinarian_id, "veterinarian"),
                ).fetchone()
                veterinarian_profile = _profile_from_row(veterinarian) if veterinarian else {}
                if not owned_pet:
                    errors.append("That pet is not available in your completed adoptions.")
                if not veterinarian:
                    errors.append("Select a registered veterinarian.")
                elif _normalize_status_value(
                    veterinarian_profile.get("account_status") or veterinarian_profile.get("status")
                ) == "deactivated":
                    errors.append("This veterinarian is not available for appointments.")
                elif owned_pet and appointment_at:
                    registration, _ = _veterinarian_appointment_schedule(veterinarian)
                    if not registration or not registration.get("availability_start") or not registration.get("availability_end"):
                        errors.append(
                            "This veterinarian has not configured working hours. Please choose another veterinarian or contact the clinic."
                        )
                    elif not _veterinarian_supports_appointment(
                        veterinarian,
                        owned_pet["pet_type"],
                        appointment_at,
                        values["service_type"],
                        values["consultation_mode"],
                    ):
                        errors.append(
                            "This veterinarian does not offer the selected pet, service, or mode, "
                            "or is not available on the selected date or time."
                        )
                if not errors:
                    conflict = conn.execute(
                        """
                        SELECT 1 FROM appointments
                        WHERE appointment_date = ? AND appointment_time = ?
                          AND status != 'Cancelled'
                          AND (veterinarian_id = ? OR adopter_id = ?)
                        LIMIT 1
                        """,
                        (values["appointment_date"], values["appointment_time"], veterinarian_id, adopter["id"]),
                    ).fetchone()
                    if conflict:
                        errors.append("The veterinarian or adopter already has an appointment at that time.")
                if not errors:
                    cursor = conn.execute(
                        """
                        INSERT INTO appointments
                            (adopter_id, pet_id, veterinarian_id, appointment_date,
                                appointment_time, reason, service_type, consultation_mode, notes, status)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'Scheduled')
                        """,
                        (
                            adopter["id"],
                            pet_id,
                            veterinarian_id,
                            values["appointment_date"],
                            values["appointment_time"],
                            values["reason"],
                            values["service_type"] or None,
                            values["consultation_mode"] or None,
                            values["notes"],
                        ),
                    )
                    appointment_id = cursor.lastrowid
                    create_adopter_notification(
                        conn,
                        adopter["id"],
                        "appointment_created",
                        f"appointment:created:{appointment_id}",
                        "Appointment scheduled",
                        f"A veterinary appointment for {owned_pet['name']} was scheduled for {values['appointment_date']} at {values['appointment_time']}.",
                    )
                    create_veterinarian_notification(
                        conn,
                        veterinarian_id,
                        appointment_id,
                        "appointment_assigned",
                        "New appointment assigned",
                        f"A veterinary appointment for {owned_pet['name']} was scheduled for {values['appointment_date']} at {values['appointment_time']}.",
                    )
                    conn.commit()
            except sqlite3.Error:
                conn.rollback()
                current_app.logger.exception("Unable to book adopter appointment")
                errors.append("The appointment could not be booked. Please try again.")
            finally:
                conn.close()

            if not errors:
                flash("Your appointment has been booked.", "success")
                return redirect(url_for("auth.appointments"))

    conn = get_db_connection()
    try:
        pet_rows = conn.execute(
            """
            SELECT DISTINCT p.id, p.name, p.pet_type
            FROM pets AS p
            JOIN adoption_requests AS ar ON ar.pet_id = p.id
            WHERE ar.adopter_id = ? AND ar.status = 'Completed'
            ORDER BY p.name, p.id
            """,
            (adopter["id"],),
        ).fetchall()
        veterinarian_rows = conn.execute(
            "SELECT id, name, profile FROM users WHERE lower(selected_role) = ? ORDER BY name, id",
            ("veterinarian",),
        ).fetchall()
        selected_pet = next(
            (dict(pet) for pet in pet_rows if str(pet["id"]) == str(values["pet_id"])),
            None,
        )
        veterinarians = []
        service_options = {}
        consultation_modes = set()
        for veterinarian_row in veterinarian_rows:
            account_profile = _profile_from_row(veterinarian_row)
            if _normalize_status_value(account_profile.get("account_status") or account_profile.get("status")) == "deactivated":
                continue
            registration = _veterinarian_registration_from_user(veterinarian_row)
            registered_preferences = bool(registration and registration.get("submitted_at"))
            if registered_preferences:
                if registration.get("verification_status") != "Verified":
                    continue
                if selected_pet and not _veterinarian_registration_supports_pet_and_slot(
                    veterinarian_row,
                    selected_pet["pet_type"],
                ):
                    continue
                offered_services = {
                    service for service in registration.get("services", [])
                    if service in VET_SERVICES and service != "Other"
                }
                if "Other" in registration.get("services", []) and registration.get("service_other"):
                    offered_services.add(registration["service_other"])
                offered_modes = {
                    mode for mode in registration.get("consultation_modes", [])
                    if mode in VET_CONSULTATION_MODES
                }
                for service in offered_services:
                    service_options[service] = service
                consultation_modes.update(offered_modes)
            schedule_registration, _ = _veterinarian_appointment_schedule(veterinarian_row)
            schedule_registration = schedule_registration or {}
            label_details = []
            if registered_preferences:
                label_details.append(registration.get("verification_status", "Registered"))
                specialization = registration.get("specialization_other") if registration.get("specialization") == "Other" else registration.get("specialization")
                specialization = specialization or account_profile.get("specialization") or account_profile.get("speciality")
                if specialization:
                    label_details.append(specialization)
                clinic_name = registration.get("clinic_name") or account_profile.get("clinic_name")
                if clinic_name:
                    label_details.append(clinic_name)
            else:
                label_details.append("Legacy profile")
            veterinarians.append({
                "id": veterinarian_row["id"],
                "name": veterinarian_row["name"],
                "display_name": f"{veterinarian_row['name']} · {' · '.join(label_details)}",
                "requires_service": registered_preferences,
                "animals": registration.get("animals_treated", []) if registered_preferences else schedule_registration.get("animals_treated", []),
                "services": sorted(offered_services) if registered_preferences else [],
                "consultation_modes": sorted(offered_modes) if registered_preferences else [],
                "working_days": registration.get("working_days", []) if registered_preferences else schedule_registration.get("working_days", []),
                "availability_start": registration.get("availability_start", "") if registered_preferences else schedule_registration.get("availability_start", ""),
                "availability_end": registration.get("availability_end", "") if registered_preferences else schedule_registration.get("availability_end", ""),
            })
        appointment_rows = conn.execute(
            """
                 SELECT a.id, a.pet_id, a.veterinarian_id, a.appointment_date,
                     a.appointment_time, a.reason, a.service_type, a.consultation_mode,
                     a.notes, a.status, a.created_at,
                   p.name AS pet_name, p.pet_type,
                   COALESCE(v.name, 'Former veterinarian') AS veterinarian_name
            FROM appointments AS a
            JOIN pets AS p ON p.id = a.pet_id
            LEFT JOIN users AS v ON v.id = a.veterinarian_id
            WHERE a.adopter_id = ?
            ORDER BY a.appointment_date, a.appointment_time, a.id
            """,
            (adopter["id"],),
        ).fetchall()
    finally:
        conn.close()

    now = datetime.now()
    upcoming_appointments = []
    past_appointments = []
    for row in appointment_rows:
        appointment = dict(row)
        try:
            appointment_at = datetime.strptime(
                f"{appointment['appointment_date']} {appointment['appointment_time']}",
                "%Y-%m-%d %H:%M",
            )
        except ValueError:
            appointment_at = None
        if appointment["status"] == "Scheduled" and appointment_at and appointment_at > now:
            upcoming_appointments.append(appointment)
        else:
            past_appointments.append(appointment)

    return render_template(
        "appointments.html",
        user=user,
        pets=[dict(row) for row in pet_rows],
        selected_pet=selected_pet,
        veterinarians=veterinarians,
        service_options=[{"value": value, "label": label} for value, label in sorted(service_options.items())],
        consultation_modes=sorted(consultation_modes),
        upcoming_appointments=upcoming_appointments,
        past_appointments=past_appointments,
        values=values,
        errors=errors,
        booking_open=request.args.get("book") == "1" or request.method == "POST",
        minimum_date=datetime.now().date().isoformat(),
        csrf_token=generate_csrf_token(),
    )


@auth_bp.route("/appointments/<int:appointment_id>/cancel", methods=["POST"])
def cancel_appointment(appointment_id):
    denied = require_session_role("Adopter")
    if denied:
        return denied
    if not validate_csrf_token(request.form.get("csrf_token")):
        abort(400, description="Invalid CSRF token.")
    adopter = get_current_db_user()
    if not adopter:
        abort(403)

    conn = get_db_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            """
                 SELECT a.appointment_date, a.appointment_time, a.status,
                     a.veterinarian_id, p.name AS pet_name
            FROM appointments AS a JOIN pets AS p ON p.id = a.pet_id
            WHERE a.id = ? AND a.adopter_id = ?
            """,
            (appointment_id, adopter["id"]),
        ).fetchone()
        if not row:
            conn.rollback()
            abort(404)
        try:
            appointment_at = datetime.strptime(
                f"{row['appointment_date']} {row['appointment_time']}",
                "%Y-%m-%d %H:%M",
            )
        except ValueError:
            appointment_at = None
        if row["status"] != "Scheduled" or not appointment_at or appointment_at <= datetime.now():
            conn.rollback()
            flash("Only upcoming scheduled appointments can be cancelled.", "warning")
            return redirect(url_for("auth.appointments"))
        cursor = conn.execute(
            "UPDATE appointments SET status = 'Cancelled' WHERE id = ? AND adopter_id = ? AND status = 'Scheduled'",
            (appointment_id, adopter["id"]),
        )
        if cursor.rowcount != 1:
            conn.rollback()
            flash("This appointment has already been updated.", "warning")
            return redirect(url_for("auth.appointments"))
        create_adopter_notification(
            conn,
            adopter["id"],
            "appointment_cancelled",
            f"appointment:cancelled:{appointment_id}",
            "Appointment cancelled",
            f"The appointment for {row['pet_name']} on {row['appointment_date']} at {row['appointment_time']} was cancelled.",
        )
        if row["veterinarian_id"] is not None:
            create_veterinarian_notification(
                conn,
                row["veterinarian_id"],
                appointment_id,
                "appointment_cancelled",
                "Appointment cancelled",
                f"The appointment for {row['pet_name']} on {row['appointment_date']} at {row['appointment_time']} was cancelled.",
            )
        conn.commit()
    except sqlite3.Error:
        conn.rollback()
        current_app.logger.exception("Unable to cancel adopter appointment")
        flash("The appointment could not be cancelled. Please try again.", "error")
    finally:
        conn.close()
    return redirect(url_for("auth.appointments"))


@auth_bp.route("/veterinarian/appointments")
def veterinarian_appointments():
    denied = require_session_role("Veterinarian")
    if denied:
        return denied
    veterinarian = get_current_db_user()
    if not veterinarian:
        abort(403)

    conn = get_db_connection()
    try:
        rows = conn.execute(
            """
                 SELECT a.id, a.appointment_date, a.appointment_time, a.reason,
                     a.service_type, a.consultation_mode, a.notes, a.status,
                     p.name AS pet_name, p.pet_type, u.name AS adopter_name
            FROM appointments AS a
            JOIN pets AS p ON p.id = a.pet_id
            JOIN users AS u ON u.id = a.adopter_id
            WHERE a.veterinarian_id = ?
            ORDER BY a.appointment_date, a.appointment_time, a.id
            """,
            (veterinarian["id"],),
        ).fetchall()
    finally:
        conn.close()

    now = datetime.now()
    upcoming_appointments = []
    past_appointments = []
    for row in rows:
        appointment = dict(row)
        try:
            appointment_at = datetime.strptime(
                f"{appointment['appointment_date']} {appointment['appointment_time']}",
                "%Y-%m-%d %H:%M",
            )
        except ValueError:
            appointment_at = None
        if appointment["status"] == "Scheduled" and appointment_at and appointment_at > now:
            upcoming_appointments.append(appointment)
        else:
            past_appointments.append(appointment)

    return render_template(
        "veterinarian_appointments.html",
        user={"name": veterinarian["name"]},
        upcoming_appointments=upcoming_appointments,
        past_appointments=past_appointments,
        csrf_token=generate_csrf_token(),
    )


@auth_bp.route("/veterinarian/appointments/<int:appointment_id>")
def veterinarian_appointment_detail(appointment_id):
    denied = require_session_role("Veterinarian")
    if denied:
        return denied
    veterinarian = get_current_db_user()
    if not veterinarian:
        abort(403)

    conn = get_db_connection()
    try:
        row = conn.execute(
            """
                 SELECT a.id, a.appointment_date, a.appointment_time, a.reason,
                     a.service_type, a.consultation_mode, a.notes, a.status,
                     p.id AS pet_id, p.name AS pet_name, p.pet_type,
                   p.description AS pet_description, p.image_path, p.status AS pet_status,
                   u.name AS adopter_name
            FROM appointments AS a
            JOIN pets AS p ON p.id = a.pet_id
            JOIN users AS u ON u.id = a.adopter_id
            WHERE a.id = ? AND a.veterinarian_id = ?
            """,
            (appointment_id, veterinarian["id"]),
        ).fetchone()
    finally:
        conn.close()
    if not row:
        abort(404)

    appointment = dict(row)
    appointment["image_exists"] = os.path.isfile(
        os.path.join(current_app.static_folder, appointment["image_path"])
    )
    try:
        appointment_at = datetime.strptime(
            f"{appointment['appointment_date']} {appointment['appointment_time']}",
            "%Y-%m-%d %H:%M",
        )
    except ValueError:
        appointment_at = None
    can_complete = (
        appointment["status"] == "Scheduled"
        and appointment_at is not None
        and appointment_at <= datetime.now()
    )
    return render_template(
        "veterinarian_appointment_detail.html",
        user={"name": veterinarian["name"]},
        appointment=appointment,
        can_complete=can_complete,
        csrf_token=generate_csrf_token(),
    )


@auth_bp.route("/veterinarian/appointments/<int:appointment_id>/complete", methods=["POST"])
def complete_veterinarian_appointment(appointment_id):
    denied = require_session_role("Veterinarian")
    if denied:
        return denied
    if not validate_csrf_token(request.form.get("csrf_token")):
        abort(400, description="Invalid CSRF token.")
    veterinarian = get_current_db_user()
    if not veterinarian:
        abort(403)

    conn = get_db_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            """
                 SELECT a.adopter_id, a.appointment_date, a.appointment_time, a.status,
                     p.name AS pet_name
                 FROM appointments AS a JOIN pets AS p ON p.id = a.pet_id
                 WHERE a.id = ? AND a.veterinarian_id = ?
            """,
            (appointment_id, veterinarian["id"]),
        ).fetchone()
        if not row:
            conn.rollback()
            abort(404)
        try:
            appointment_at = datetime.strptime(
                f"{row['appointment_date']} {row['appointment_time']}",
                "%Y-%m-%d %H:%M",
            )
        except ValueError:
            appointment_at = None
        if row["status"] != "Scheduled" or not appointment_at or appointment_at > datetime.now():
            conn.rollback()
            flash("Only past scheduled appointments can be marked completed.", "warning")
            return redirect(url_for("auth.veterinarian_appointments"))
        cursor = conn.execute(
            "UPDATE appointments SET status = 'Completed' WHERE id = ? AND veterinarian_id = ? AND status = 'Scheduled'",
            (appointment_id, veterinarian["id"]),
        )
        if cursor.rowcount != 1:
            conn.rollback()
            flash("This appointment has already been updated.", "warning")
            return redirect(url_for("auth.veterinarian_appointments"))
        create_adopter_notification(
            conn,
            row["adopter_id"],
            "appointment_completed",
            f"appointment:completed:{appointment_id}",
            "Appointment completed",
            f"The veterinary appointment for {row['pet_name']} on {row['appointment_date']} was marked completed.",
        )
        create_veterinarian_notification(
            conn,
            veterinarian["id"],
            appointment_id,
            "appointment_completed",
            "Appointment completed",
            f"The appointment for {row['pet_name']} on {row['appointment_date']} was marked completed.",
        )
        conn.commit()
    except sqlite3.Error:
        conn.rollback()
        current_app.logger.exception("Unable to complete veterinarian appointment")
        flash("The appointment could not be updated. Please try again.", "error")
        return redirect(url_for("auth.veterinarian_appointments"))
    finally:
        conn.close()
    flash("Appointment marked completed.", "success")
    return redirect(url_for("auth.veterinarian_appointments"))


@auth_bp.route("/care-planner", methods=["GET", "POST"])
def care_planner():
    user = session.get("user")
    if not user:
        return redirect(url_for("auth.login"))
    denied = require_session_role("Adopter")
    if denied:
        return denied
    adopter = get_current_db_user()
    if not adopter:
        abort(403)

    categories = ("Feeding", "Grooming", "Exercise/Walk", "Medication", "Veterinary Care", "Other")
    values = {
        "pet_id": request.form.get("pet_id", ""),
        "title": request.form.get("title", "").strip(),
        "category": request.form.get("category", ""),
        "task_date": request.form.get("task_date", ""),
        "task_time": request.form.get("task_time", ""),
        "notes": request.form.get("notes", "").strip(),
    }
    errors = []
    raw_task_id = request.form.get("task_id", "") if request.method == "POST" else request.args.get("edit", "")
    task_id = None
    if raw_task_id:
        try:
            task_id = int(raw_task_id)
        except (TypeError, ValueError):
            abort(404)
        if task_id < 1:
            abort(404)

    if request.method == "POST":
        if not validate_csrf_token(request.form.get("csrf_token")):
            abort(400, description="Invalid CSRF token.")
        pet_id = request.form.get("pet_id", type=int)
        if not pet_id:
            errors.append("Select one of your completed-adoption pets.")
        if not values["title"] or len(values["title"]) > 150:
            errors.append("Enter a task title of no more than 150 characters.")
        if values["category"] not in categories:
            errors.append("Select a valid care task category.")
        if not values["task_date"] or not values["task_time"]:
            errors.append("Date and time are required.")
        else:
            try:
                parsed_date = datetime.strptime(values["task_date"], "%Y-%m-%d")
                parsed_time = datetime.strptime(values["task_time"], "%H:%M")
                if parsed_date.strftime("%Y-%m-%d") != values["task_date"] or parsed_time.strftime("%H:%M") != values["task_time"]:
                    raise ValueError
            except ValueError:
                errors.append("Enter a valid date and time.")
        if len(values["notes"]) > 2000:
            errors.append("Notes must be 2000 characters or fewer.")

        if not errors:
            conn = get_db_connection()
            try:
                conn.execute("BEGIN IMMEDIATE")
                if task_id is not None:
                    existing = conn.execute(
                        """
                        SELECT t.id FROM care_tasks AS t
                        JOIN adoption_requests AS ar ON ar.pet_id = t.pet_id
                        WHERE t.id = ? AND t.adopter_id = ?
                          AND ar.adopter_id = ? AND ar.status = 'Completed'
                        LIMIT 1
                        """,
                        (task_id, adopter["id"], adopter["id"]),
                    ).fetchone()
                    if not existing:
                        conn.rollback()
                        abort(404)
                owned_pet = conn.execute(
                    """
                    SELECT p.id FROM pets AS p
                    JOIN adoption_requests AS ar ON ar.pet_id = p.id
                    WHERE p.id = ? AND ar.adopter_id = ? AND ar.status = 'Completed'
                    LIMIT 1
                    """,
                    (pet_id, adopter["id"]),
                ).fetchone()
                if not owned_pet:
                    errors.append("That pet is not available in your completed adoptions.")
                if not errors:
                    if task_id is None:
                        conn.execute(
                            """
                            INSERT INTO care_tasks
                                (adopter_id, pet_id, title, category, task_date, task_time, notes)
                            VALUES (?, ?, ?, ?, ?, ?, ?)
                            """,
                            (adopter["id"], pet_id, values["title"], values["category"], values["task_date"], values["task_time"], values["notes"]),
                        )
                    else:
                        conn.execute(
                            """
                            UPDATE care_tasks
                            SET pet_id = ?, title = ?, category = ?, task_date = ?, task_time = ?, notes = ?
                            WHERE id = ? AND adopter_id = ?
                            """,
                            (pet_id, values["title"], values["category"], values["task_date"], values["task_time"], values["notes"], task_id, adopter["id"]),
                        )
                    conn.commit()
            except sqlite3.Error:
                conn.rollback()
                current_app.logger.exception("Unable to save adopter care task")
                errors.append("The care task could not be saved. Please try again.")
            finally:
                conn.close()
            if not errors:
                flash("Care task saved.", "success")
                return redirect(url_for("auth.care_planner"))

    conn = get_db_connection()
    try:
        pet_rows = conn.execute(
            """
            SELECT DISTINCT p.id, p.name, p.pet_type
            FROM pets AS p
            JOIN adoption_requests AS ar ON ar.pet_id = p.id
            WHERE ar.adopter_id = ? AND ar.status = 'Completed'
            ORDER BY p.name, p.id
            """,
            (adopter["id"],),
        ).fetchall()
        task_rows = conn.execute(
            """
            SELECT t.id, t.pet_id, t.title, t.category, t.task_date, t.task_time,
                   t.notes, t.status, p.name AS pet_name, p.pet_type
            FROM care_tasks AS t
            JOIN pets AS p ON p.id = t.pet_id
            JOIN adoption_requests AS ar ON ar.pet_id = p.id
            WHERE t.adopter_id = ? AND ar.adopter_id = ? AND ar.status = 'Completed'
            ORDER BY t.task_date, t.task_time, t.id
            """,
            (adopter["id"], adopter["id"]),
        ).fetchall()
        editing_task = None
        if task_id is not None:
            task_row = conn.execute(
                """
                SELECT t.* FROM care_tasks AS t
                JOIN adoption_requests AS ar ON ar.pet_id = t.pet_id
                WHERE t.id = ? AND t.adopter_id = ?
                  AND ar.adopter_id = ? AND ar.status = 'Completed'
                LIMIT 1
                """,
                (task_id, adopter["id"], adopter["id"]),
            ).fetchone()
            if not task_row:
                abort(404)
            editing_task = dict(task_row)
            if request.method == "GET":
                values.update({key: editing_task[key] for key in values})
        elif request.method == "GET":
            values.update({
                "pet_id": request.args.get("pet_id", ""),
                "title": "",
                "category": "",
                "task_date": datetime.now().date().isoformat(),
                "task_time": "",
                "notes": "",
            })
    finally:
        conn.close()

    today = datetime.now().date().isoformat()
    today_tasks = []
    upcoming_tasks = []
    completed_tasks = []
    for row in task_rows:
        task = dict(row)
        if task["status"] == "Completed":
            completed_tasks.append(task)
        elif task["task_date"] <= today:
            today_tasks.append(task)
        else:
            upcoming_tasks.append(task)

    return render_template(
        "care_planner.html",
        user=user,
        pets=[dict(row) for row in pet_rows],
        today_tasks=today_tasks,
        upcoming_tasks=upcoming_tasks,
        completed_tasks=completed_tasks,
        categories=categories,
        values=values,
        errors=errors,
        editing_task=editing_task,
        form_open=request.args.get("add") == "1" or task_id is not None or request.method == "POST",
        csrf_token=generate_csrf_token(),
    )


@auth_bp.route("/care-planner/<int:task_id>/complete", methods=["POST"])
def complete_care_task(task_id):
    denied = require_session_role("Adopter")
    if denied:
        return denied
    if not validate_csrf_token(request.form.get("csrf_token")):
        abort(400, description="Invalid CSRF token.")
    adopter = get_current_db_user()
    if not adopter:
        abort(403)
    conn = get_db_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.execute(
            """
            UPDATE care_tasks SET status = 'Completed'
            WHERE id = ? AND adopter_id = ? AND status = 'Pending'
              AND EXISTS (
                  SELECT 1 FROM adoption_requests AS ar
                  WHERE ar.pet_id = care_tasks.pet_id
                    AND ar.adopter_id = ? AND ar.status = 'Completed'
              )
            """,
            (task_id, adopter["id"], adopter["id"]),
        )
        if cursor.rowcount != 1:
            conn.rollback()
            abort(404)
        conn.commit()
    except sqlite3.Error:
        conn.rollback()
        current_app.logger.exception("Unable to complete adopter care task")
        abort(500)
    finally:
        conn.close()
    flash("Care task marked completed.", "success")
    return redirect(url_for("auth.care_planner"))


@auth_bp.route("/care-planner/<int:task_id>/delete", methods=["POST"])
def delete_care_task(task_id):
    denied = require_session_role("Adopter")
    if denied:
        return denied
    if not validate_csrf_token(request.form.get("csrf_token")):
        abort(400, description="Invalid CSRF token.")
    adopter = get_current_db_user()
    if not adopter:
        abort(403)
    conn = get_db_connection()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cursor = conn.execute(
            """
            DELETE FROM care_tasks
            WHERE id = ? AND adopter_id = ?
              AND EXISTS (
                  SELECT 1 FROM adoption_requests AS ar
                  WHERE ar.pet_id = care_tasks.pet_id
                    AND ar.adopter_id = ? AND ar.status = 'Completed'
              )
            """,
            (task_id, adopter["id"], adopter["id"]),
        )
        if cursor.rowcount != 1:
            conn.rollback()
            abort(404)
        conn.commit()
    except sqlite3.Error:
        conn.rollback()
        current_app.logger.exception("Unable to delete adopter care task")
        abort(500)
    finally:
        conn.close()
    flash("Care task deleted.", "success")
    return redirect(url_for("auth.care_planner"))


@auth_bp.route("/notifications")
def notifications():
    user = session.get("user")
    if not user:
        return redirect(url_for("auth.login"))
    db_user = get_current_db_user()
    if db_user and (db_user.get("selected_role") or "").casefold() == "pet shelter":
        return redirect(url_for("notification.shelter_notifications"))
    denied = require_session_role("Adopter")
    if denied:
        return denied
    adopter = get_current_db_user()
    if not adopter:
        abort(403)
    conn = get_db_connection()
    try:
        rows = conn.execute(
            """
            SELECT n.id, n.title, n.message, n.event_type, n.created_at, n.is_read,
                   n.adoption_request_id, ar.id AS owned_request_id, p.id AS pet_id
            FROM notifications AS n
            LEFT JOIN adoption_requests AS ar
              ON ar.id = n.adoption_request_id AND ar.adopter_id = n.adopter_id
            LEFT JOIN pets AS p ON p.id = ar.pet_id
            WHERE n.adopter_id = ?
            ORDER BY n.created_at DESC, n.id DESC
            """,
            (adopter["id"],),
        ).fetchall()
    finally:
        conn.close()

    adopter_notifications = []
    for row in rows:
        item = dict(row)
        item["action_url"] = None
        item["action_label"] = None
        if item["owned_request_id"]:
            if item["event_type"] == "adoption_completed":
                item["action_url"] = url_for("auth.my_pets", _anchor=f"pet-{item['pet_id']}")
                item["action_label"] = "View My Pets"
            else:
                item["action_url"] = url_for(
                    "auth.adoption_requests",
                    _anchor=f"request-{item['owned_request_id']}",
                )
                item["action_label"] = "View Request"
        elif item["event_type"].startswith("appointment_"):
            item["action_url"] = url_for("auth.appointments")
            item["action_label"] = "View Appointments"
        adopter_notifications.append(item)
    return render_template(
        "adopter_notifications.html",
        user=user,
        notifications=adopter_notifications,
        unread_count=sum(not item["is_read"] for item in adopter_notifications),
        csrf_token=generate_csrf_token(),
    )


@auth_bp.route("/notifications/<int:notification_id>/read", methods=["POST"])
def mark_adopter_notification_read(notification_id):
    denied = require_session_role("Adopter")
    if denied:
        return denied
    if not validate_csrf_token(request.form.get("csrf_token")):
        abort(400, description="Invalid CSRF token.")
    adopter = get_current_db_user()
    if not adopter:
        abort(403)
    conn = get_db_connection()
    try:
        cursor = conn.execute(
            "UPDATE notifications SET is_read = 1 WHERE id = ? AND adopter_id = ?",
            (notification_id, adopter["id"]),
        )
        if cursor.rowcount != 1:
            conn.rollback()
            abort(404)
        conn.commit()
    except sqlite3.Error:
        conn.rollback()
        current_app.logger.exception("Unable to mark adopter notification as read")
        abort(500)
    finally:
        conn.close()
    return redirect(url_for("auth.notifications"))


@auth_bp.route("/notifications/read-all", methods=["POST"])
def mark_all_adopter_notifications_read():
    denied = require_session_role("Adopter")
    if denied:
        return denied
    if not validate_csrf_token(request.form.get("csrf_token")):
        abort(400, description="Invalid CSRF token.")
    adopter = get_current_db_user()
    if not adopter:
        abort(403)
    conn = get_db_connection()
    try:
        conn.execute(
            "UPDATE notifications SET is_read = 1 WHERE adopter_id = ? AND is_read = 0",
            (adopter["id"],),
        )
        conn.commit()
    except sqlite3.Error:
        conn.rollback()
        current_app.logger.exception("Unable to mark adopter notifications as read")
        abort(500)
    finally:
        conn.close()
    return redirect(url_for("auth.notifications"))


@auth_bp.route("/toys-play")
def toys_play():
    user = session.get("user")
    if not user:
        return redirect(url_for("auth.login"))

    return render_template("toys_play.html", user=user)


@auth_bp.route("/shelter-dashboard")
def shelter_dashboard():
    return _render_shelter_hub("dashboard")


@auth_bp.route("/registration-status")
def registration_status():
    user = session.get("user")
    if not user:
        return redirect(url_for("auth.login"))
    db_user = get_current_db_user()
    if not db_user or (db_user.get("selected_role") or "").casefold() not in {"pet shelter", "veterinarian"}:
        abort(403)

    stored_user = get_stored_user(db_user["name"])
    profile = stored_user.get("profile", {}) if stored_user else {}
    if not isinstance(profile, dict):
        profile = {}
    if (db_user.get("selected_role") or "").casefold() == "pet shelter":
        registration = profile.get("shelter_registration")
    else:
        registration = profile.get("veterinarian_registration")
    if not isinstance(registration, dict):
        registration = {}

    return render_template(
        "registration_status.html",
        user=user,
        role=db_user["selected_role"],
        verification_status=registration.get("verification_status") or "Incomplete or legacy",
        rejection_reason=registration.get("rejection_reason") or "",
    )


@auth_bp.route("/shelter-hub/<module>")
def shelter_hub_module(module):
    if module not in {"adoption-management", "notifications", "my-profile"}:
        abort(404)
    if module == "adoption-management":
        return redirect(url_for("adoption.shelter_adoption_management"))
    if module == "notifications":
        return redirect(url_for("notification.shelter_notifications"))
    if module == "my-profile":
        return redirect(url_for("auth.shelter_profile"))
    return _render_shelter_hub(module)


def _render_shelter_hub(active_page):
    access_response = require_session_role("Pet Shelter")
    if access_response:
        return access_response

    stored_user = get_stored_user(session["user"]["name"])
    profile = (stored_user or {}).get("profile") or {}
    if not (profile.get("shelter_name") or "").strip():
        return redirect(url_for("auth.shelter_registration"))

    return render_template(
        "shelter_dashboard.html",
        **get_shelter_hub_template_context(active_page, stored_user),
    )


def get_shelter_hub_template_context(active_page, stored_user=None):
    user = session.get("user") or {}
    if stored_user is None:
        stored_user = get_stored_user(user.get("name", ""))
    profile = (stored_user or {}).get("profile") or {}
    shelter_name = (
        profile.get("shelter_name")
        or (stored_user or {}).get("name")
        or user.get("name")
        or "Shelter"
    ).strip()
    pages = {item["key"]: item for item in SHELTER_HUB_NAV}
    nav_items = [
        {
            **item,
            "url": url_for("auth.shelter_dashboard")
            if item["key"] == "dashboard"
            else url_for("pet.manage_pets")
            if item["key"] == "manage-pets"
            else url_for("adoption.shelter_requests")
            if item["key"] == "adoption-requests"
            else url_for("adoption.shelter_adoption_management")
            if item["key"] == "adoption-management"
            else url_for("notification.shelter_notifications")
            if item["key"] == "notifications"
            else url_for("auth.shelter_profile")
            if item["key"] == "my-profile"
            else url_for("auth.shelter_hub_module", module=item["key"]),
        }
        for item in SHELTER_HUB_NAV
    ]
    shelter = get_current_db_user()
    unread_notification_count = 0
    if shelter and (shelter.get("selected_role") or "").casefold() == "pet shelter":
        conn = get_db_connection()
        try:
            unread_notification_count = conn.execute(
                "SELECT COUNT(*) FROM notifications WHERE shelter_id = ? AND is_read = 0",
                (shelter["id"],),
            ).fetchone()[0]
        finally:
            conn.close()
    return {
        "shelter_name": shelter_name,
        "active_page": active_page,
        "nav_items": nav_items,
        "page": pages[active_page],
        "unread_notification_count": unread_notification_count,
    }


@auth_bp.route("/shelter/my-profile", methods=["GET", "POST"])
def shelter_profile():
    denied = require_session_role("Pet Shelter")
    if denied:
        return denied
    current_shelter = get_current_db_user()
    if not current_shelter:
        abort(403)

    conn = None
    try:
        conn = get_db_connection()
        row = conn.execute(
            "SELECT id, name, email, phone, selected_role, profile FROM users WHERE id = ? AND lower(selected_role) = ?",
            (current_shelter["id"], "pet shelter"),
        ).fetchone()
    except sqlite3.Error:
        current_app.logger.exception("Unable to load shelter profile")
        flash("Your profile could not be loaded. Please try again.", "error")
        return redirect(url_for("auth.shelter_dashboard"))
    finally:
        if conn:
            conn.close()
    if not row:
        abort(404)

    try:
        profile = json.loads(row["profile"] or "{}")
    except (TypeError, ValueError):
        profile = {}
    if not isinstance(profile, dict):
        profile = {}

    shelter_types = (
        "Animal Shelter",
        "Pet Rescue / NGO",
        "Private Pet Care Center",
        "Individual Pet Rehoming",
    )
    pet_type_options = ("Dog", "Cat", "Fish", "Turtle")
    count_fields = ("dogs", "cats", "fish", "turtle")
    errors = []
    edit_mode = request.method == "POST" or request.args.get("edit") == "1"

    form_values = {
        "shelter_name": profile.get("shelter_name") or row["name"] or "",
        "shelter_type": profile.get("shelter_type") or "",
        "contact_person": profile.get("contact_person") or "",
        "alternate_contact": profile.get("alternate_contact") or "",
        "address": profile.get("address") or "",
        "city": profile.get("city") or "",
        "state": profile.get("state") or "",
        "pin_code": profile.get("pin_code") or "",
        "location_link": profile.get("location_link") or "",
        "pets_housed": str(profile["pets_housed"]) if profile.get("pets_housed") is not None else "",
        "pet_types": profile.get("pet_types") if isinstance(profile.get("pet_types"), list) else [],
        "pet_counts": profile.get("pet_counts") if isinstance(profile.get("pet_counts"), dict) else {},
    }

    if request.method == "POST":
        if not validate_csrf_token(request.form.get("csrf_token")):
            abort(400, description="Invalid CSRF token.")

        form_values.update({
            "shelter_name": request.form.get("shelter_name", "").strip(),
            "shelter_type": request.form.get("shelter_type", "").strip(),
            "contact_person": request.form.get("contact_person", "").strip(),
            "alternate_contact": request.form.get("alternate_contact", "").strip(),
            "address": request.form.get("address", "").strip(),
            "city": request.form.get("city", "").strip(),
            "state": request.form.get("state", "").strip(),
            "pin_code": request.form.get("pin_code", "").strip(),
            "location_link": request.form.get("location_link", "").strip(),
            "pets_housed": request.form.get("pets_housed", "").strip(),
            "pet_types": request.form.getlist("pet_types"),
            "pet_counts": {field: request.form.get(field, "").strip() for field in count_fields},
        })

        for field, label in (
            ("shelter_name", "Shelter name"),
            ("contact_person", "Contact person's name"),
            ("address", "Address"),
            ("city", "City"),
            ("state", "State"),
            ("pin_code", "Postal code"),
        ):
            if not form_values[field]:
                errors.append(f"{label} is required.")
        if form_values["shelter_type"] not in shelter_types:
            errors.append("Select a valid shelter type.")
        if len(form_values["shelter_name"]) > 150 or len(form_values["contact_person"]) > 150:
            errors.append("Shelter and contact names must be 150 characters or fewer.")
        if not form_values["pets_housed"].isdigit():
            errors.append("Pets housed must be a whole number.")
        if not form_values["pet_types"] or any(pet_type not in pet_type_options for pet_type in form_values["pet_types"]):
            errors.append("Select at least one supported pet type.")
        for field, value in form_values["pet_counts"].items():
            if not value.isdigit():
                errors.append(f"{field.capitalize()} count must be a whole number.")
        if len(form_values["alternate_contact"]) > 50:
            errors.append("Alternate contact must be 50 characters or fewer.")
        location_link = form_values["location_link"]
        if location_link:
            parsed_link = urlsplit(location_link)
            if parsed_link.scheme not in {"http", "https"} or not parsed_link.netloc:
                errors.append("Enter a valid HTTP or HTTPS location link.")

        if not errors:
            profile.update({
                "shelter_name": form_values["shelter_name"],
                "shelter_type": form_values["shelter_type"],
                "contact_person": form_values["contact_person"],
                "alternate_contact": form_values["alternate_contact"],
                "address": form_values["address"],
                "city": form_values["city"],
                "state": form_values["state"],
                "pin_code": form_values["pin_code"],
                "location_link": location_link,
                "pets_housed": form_values["pets_housed"],
                "pet_types": form_values["pet_types"],
                "pet_counts": form_values["pet_counts"],
            })
            conn = get_db_connection()
            try:
                cursor = conn.execute(
                    "UPDATE users SET profile = ? WHERE id = ? AND lower(selected_role) = ?",
                    (json.dumps(profile), current_shelter["id"], "pet shelter"),
                )
                if cursor.rowcount != 1:
                    conn.rollback()
                    abort(404)
                conn.commit()
            except sqlite3.Error:
                conn.rollback()
                current_app.logger.exception("Unable to update shelter profile")
                errors.append("Your profile could not be saved. Please try again.")
            finally:
                conn.close()

            if not errors:
                session["profile"] = profile
                flash("Your shelter profile has been updated.", "success")
                return redirect(url_for("auth.shelter_profile"))

    return render_template(
        "shelter_profile.html",
        **get_shelter_hub_template_context("my-profile"),
        profile=profile,
        account=row,
        form_values=form_values,
        shelter_types=shelter_types,
        pet_type_options=pet_type_options,
        count_fields=count_fields,
        errors=errors,
        edit_mode=edit_mode,
        csrf_token=generate_csrf_token(),
    )


@auth_bp.route("/veterinarian-dashboard")
def veterinarian_dashboard():
    denied = require_session_role("Veterinarian")
    if denied:
        return denied
    veterinarian = get_current_db_user()
    if not veterinarian:
        abort(403)
    return render_template(
        "veterinarian_dashboard.html",
        user={"name": veterinarian["name"]},
    )


@auth_bp.route("/veterinarian-hub/my-profile", methods=["GET", "POST"])
def veterinarian_profile():
    denied = require_session_role("Veterinarian")
    if denied:
        return denied
    veterinarian = get_current_db_user()
    if not veterinarian:
        abort(403)

    conn = get_db_connection()
    try:
        account = conn.execute(
            "SELECT id, name, email, phone, selected_role, profile FROM users WHERE id = ? AND lower(selected_role) = ?",
            (veterinarian["id"], "veterinarian"),
        ).fetchone()
    finally:
        conn.close()
    if not account:
        abort(404)

    profile = _profile_from_row(account)
    registration = profile.get("veterinarian_registration")
    if not isinstance(registration, dict):
        registration = {}
    specialization_key = next(
        (key for key in ("specialization", "speciality", "specialized_in") if key in registration),
        None,
    ) or next(
        (key for key in ("specialization", "speciality", "specialized_in") if key in profile),
        None,
    )
    experience_key = next(
        (key for key in ("years_experience", "years_of_experience", "experience") if key in registration),
        None,
    ) or next(
        (key for key in ("years_of_experience", "experience") if key in profile),
        None,
    )
    raw_specialization = registration.get(specialization_key) if specialization_key and specialization_key in registration else profile.get(specialization_key) if specialization_key else ""
    specialization_other = registration.get("specialization_other", "")
    if raw_specialization and raw_specialization not in VET_SPECIALIZATIONS:
        specialization_other = specialization_other or raw_specialization
        raw_specialization = "Other"
    raw_qualification = registration.get("qualification", profile.get("qualification", ""))
    qualification_other = registration.get("qualification_other", "")
    if raw_qualification and raw_qualification not in VET_QUALIFICATIONS:
        qualification_other = qualification_other or raw_qualification
        raw_qualification = "Other"
    files = registration.get("files") if isinstance(registration.get("files"), dict) else {}
    services = registration.get("services", profile.get("services", []))
    animals_treated = registration.get("animals_treated", profile.get("animals_treated", []))
    working_days = registration.get("working_days")
    availability = profile.get("availability") if isinstance(profile.get("availability"), dict) else {}
    has_professional_fields = bool(registration.get("submitted_at") or any(
        field in registration or field in profile
        for field in ("qualification", "qualification_other", "specialization", "speciality", "specialized_in", "years_experience", "years_of_experience", "experience", "graduation_year", "professional_designation", "council_registration_number", "issuing_council")
    ))
    has_clinic_fields = bool(registration.get("submitted_at") or any(
        field in registration or field in profile
        for field in ("practice_type", "clinic_name", "clinic_phone", "clinic_address", "clinic_city", "clinic_state", "clinic_postal_code", "clinic_location")
    ))
    has_service_fields = bool(registration.get("submitted_at") or any(
        field in registration or field in profile
        for field in ("services", "animals_treated", "working_days", "availability_start", "availability_end", "consultation_modes", "consultation_fee")
    ))
    form_values = {
        "name": account["name"] or "",
        "gender": str(profile.get("gender") or ""),
        "dob": str(profile.get("dob") or ""),
        "address": str(profile.get("address") or ""),
        "city": str(profile.get("city") or ""),
        "state": str(profile.get("state") or ""),
        "pin_code": str(profile.get("pin_code") or ""),
        "qualification": str(raw_qualification or ""),
        "qualification_other": str(qualification_other or ""),
        "specialization": str(raw_specialization or ""),
        "specialization_other": str(specialization_other or ""),
        "experience": str((registration.get(experience_key) if experience_key and experience_key in registration else profile.get(experience_key) if experience_key else "") or ""),
        "graduation_year": str(registration.get("graduation_year") or profile.get("graduation_year") or ""),
        "professional_designation": str(registration.get("professional_designation") or profile.get("professional_designation") or ""),
        "practice_type": str(registration.get("practice_type") or profile.get("practice_type") or ""),
        "clinic_name": str(registration.get("clinic_name") or profile.get("clinic_name") or profile.get("practice_name") or ""),
        "clinic_phone": str(registration.get("clinic_phone") or profile.get("clinic_phone") or ""),
        "clinic_address": str(registration.get("clinic_address") or profile.get("clinic_address") or ""),
        "clinic_city": str(registration.get("clinic_city") or profile.get("clinic_city") or ""),
        "clinic_state": str(registration.get("clinic_state") or profile.get("clinic_state") or ""),
        "clinic_postal_code": str(registration.get("clinic_postal_code") or profile.get("clinic_postal_code") or ""),
        "services": services if isinstance(services, list) else [],
        "service_other": str(registration.get("service_other") or profile.get("service_other") or ""),
        "animals_treated": animals_treated if isinstance(animals_treated, list) else [],
        "working_days": working_days if isinstance(working_days, list) else availability.get("working_days", []),
        "availability_start": str(registration.get("availability_start") or availability.get("start_time") or ""),
        "availability_end": str(registration.get("availability_end") or availability.get("end_time") or ""),
        "consultation_modes": registration.get("consultation_modes", profile.get("consultation_modes", [])) if isinstance(registration.get("consultation_modes", profile.get("consultation_modes", [])), list) else [],
        "consultation_fee": str(registration.get("consultation_fee") or profile.get("consultation_fee") or ""),
        "availability_note": str(registration.get("availability_note") or ""),
    }
    errors = []
    edit_mode = request.method == "POST" or request.args.get("edit") == "1"

    if request.method == "POST":
        if not validate_csrf_token(request.form.get("csrf_token")):
            abort(400, description="Invalid CSRF token.")
        for field, value in tuple(form_values.items()):
            if isinstance(value, str):
                request_field = "years_experience" if field == "experience" and "years_experience" in request.form else field
                form_values[field] = request.form.get(request_field, value).strip()
        for field in ("services", "animals_treated", "working_days", "consultation_modes"):
            if isinstance(form_values.get(field), list):
                form_values[field] = request.form.getlist(field)
        if not form_values["name"] or len(form_values["name"]) > 150:
            errors.append("Enter a full name of no more than 150 characters.")
        if form_values["gender"] not in {"Male", "Female", "Other"}:
            errors.append("Select a valid gender.")
        today = datetime.now().date()
        birth_date = None
        try:
            birth_date = datetime.strptime(form_values["dob"], "%Y-%m-%d").date()
            if birth_date.isoformat() != form_values["dob"] or birth_date > today:
                raise ValueError
        except ValueError:
            errors.append("Enter a valid date of birth that is not in the future.")
        if len(form_values["address"]) > 500 or len(form_values["city"]) > 100 or len(form_values["state"]) > 100 or len(form_values["pin_code"]) > 30:
            errors.append("Address fields exceed their allowed length.")
        if specialization_key and len(form_values["specialization"]) > 150:
            errors.append("Specialization must be 150 characters or fewer.")
        if experience_key and len(form_values["experience"]) > 100:
            errors.append("Experience must be 100 characters or fewer.")
        if has_professional_fields:
            registration_for_validation = dict(registration)
            registration_for_validation.update({
                "qualification": form_values["qualification"],
                "qualification_other": form_values["qualification_other"],
                "specialization": form_values["specialization"],
                "specialization_other": form_values["specialization_other"],
                "years_experience": form_values["experience"],
                "graduation_year": form_values["graduation_year"],
                "professional_designation": form_values["professional_designation"],
            })
            if registration.get("submitted_at"):
                errors.extend(_validate_veterinarian_registration_step(2, registration_for_validation, account))
        if has_clinic_fields:
            clinic_values = dict(registration)
            clinic_values.update({field: form_values[field] for field in (
                "practice_type", "clinic_name", "clinic_phone", "clinic_address",
                "clinic_city", "clinic_state", "clinic_postal_code",
            )})
            if registration.get("submitted_at"):
                errors.extend(_validate_veterinarian_registration_step(3, clinic_values, account))
        if has_service_fields:
            service_values = dict(registration)
            service_values.update({
                "services": form_values["services"],
                "service_other": form_values["service_other"],
                "animals_treated": form_values["animals_treated"],
                "working_days": form_values["working_days"],
                "availability_start": form_values["availability_start"],
                "availability_end": form_values["availability_end"],
                "consultation_modes": form_values["consultation_modes"],
                "consultation_fee": form_values["consultation_fee"],
                "availability_note": form_values["availability_note"],
            })
            if registration.get("submitted_at"):
                errors.extend(_validate_veterinarian_registration_step(4, service_values, account))

        if registration.get("verification_status") == "Verified":
            for field in (
                "qualification", "qualification_other", "specialization", "specialization_other",
                "graduation_year", "professional_designation",
            ):
                if form_values[field] != str(registration.get(field) or ""):
                    errors.append("Verified professional credentials cannot be changed here.")

        if not errors:
            conn = get_db_connection()
            try:
                conn.execute("BEGIN IMMEDIATE")
                collision = conn.execute(
                    "SELECT 1 FROM users WHERE normalized_name = ? AND id != ?",
                    (form_values["name"].strip().lower(), veterinarian["id"]),
                ).fetchone()
                if collision:
                    errors.append("That full name is already used by another account.")
                else:
                    updated_profile = dict(profile)
                    updated_profile.update({
                        "name": form_values["name"],
                        "gender": form_values["gender"],
                        "dob": form_values["dob"],
                        "age": max(0, today.year - birth_date.year - ((today.month, today.day) < (birth_date.month, birth_date.day))),
                        "address": form_values["address"],
                        "city": form_values["city"],
                        "state": form_values["state"],
                        "pin_code": form_values["pin_code"],
                    })
                    if specialization_key:
                        if specialization_key in registration:
                            registration[specialization_key] = form_values["specialization"]
                        else:
                            updated_profile[specialization_key] = form_values["specialization"]
                    if experience_key:
                        if experience_key in registration:
                            registration[experience_key] = form_values["experience"]
                        else:
                            updated_profile[experience_key] = form_values["experience"]
                    credential_fields = (
                        "qualification", "qualification_other", "specialization", "specialization_other",
                        "graduation_year", "professional_designation",
                    )
                    changed_credentials = any(
                        registration.get(field) != form_values.get(field)
                        for field in credential_fields
                        if field in registration or registration.get("submitted_at")
                    )
                    if registration:
                        updated_registration = dict(registration)
                        updated_registration.update({
                            "full_name": form_values["name"],
                            "gender": form_values["gender"],
                            "dob": form_values["dob"],
                            "address": form_values["address"],
                            "city": form_values["city"],
                            "state": form_values["state"],
                            "pin_code": form_values["pin_code"],
                        })
                        if has_professional_fields:
                            updated_registration.update({
                                "qualification": form_values["qualification"],
                                "qualification_other": form_values["qualification_other"],
                                "specialization": form_values["specialization"],
                                "specialization_other": form_values["specialization_other"],
                                "years_experience": form_values["experience"],
                                "graduation_year": form_values["graduation_year"],
                                "professional_designation": form_values["professional_designation"],
                            })
                        if has_clinic_fields:
                            updated_registration.update({field: form_values[field] for field in (
                                "practice_type", "clinic_name", "clinic_phone", "clinic_address",
                                "clinic_city", "clinic_state", "clinic_postal_code",
                            )})
                        if has_service_fields:
                            updated_registration.update({
                                "services": form_values["services"],
                                "service_other": form_values["service_other"],
                                "animals_treated": form_values["animals_treated"],
                                "working_days": form_values["working_days"],
                                "availability_start": form_values["availability_start"],
                                "availability_end": form_values["availability_end"],
                                "consultation_modes": form_values["consultation_modes"],
                                "consultation_fee": form_values["consultation_fee"],
                                "availability_note": form_values["availability_note"],
                            })
                        if has_professional_fields:
                            qualification_value = form_values["qualification_other"] if form_values["qualification"] == "Other" else form_values["qualification"]
                            specialization_value = form_values["specialization_other"] if form_values["specialization"] == "Other" else form_values["specialization"]
                            if qualification_value:
                                updated_profile["qualification"] = qualification_value
                            if specialization_value:
                                updated_profile["specialization"] = specialization_value
                            updated_profile["years_of_experience"] = form_values["experience"]
                            updated_profile["graduation_year"] = form_values["graduation_year"]
                            updated_profile["professional_designation"] = form_values["professional_designation"]
                            updated_profile["council_registration_number"] = updated_registration.get("council_registration_number", profile.get("council_registration_number", ""))
                            updated_profile["issuing_council"] = updated_registration.get("issuing_council", profile.get("issuing_council", ""))
                        if has_clinic_fields:
                            updated_profile.update({
                                field: form_values[field]
                                for field in (
                                    "practice_type", "clinic_name", "clinic_phone", "clinic_address",
                                    "clinic_city", "clinic_state", "clinic_postal_code",
                                )
                            })
                            updated_profile["clinic_location"] = form_values["clinic_address"]
                        if has_service_fields:
                            updated_profile["services"] = form_values["services"]
                            updated_profile["animals_treated"] = form_values["animals_treated"]
                            updated_profile["availability"] = {
                                "working_days": form_values["working_days"],
                                "start_time": form_values["availability_start"],
                                "end_time": form_values["availability_end"],
                            }
                            updated_profile["consultation_modes"] = form_values["consultation_modes"]
                            updated_profile["consultation_fee"] = form_values["consultation_fee"]
                        updated_profile["veterinarian_registration"] = updated_registration
                    cursor = conn.execute(
                        """
                        UPDATE users
                        SET name = ?, normalized_name = ?, profile = ?
                        WHERE id = ? AND lower(selected_role) = ?
                        """,
                        (
                            form_values["name"],
                            form_values["name"].strip().lower(),
                            json.dumps(updated_profile),
                            veterinarian["id"],
                            "veterinarian",
                        ),
                    )
                    if cursor.rowcount != 1:
                        conn.rollback()
                        abort(404)
                    conn.commit()
            except sqlite3.Error:
                conn.rollback()
                current_app.logger.exception("Unable to update veterinarian profile")
                errors.append("Your profile could not be saved. Please try again.")
            finally:
                conn.close()

            if not errors:
                updated_user = dict(session.get("user") or {})
                updated_user["name"] = form_values["name"]
                session["user"] = updated_user
                session["profile"] = updated_profile
                flash("Your profile has been updated.", "success")
                return redirect(url_for("auth.veterinarian_profile"))

    qualification_value = registration.get("qualification_other") if registration.get("qualification") == "Other" else registration.get("qualification")
    specialization_value = registration.get("specialization_other") if registration.get("specialization") == "Other" else registration.get("specialization")
    optional_professional = []
    for label, value in (
        ("Veterinary qualification", qualification_value or profile.get("qualification")),
        ("Specialization", specialization_value or profile.get("specialization") or profile.get("speciality") or profile.get("specialized_in")),
        ("Years of experience", registration.get("years_experience") or profile.get("years_of_experience") or profile.get("experience")),
        ("Year of graduation", registration.get("graduation_year") or profile.get("graduation_year")),
        ("Professional designation", registration.get("professional_designation") or profile.get("professional_designation")),
        ("Veterinary registration/license number", registration.get("council_registration_number") or profile.get("council_registration_number") or profile.get("license_number") or profile.get("registration_number")),
        ("Issuing veterinary council/state", registration.get("issuing_council") or profile.get("issuing_council")),
    ):
        if value not in (None, ""):
            optional_professional.append({"label": label, "value": value})

    optional_clinic = []
    for label, value in (
        ("Practice type", registration.get("practice_type") or profile.get("practice_type")),
        ("Clinic/practice name", registration.get("clinic_name") or profile.get("clinic_name") or profile.get("practice_name")),
        ("Clinic contact number", registration.get("clinic_phone") or profile.get("clinic_phone")),
        ("Clinic address", registration.get("clinic_address") or profile.get("clinic_address")),
        ("Clinic location", profile.get("clinic_location")),
        ("Clinic city", registration.get("clinic_city") or profile.get("clinic_city")),
        ("Clinic state", registration.get("clinic_state") or profile.get("clinic_state")),
        ("Clinic postal code", registration.get("clinic_postal_code") or profile.get("clinic_postal_code")),
    ):
        if value not in (None, ""):
            optional_clinic.append({"label": label, "value": value})

    verification_status = registration.get("verification_status") or profile.get("account_status") or profile.get("status")
    registration_files = registration.get("files") if isinstance(registration.get("files"), dict) else {}
    old_verification = profile.get("verification")
    old_files = old_verification.get("files") if isinstance(old_verification, dict) and isinstance(old_verification.get("files"), dict) else {}
    profile_photo_file = registration_files.get("profile_photo")
    certificate_file = registration_files.get("registration_certificate")
    if not isinstance(profile_photo_file, dict) and old_files.get("profile_photo"):
        profile_photo_file = {"filename": os.path.basename(str(old_files["profile_photo"]))}
    if isinstance(registration_files.get("profile_photo"), dict):
        profile_photo = url_for("auth.veterinarian_registration_document", document_type="profile_photo")
    else:
        legacy_photo = old_files.get("profile_photo") if isinstance(old_files, dict) else None
        profile_photo = legacy_photo if isinstance(legacy_photo, str) and legacy_photo.startswith("/static/uploads/") and ".." not in legacy_photo else None
    certificate_url = (
        url_for("auth.veterinarian_registration_document", document_type="registration_certificate")
        if isinstance(certificate_file, dict)
        else None
    )
    has_service_fields = bool(registration.get("submitted_at") or any(
        key in registration or key in profile
        for key in ("services", "animals_treated", "working_days", "consultation_modes", "consultation_fee")
    ))
    profile_availability = profile.get("availability") if isinstance(profile.get("availability"), dict) else {}
    availability_summary = {
        "services": registration.get("services", profile.get("services", [])),
        "animals_treated": registration.get("animals_treated", profile.get("animals_treated", [])),
        "working_days": registration.get("working_days", profile_availability.get("working_days", [])),
        "start_time": registration.get("availability_start", profile_availability.get("start_time", "")),
        "end_time": registration.get("availability_end", profile_availability.get("end_time", "")),
        "consultation_modes": registration.get("consultation_modes", profile.get("consultation_modes", [])),
        "consultation_fee": registration.get("consultation_fee", profile.get("consultation_fee", "")),
        "availability_note": registration.get("availability_note", ""),
    }

    profile_view = {
        "gender": profile.get("gender"),
        "dob": profile.get("dob"),
        "age": profile.get("age"),
        "address": profile.get("address"),
        "city": profile.get("city"),
        "state": profile.get("state"),
        "pin_code": profile.get("pin_code"),
    }
    return render_template(
        "veterinarian_profile.html",
        user={"name": account["name"]},
        account={
            "name": account["name"],
            "email": account["email"],
            "phone": account["phone"],
            "selected_role": account["selected_role"],
        },
        profile=profile_view,
        optional_professional=optional_professional,
        optional_clinic=optional_clinic,
        form_values=form_values,
        specialization_key=specialization_key,
        experience_key=experience_key,
        qualification_options=VET_QUALIFICATIONS,
        specialization_options=VET_SPECIALIZATIONS,
        practice_types=VET_PRACTICE_TYPES,
        service_options=VET_SERVICES,
        animal_options=VET_ANIMALS,
        working_day_options=VET_WORKING_DAYS,
        consultation_mode_options=VET_CONSULTATION_MODES,
        has_professional_fields=has_professional_fields,
        has_clinic_fields=has_clinic_fields,
        has_service_fields=has_service_fields,
        registration_submitted=bool(registration.get("submitted_at")),
        registration=registration,
        availability_summary=availability_summary,
        edit_mode=edit_mode,
        errors=errors,
        today=datetime.now().date().isoformat(),
        profile_photo=profile_photo,
        certificate_url=certificate_url,
        profile_photo_filename=profile_photo_file.get("filename") if isinstance(profile_photo_file, dict) else None,
        certificate_filename=certificate_file.get("filename") if isinstance(certificate_file, dict) else None,
        verification_status=verification_status,
        csrf_token=generate_csrf_token(),
    )


@auth_bp.route("/veterinarian-hub/my-profile/document/<document_type>")
def veterinarian_registration_document(document_type):
    denied = require_session_role("Veterinarian")
    if denied:
        return denied
    if document_type not in {"profile_photo", "registration_certificate"}:
        abort(404)
    veterinarian = get_current_db_user()
    if not veterinarian:
        abort(403)
    conn = get_db_connection()
    try:
        row = conn.execute(
            "SELECT profile FROM users WHERE id = ? AND lower(selected_role) = ?",
            (veterinarian["id"], "veterinarian"),
        ).fetchone()
    finally:
        conn.close()
    if not row:
        abort(404)
    profile = _profile_from_row(row)
    registration = profile.get("veterinarian_registration")
    if not isinstance(registration, dict):
        abort(404)
    file_path, download_name = _veterinarian_upload_path(registration, document_type)
    extension = os.path.splitext(file_path)[1].lower()
    mimetype = "application/pdf" if extension == ".pdf" else "image/png" if extension == ".png" else "image/jpeg"
    return send_file(
        file_path,
        mimetype=mimetype,
        as_attachment=document_type == "registration_certificate",
        download_name=download_name,
    )


@auth_bp.route("/veterinarian-hub/<module>")
def veterinarian_hub_module(module):
    denied = require_session_role("Veterinarian")
    if denied:
        return denied
    modules = {
        "notifications": "Notifications",
        "my-profile": "My Profile",
    }
    if module not in modules:
        abort(404)
    veterinarian = get_current_db_user()
    if not veterinarian:
        abort(403)
    return render_template(
        "veterinarian_hub_placeholder.html",
        user={"name": veterinarian["name"]},
        module_title=modules[module],
    )


def _veterinarian_accessible_pets(conn, veterinarian_id):
    return conn.execute(
        """
        SELECT DISTINCT p.id, p.name, p.pet_type, p.description, p.image_path
        FROM pets AS p
        JOIN appointments AS a ON a.pet_id = p.id
        WHERE a.veterinarian_id = ?
        ORDER BY p.name, p.id
        """,
        (veterinarian_id,),
    ).fetchall()


def _medical_record_values(source, pet_id=""):
    return {
        "pet_id": str(source.get("pet_id", pet_id) or ""),
        "consultation_date": str(source.get("consultation_date", datetime.now().date().isoformat()) or ""),
        "reason": str(source.get("reason", "") or "").strip(),
        "diagnosis": str(source.get("diagnosis", "") or "").strip(),
        "treatment": str(source.get("treatment", "") or "").strip(),
        "notes": str(source.get("notes", "") or "").strip(),
        "follow_up_date": str(source.get("follow_up_date", "") or ""),
    }


def _validate_medical_record_values(values):
    errors = []
    consultation_date = None
    if not values["consultation_date"]:
        errors.append("Consultation date is required.")
    else:
        try:
            consultation_date = datetime.strptime(values["consultation_date"], "%Y-%m-%d").date()
            if consultation_date.isoformat() != values["consultation_date"] or consultation_date > datetime.now().date():
                raise ValueError
        except ValueError:
            consultation_date = None
            errors.append("Enter a valid consultation date that is not in the future.")
    if not values["reason"] or len(values["reason"]) > 500:
        errors.append("Enter a reason or symptoms of no more than 500 characters.")
    if not values["diagnosis"] or len(values["diagnosis"]) > 2000:
        errors.append("Enter a diagnosis of no more than 2000 characters.")
    if len(values["treatment"]) > 2000:
        errors.append("Treatment must be 2000 characters or fewer.")
    if len(values["notes"]) > 4000:
        errors.append("Notes must be 4000 characters or fewer.")
    if values["follow_up_date"]:
        try:
            follow_up_date = datetime.strptime(values["follow_up_date"], "%Y-%m-%d").date()
            if follow_up_date.isoformat() != values["follow_up_date"]:
                raise ValueError
            if consultation_date and follow_up_date < consultation_date:
                errors.append("Follow-up date cannot be before the consultation date.")
        except ValueError:
            errors.append("Enter a valid follow-up date.")
    return errors


def _render_veterinarian_medical_records(
    veterinarian,
    search_query="",
    selected_pet_id=None,
    values=None,
    form_open=False,
    editing_record=None,
    errors=None,
):
    conn = get_db_connection()
    try:
        all_pet_rows = _veterinarian_accessible_pets(conn, veterinarian["id"])
        all_pets = [dict(row) for row in all_pet_rows]
        eligible_ids = {pet["id"] for pet in all_pets}
        if selected_pet_id not in eligible_ids:
            selected_pet_id = None
        query = search_query.casefold()
        pets = [
            pet for pet in all_pets
            if not query or query in f"{pet['name']} {pet['pet_type']} {pet['id']}".casefold()
        ]
        if selected_pet_id and not any(pet["id"] == selected_pet_id for pet in pets):
            pets.extend(pet for pet in all_pets if pet["id"] == selected_pet_id)

        selected_pet = next((pet for pet in all_pets if pet["id"] == selected_pet_id), None)
        records = []
        if selected_pet:
            rows = conn.execute(
                """
                SELECT r.id, r.pet_id, r.veterinarian_id, r.consultation_date,
                       r.reason, r.diagnosis, r.treatment, r.notes, r.follow_up_date,
                       r.created_at, r.updated_at,
                       COALESCE(u.name, 'Former veterinarian') AS veterinarian_name
                FROM medical_records AS r
                LEFT JOIN users AS u ON u.id = r.veterinarian_id
                WHERE r.pet_id = ?
                ORDER BY r.consultation_date DESC, r.created_at DESC, r.id DESC
                """,
                (selected_pet_id,),
            ).fetchall()
            records = [dict(row) for row in rows]
    finally:
        conn.close()

    for pet in pets:
        pet["image_exists"] = os.path.isfile(os.path.join(current_app.static_folder, pet["image_path"]))
    if selected_pet:
        selected_pet["image_exists"] = os.path.isfile(
            os.path.join(current_app.static_folder, selected_pet["image_path"])
        )
    if values is None:
        values = _medical_record_values({}, selected_pet_id or "")
    return render_template(
        "veterinarian_medical_records.html",
        user={"name": veterinarian["name"]},
        pets=pets,
        has_eligible_pets=bool(all_pets),
        search_query=search_query,
        selected_pet=selected_pet,
        records=records,
        form_values=values,
        form_open=form_open,
        editing_record=editing_record,
        errors=errors or [],
        veterinarian_id=veterinarian["id"],
        today=datetime.now().date().isoformat(),
        csrf_token=generate_csrf_token(),
    )


@auth_bp.route("/veterinarian-hub/medical-records", methods=["GET", "POST"])
def veterinarian_medical_records():
    denied = require_session_role("Veterinarian")
    if denied:
        return denied
    veterinarian = get_current_db_user()
    if not veterinarian:
        abort(403)

    search_query = request.args.get("q", "").strip() if request.method == "GET" else ""
    values = _medical_record_values(request.form) if request.method == "POST" else None
    requested_pet_id = request.form.get("pet_id", type=int) if request.method == "POST" else request.args.get("pet_id", type=int)
    selected_pet_id = requested_pet_id
    errors = []
    if request.method == "POST":
        if not validate_csrf_token(request.form.get("csrf_token")):
            abort(400, description="Invalid CSRF token.")
        if not requested_pet_id:
            errors.append("Select a pet assigned to you through an appointment.")
        errors.extend(_validate_medical_record_values(values))
        if not errors:
            conn = get_db_connection()
            try:
                conn.execute("BEGIN IMMEDIATE")
                assigned_pet = conn.execute(
                    """
                    SELECT p.id FROM pets AS p
                    WHERE p.id = ? AND EXISTS (
                        SELECT 1 FROM appointments AS a
                        WHERE a.pet_id = p.id AND a.veterinarian_id = ?
                    )
                    """,
                    (requested_pet_id, veterinarian["id"]),
                ).fetchone()
                if not assigned_pet:
                    errors.append("That pet is not available in your assigned appointments.")
                else:
                    conn.execute(
                        """
                        INSERT INTO medical_records
                            (pet_id, veterinarian_id, consultation_date, reason,
                             diagnosis, treatment, notes, follow_up_date)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            requested_pet_id,
                            veterinarian["id"],
                            values["consultation_date"],
                            values["reason"],
                            values["diagnosis"],
                            values["treatment"],
                            values["notes"],
                            values["follow_up_date"] or None,
                        ),
                    )
                    conn.commit()
            except sqlite3.Error:
                conn.rollback()
                current_app.logger.exception("Unable to create veterinarian medical record")
                errors.append("The medical record could not be saved. Please try again.")
            finally:
                conn.close()
        if not errors:
            flash("Medical record saved.", "success")
            return redirect(url_for("auth.veterinarian_medical_records", pet_id=requested_pet_id))

    return _render_veterinarian_medical_records(
        veterinarian,
        search_query=search_query,
        selected_pet_id=selected_pet_id,
        values=values,
        form_open=(request.args.get("add") == "1" if request.method == "GET" else True),
        errors=errors,
    )


@auth_bp.route("/veterinarian-hub/medical-records/<int:record_id>/edit", methods=["GET", "POST"])
def edit_veterinarian_medical_record(record_id):
    denied = require_session_role("Veterinarian")
    if denied:
        return denied
    veterinarian = get_current_db_user()
    if not veterinarian:
        abort(403)

    conn = get_db_connection()
    errors = []
    try:
        row = conn.execute(
            """
            SELECT r.* FROM medical_records AS r
            WHERE r.id = ? AND r.veterinarian_id = ?
            """,
            (record_id, veterinarian["id"]),
        ).fetchone()
        if not row:
            abort(404)
        editing_record = dict(row)
        values = _medical_record_values(editing_record)
        if request.method == "POST":
            if not validate_csrf_token(request.form.get("csrf_token")):
                abort(400, description="Invalid CSRF token.")
            values = _medical_record_values(request.form, editing_record["pet_id"])
            errors.extend(_validate_medical_record_values(values))
            if not errors:
                cursor = conn.execute(
                    """
                    UPDATE medical_records
                    SET consultation_date = ?, reason = ?, diagnosis = ?, treatment = ?,
                        notes = ?, follow_up_date = ?, updated_at = CURRENT_TIMESTAMP
                    WHERE id = ? AND veterinarian_id = ?
                    """,
                    (
                        values["consultation_date"],
                        values["reason"],
                        values["diagnosis"],
                        values["treatment"],
                        values["notes"],
                        values["follow_up_date"] or None,
                        record_id,
                        veterinarian["id"],
                    ),
                )
                if cursor.rowcount != 1:
                    conn.rollback()
                    abort(404)
                conn.commit()
    except sqlite3.Error:
        conn.rollback()
        current_app.logger.exception("Unable to update veterinarian medical record")
        abort(500, description="The medical record could not be updated.")
    finally:
        conn.close()

    if request.method == "POST" and not errors:
        flash("Medical record updated.", "success")
        return redirect(url_for("auth.veterinarian_medical_records", pet_id=editing_record["pet_id"]))
    return _render_veterinarian_medical_records(
        veterinarian,
        selected_pet_id=editing_record["pet_id"],
        values=values,
        form_open=True,
        editing_record=editing_record,
        errors=errors,
    )


def _vaccination_record_values(source):
    return {
        "vaccine_name": str(source.get("vaccine_name", "") or "").strip(),
        "vaccination_date": str(source.get("vaccination_date", "") or ""),
        "next_due_date": str(source.get("next_due_date", "") or ""),
        "batch_number": str(source.get("batch_number", "") or "").strip(),
        "dosage_notes": str(source.get("dosage_notes", "") or "").strip(),
        "notes": str(source.get("notes", "") or "").strip(),
    }


def _validate_vaccination_record_values(values):
    errors = []
    vaccination_date = None
    if not values["vaccine_name"] or len(values["vaccine_name"]) > 150:
        errors.append("Enter a vaccine name of no more than 150 characters.")
    if not values["vaccination_date"]:
        errors.append("Vaccination date is required.")
    else:
        try:
            vaccination_date = datetime.strptime(values["vaccination_date"], "%Y-%m-%d").date()
            if vaccination_date.isoformat() != values["vaccination_date"] or vaccination_date > datetime.now().date():
                raise ValueError
        except ValueError:
            vaccination_date = None
            errors.append("Enter a valid vaccination date that is not in the future.")
    if values["next_due_date"]:
        try:
            next_due_date = datetime.strptime(values["next_due_date"], "%Y-%m-%d").date()
            if next_due_date.isoformat() != values["next_due_date"]:
                raise ValueError
            if vaccination_date and next_due_date < vaccination_date:
                errors.append("Next due date cannot be earlier than the vaccination date.")
        except ValueError:
            errors.append("Enter a valid next due date.")
    if len(values["batch_number"]) > 120:
        errors.append("Batch number must be 120 characters or fewer.")
    if len(values["dosage_notes"]) > 2000:
        errors.append("Dosage notes must be 2000 characters or fewer.")
    if len(values["notes"]) > 2000:
        errors.append("Additional notes must be 2000 characters or fewer.")
    return errors


def _render_veterinarian_vaccination_records(
    veterinarian,
    search_query="",
    selected_pet_id=None,
    values=None,
    form_open=False,
    editing_record=None,
    errors=None,
):
    conn = get_db_connection()
    try:
        all_pets = [dict(row) for row in _veterinarian_accessible_pets(conn, veterinarian["id"])]
        eligible_ids = {pet["id"] for pet in all_pets}
        if selected_pet_id not in eligible_ids:
            selected_pet_id = None
        search = search_query.casefold()
        pets = [
            pet for pet in all_pets
            if not search or search in f"{pet['name']} {pet['pet_type']} {pet['id']}".casefold()
        ]
        if selected_pet_id and not any(pet["id"] == selected_pet_id for pet in pets):
            pets.extend(pet for pet in all_pets if pet["id"] == selected_pet_id)
        selected_pet = next((pet for pet in all_pets if pet["id"] == selected_pet_id), None)
        records = []
        if selected_pet:
            rows = conn.execute(
                """
                SELECT vr.id, vr.pet_id, vr.veterinarian_id, vr.vaccine_name,
                       vr.vaccination_date, vr.next_due_date, vr.batch_number,
                       vr.dosage_notes, vr.notes, vr.created_at, vr.updated_at,
                       COALESCE(u.name, 'Former veterinarian') AS veterinarian_name
                FROM vaccination_records AS vr
                LEFT JOIN users AS u ON u.id = vr.veterinarian_id
                WHERE vr.pet_id = ?
                ORDER BY vr.vaccination_date DESC, vr.created_at DESC, vr.id DESC
                """,
                (selected_pet_id,),
            ).fetchall()
            records = [dict(row) for row in rows]
    finally:
        conn.close()

    if values is None:
        values = _vaccination_record_values({})
    return render_template(
        "veterinarian_vaccination_records.html",
        user={"name": veterinarian["name"]},
        pets=pets,
        has_eligible_pets=bool(all_pets),
        search_query=search_query,
        selected_pet=selected_pet,
        records=records,
        form_values=values,
        form_open=form_open,
        editing_record=editing_record,
        errors=errors or [],
        veterinarian_id=veterinarian["id"],
        today=datetime.now().date().isoformat(),
        csrf_token=generate_csrf_token(),
    )


@auth_bp.route("/veterinarian-hub/vaccination-records", methods=["GET", "POST"])
def veterinarian_vaccination_records():
    denied = require_session_role("Veterinarian")
    if denied:
        return denied
    veterinarian = get_current_db_user()
    if not veterinarian:
        abort(403)

    search_query = request.args.get("q", "").strip() if request.method == "GET" else ""
    values = _vaccination_record_values(request.form) if request.method == "POST" else None
    requested_pet_id = request.form.get("pet_id", type=int) if request.method == "POST" else request.args.get("pet_id", type=int)
    selected_pet_id = requested_pet_id
    errors = []
    if request.method == "POST":
        if not validate_csrf_token(request.form.get("csrf_token")):
            abort(400, description="Invalid CSRF token.")
        if not requested_pet_id:
            errors.append("Select a pet assigned to you through an appointment.")
        errors.extend(_validate_vaccination_record_values(values))
        if not errors:
            conn = get_db_connection()
            try:
                conn.execute("BEGIN IMMEDIATE")
                assigned_pet = conn.execute(
                    """
                    SELECT p.id FROM pets AS p
                    WHERE p.id = ? AND EXISTS (
                        SELECT 1 FROM appointments AS a
                        WHERE a.pet_id = p.id AND a.veterinarian_id = ?
                    )
                    """,
                    (requested_pet_id, veterinarian["id"]),
                ).fetchone()
                if not assigned_pet:
                    errors.append("That pet is not available in your assigned appointments.")
                else:
                    conn.execute(
                        """
                        INSERT INTO vaccination_records
                            (pet_id, veterinarian_id, vaccine_name, vaccination_date,
                             next_due_date, batch_number, dosage_notes, notes)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            requested_pet_id,
                            veterinarian["id"],
                            values["vaccine_name"],
                            values["vaccination_date"],
                            values["next_due_date"] or None,
                            values["batch_number"] or None,
                            values["dosage_notes"],
                            values["notes"],
                        ),
                    )
                    conn.commit()
            except sqlite3.Error:
                conn.rollback()
                current_app.logger.exception("Unable to create veterinarian vaccination record")
                errors.append("The vaccination record could not be saved. Please try again.")
            finally:
                conn.close()
        if not errors:
            flash("Vaccination record saved.", "success")
            return redirect(url_for("auth.veterinarian_vaccination_records", pet_id=requested_pet_id))

    return _render_veterinarian_vaccination_records(
        veterinarian,
        search_query=search_query,
        selected_pet_id=selected_pet_id,
        values=values,
        form_open=(request.args.get("add") == "1" if request.method == "GET" else True),
        errors=errors,
    )


@auth_bp.route("/veterinarian-hub/vaccination-records/<int:record_id>/edit", methods=["GET", "POST"])
def edit_veterinarian_vaccination_record(record_id):
    denied = require_session_role("Veterinarian")
    if denied:
        return denied
    veterinarian = get_current_db_user()
    if not veterinarian:
        abort(403)

    conn = get_db_connection()
    errors = []
    try:
        row = conn.execute(
            """
            SELECT vr.* FROM vaccination_records AS vr
            WHERE vr.id = ? AND vr.veterinarian_id = ?
              AND EXISTS (
                  SELECT 1 FROM appointments AS a
                  WHERE a.pet_id = vr.pet_id AND a.veterinarian_id = ?
              )
            """,
            (record_id, veterinarian["id"], veterinarian["id"]),
        ).fetchone()
        if not row:
            abort(404)
        editing_record = dict(row)
        values = _vaccination_record_values(editing_record)
        if request.method == "POST":
            if not validate_csrf_token(request.form.get("csrf_token")):
                abort(400, description="Invalid CSRF token.")
            values = _vaccination_record_values(request.form)
            errors.extend(_validate_vaccination_record_values(values))
            if not errors:
                cursor = conn.execute(
                    """
                    UPDATE vaccination_records
                    SET vaccine_name = ?, vaccination_date = ?, next_due_date = ?,
                        batch_number = ?, dosage_notes = ?, notes = ?,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = ? AND veterinarian_id = ?
                      AND EXISTS (
                          SELECT 1 FROM appointments AS a
                          WHERE a.pet_id = vaccination_records.pet_id
                            AND a.veterinarian_id = ?
                      )
                    """,
                    (
                        values["vaccine_name"],
                        values["vaccination_date"],
                        values["next_due_date"] or None,
                        values["batch_number"] or None,
                        values["dosage_notes"],
                        values["notes"],
                        record_id,
                        veterinarian["id"],
                        veterinarian["id"],
                    ),
                )
                if cursor.rowcount != 1:
                    conn.rollback()
                    abort(404)
                conn.commit()
    except sqlite3.Error:
        conn.rollback()
        current_app.logger.exception("Unable to update veterinarian vaccination record")
        abort(500, description="The vaccination record could not be updated.")
    finally:
        conn.close()

    if request.method == "POST" and not errors:
        flash("Vaccination record updated.", "success")
        return redirect(url_for("auth.veterinarian_vaccination_records", pet_id=editing_record["pet_id"]))
    return _render_veterinarian_vaccination_records(
        veterinarian,
        selected_pet_id=editing_record["pet_id"],
        values=values,
        form_open=True,
        editing_record=editing_record,
        errors=errors,
    )


@auth_bp.route("/my-profile", methods=["GET", "POST"])
def my_profile():
    user = session.get("user")
    if not user:
        return redirect(url_for("auth.login"))

    db_user = get_current_db_user()
    session_profile = session.get("profile") or {}
    if not isinstance(session_profile, dict):
        session_profile = {}
    session_role = (session.get("selected_role") or session_profile.get("selected_role") or "").casefold()
    db_role = (db_user.get("selected_role") or "").casefold() if db_user else ""
    if db_role == "adopter" or session_role == "adopter":
        denied = require_session_role("Adopter")
        if denied:
            return denied
        adopter = get_current_db_user()
        if not adopter:
            abort(403)

        conn = get_db_connection()
        try:
            account = conn.execute(
                "SELECT id, name, email, phone, selected_role, password_hash, profile FROM users WHERE id = ? AND lower(selected_role) = ?",
                (adopter["id"], "adopter"),
            ).fetchone()
        finally:
            conn.close()
        if not account:
            abort(404)

        profile = _profile_from_row(account)
        preferences = profile.get("adoption_preferences")
        if not isinstance(preferences, dict):
            preferences = {}
        lifestyle = profile.get("lifestyle")
        if not isinstance(lifestyle, dict):
            lifestyle = {}
        verification = profile.get("verification")
        if not isinstance(verification, dict):
            verification = {}
        verification_files = verification.get("files")
        if not isinstance(verification_files, dict):
            verification_files = {}
        profile_photo = verification_files.get("profile_photo")
        if not isinstance(profile_photo, str) or not profile_photo.startswith("/static/uploads/"):
            profile_photo = None

        form_values = {
            "name": account["name"] or "",
            "gender": profile.get("gender") or "",
            "dob": profile.get("dob") or "",
            "address": profile.get("address") or "",
            "city": profile.get("city") or "",
            "state": profile.get("state") or "",
            "pin_code": profile.get("pin_code") or "",
            "pet_type": preferences.get("pet_type") or "",
            "preferred_breed": preferences.get("preferred_breed") or "",
            "preferred_age": preferences.get("preferred_age") or "",
            "preferred_gender": preferences.get("preferred_gender") or lifestyle.get("preferred_gender") or "",
            "residence_type": lifestyle.get("residence_type") or "",
            "ownership": lifestyle.get("ownership") or "",
            "has_yard": lifestyle.get("has_yard") or "",
            "family_members": str(lifestyle.get("family_members") or ""),
            "has_children": lifestyle.get("has_children") or "",
            "other_pets": lifestyle.get("other_pets") or "",
            "time_available": lifestyle.get("time_available") or "",
            "activity_level": lifestyle.get("activity_level") or "",
            "experience": lifestyle.get("experience") or "",
        }
        errors = []
        edit_mode = request.method == "POST" or request.args.get("edit") == "1"
        today_date = datetime.now().date()

        if request.method == "POST":
            if not validate_csrf_token(request.form.get("csrf_token")):
                abort(400, description="Invalid CSRF token.")
            for field in form_values:
                form_values[field] = request.form.get(field, form_values[field]).strip()
            new_password = request.form.get("password", "")

            if not form_values["name"]:
                errors.append("Full name is required.")
            elif len(form_values["name"]) > 150:
                errors.append("Full name must be 150 characters or fewer.")
            if form_values["gender"] not in {"Male", "Female", "Other"}:
                errors.append("Select a valid gender.")
            try:
                birth_date = datetime.strptime(form_values["dob"], "%Y-%m-%d").date()
                if birth_date.isoformat() != form_values["dob"] or birth_date > today_date:
                    raise ValueError
            except ValueError:
                errors.append("Enter a valid date of birth that is not in the future.")
            if form_values["pet_type"] not in {pet["name"] for pet in PREFERRED_PET_TYPES}:
                errors.append("Select a valid preferred pet type.")
            if form_values["preferred_age"] not in {"", "baby", "young", "adult", "senior"}:
                errors.append("Select a valid preferred pet age.")
            if form_values["preferred_gender"] not in {"", "male", "female"}:
                errors.append("Select a valid preferred pet gender.")
            if form_values["residence_type"] not in {"", "apartment", "house"}:
                errors.append("Select a valid residence type.")
            if form_values["ownership"] not in {"", "own", "rent"}:
                errors.append("Select a valid home ownership status.")
            for field, label in (("has_yard", "yard access"), ("has_children", "children at home"), ("other_pets", "other pets")):
                if form_values[field] not in {"", "yes", "no"}:
                    errors.append(f"Select a valid value for {label}.")
            if form_values["family_members"] and (
                not form_values["family_members"].isdigit()
                or int(form_values["family_members"]) < 1
            ):
                errors.append("Family members must be a whole number of at least one.")
            if form_values["activity_level"] not in {"", "low", "moderate", "high"}:
                errors.append("Select a valid activity level.")
            if form_values["experience"] not in {"", "beginner", "experienced"}:
                errors.append("Select a valid pet experience level.")
            if len(form_values["preferred_breed"]) > 100:
                errors.append("Preferred breed must be 100 characters or fewer.")
            if len(form_values["address"]) > 500 or len(form_values["city"]) > 100 or len(form_values["state"]) > 100 or len(form_values["pin_code"]) > 30:
                errors.append("Address fields exceed their allowed length.")
            if len(form_values["time_available"]) > 50:
                errors.append("Pet care time must be 50 characters or fewer.")

            if not errors:
                conn = get_db_connection()
                try:
                    collision = conn.execute(
                        "SELECT 1 FROM users WHERE normalized_name = ? AND id != ?",
                        (form_values["name"].strip().lower(), adopter["id"]),
                    ).fetchone()
                    if collision:
                        errors.append("That full name is already used by another account.")
                    else:
                        updated_profile = dict(profile)
                        updated_profile.update({
                            "name": form_values["name"],
                            "gender": form_values["gender"],
                            "dob": form_values["dob"],
                            "email": account["email"] or profile.get("email", ""),
                            "mobile": account["phone"] or profile.get("mobile", ""),
                            "age": max(0, today_date.year - birth_date.year - ((today_date.month, today_date.day) < (birth_date.month, birth_date.day))),
                            "address": form_values["address"],
                            "city": form_values["city"],
                            "state": form_values["state"],
                            "pin_code": form_values["pin_code"],
                        })
                        updated_preferences = dict(preferences)
                        updated_preferences.update({
                            "pet_type": form_values["pet_type"],
                            "preferred_breed": form_values["preferred_breed"],
                            "preferred_age": form_values["preferred_age"],
                            "preferred_gender": form_values["preferred_gender"],
                        })
                        updated_lifestyle = dict(lifestyle)
                        updated_lifestyle.update({
                            "residence_type": form_values["residence_type"],
                            "ownership": form_values["ownership"],
                            "has_yard": form_values["has_yard"],
                            "family_members": form_values["family_members"],
                            "has_children": form_values["has_children"],
                            "other_pets": form_values["other_pets"],
                            "time_available": form_values["time_available"],
                            "activity_level": form_values["activity_level"],
                            "experience": form_values["experience"],
                            "preferred_gender": form_values["preferred_gender"],
                        })
                        updated_profile["adoption_preferences"] = updated_preferences
                        updated_profile["lifestyle"] = updated_lifestyle
                        password_hash = account["password_hash"]
                        if new_password:
                            password_hash = generate_password_hash(new_password)
                            updated_profile["password_hash"] = password_hash
                        cursor = conn.execute(
                            """
                            UPDATE users
                            SET name = ?, normalized_name = ?, password_hash = ?, profile = ?
                            WHERE id = ? AND lower(selected_role) = ?
                            """,
                            (
                                form_values["name"],
                                form_values["name"].strip().lower(),
                                password_hash,
                                json.dumps(updated_profile),
                                adopter["id"],
                                "adopter",
                            ),
                        )
                        if cursor.rowcount != 1:
                            conn.rollback()
                            abort(404)
                        conn.commit()
                except sqlite3.Error:
                    conn.rollback()
                    current_app.logger.exception("Unable to update adopter profile")
                    errors.append("Your profile could not be saved. Please try again.")
                finally:
                    conn.close()

                if not errors:
                    session_user = dict(user)
                    session_user["name"] = form_values["name"]
                    session["user"] = session_user
                    session["profile"] = updated_profile
                    flash("Your profile has been updated.", "success")
                    return redirect(url_for("auth.my_profile"))

        verification_status = None
        if "agreed" in verification:
            verification_status = "Guidelines acknowledged" if verification["agreed"] else "Not acknowledged"
        account_view = {
            "name": account["name"],
            "email": account["email"],
            "phone": account["phone"],
            "selected_role": account["selected_role"],
        }
        profile_view = {
            field: profile.get(field)
            for field in ("gender", "dob", "age", "address", "city", "state", "pin_code")
        }
        preferences_view = {
            field: preferences.get(field)
            for field in ("pet_type", "preferred_breed", "preferred_age", "preferred_gender")
        }
        lifestyle_view = {
            field: lifestyle.get(field)
            for field in (
                "residence_type", "ownership", "has_yard", "family_members",
                "has_children", "other_pets", "time_available", "activity_level", "experience",
            )
        }
        return render_template(
            "adopter_profile.html",
            user=user,
            account=account_view,
            profile=profile_view,
            preferences=preferences_view,
            lifestyle=lifestyle_view,
            form_values=form_values,
            edit_mode=edit_mode,
            errors=errors,
            verification_status=verification_status,
            profile_photo=profile_photo,
            pet_types=PREFERRED_PET_TYPES,
            today=today_date.isoformat(),
            csrf_token=generate_csrf_token(),
        )

    profile = session.get("profile", {}) or {}
    if request.method == "POST":
        name = request.form.get("name", profile.get("name", user.get("name") if user else "")).strip()
        gender = request.form.get("gender", profile.get("gender", ""))
        dob = request.form.get("dob", profile.get("dob", ""))
        email = request.form.get("email", profile.get("email", "")).strip()
        mobile = request.form.get("mobile", profile.get("mobile", "")).strip()
        address = request.form.get("address", profile.get("address", "")).strip()
        city = request.form.get("city", profile.get("city", "")).strip()
        state = request.form.get("state", profile.get("state", "")).strip()
        pin_code = request.form.get("pin_code", profile.get("pin_code", "")).strip()
        password = request.form.get("password", "")
        preferred_breed = request.form.get("preferred_breed", profile.get("adoption_preferences", {}).get("preferred_breed", "")).strip()
        preferred_age = request.form.get("preferred_age", profile.get("adoption_preferences", {}).get("preferred_age", "")).strip()

        if password:
            profile["password_hash"] = generate_password_hash(password)

        profile.update({
            "name": name,
            "gender": gender,
            "dob": dob,
            "age": profile.get("age", ""),
            "email": email,
            "mobile": mobile,
            "address": address,
            "city": city,
            "state": state,
            "pin_code": pin_code,
        })

        profile.setdefault("adoption_preferences", {})
        profile["adoption_preferences"].update({
            "preferred_breed": preferred_breed,
            "preferred_age": preferred_age,
        })

        session["profile"] = profile
        persist_profile()
        flash("Your profile has been updated.", "success")
        return redirect(url_for("auth.my_profile"))

    return render_template("my_profile.html", user=user, profile=profile)


@auth_bp.route("/select-companion", methods=["GET", "POST"])
def select_companion():
    user = session.get("user")
    if not user:
        return redirect(url_for("auth.login"))

    if request.method == "POST":
        companion = request.form.get("companion", "")
        if companion not in {pet["name"] for pet in PREFERRED_PET_TYPES}:
            return redirect(url_for("auth.select_companion"))
        profile = session.get("profile", {})
        profile["companion"] = companion
        session["profile"] = profile
        session["role_selection_required"] = True
        return render_template("select_companion.html", show_success=True)

    return render_template("select_companion.html")


@auth_bp.route("/select-role/<role>")
def select_role(role):
    user = session.get("user")
    if not user:
        return redirect(url_for("auth.login"))
    valid_roles = {
        "adopter": "Adopter",
        "shelter": "Pet Shelter",
        "veterinarian": "Veterinarian",
    }

    if role not in valid_roles:
        return redirect(url_for("auth.dashboard"))

    selected_role = valid_roles[role]
    db_user = get_current_db_user()
    current_profile = session.get("profile")
    profile = dict(current_profile) if isinstance(current_profile, dict) else {}
    if (not db_user or (db_user.get("selected_role") or "").casefold() != selected_role.casefold()):
        if role == "shelter":
            profile.setdefault("shelter_registration", {
                "registration_complete": False,
                "registration_started_at": datetime.now().isoformat(timespec="seconds"),
            })
        elif role == "veterinarian":
            profile.setdefault("veterinarian_registration", {
                "last_completed_step": 0,
                "registration_started_at": datetime.now().isoformat(timespec="seconds"),
            })
    session["selected_role"] = selected_role
    profile["selected_role"] = selected_role
    session["profile"] = profile
    persist_profile()
    session.pop("role_selection_required", None)
    if role == "shelter":
        return redirect(url_for("auth.shelter_registration"))
    if role == "veterinarian":
        return redirect(url_for("auth.veterinarian_registration", step=1))
    return redirect(url_for("auth.create_profile"))


@auth_bp.route("/shelter-registration", methods=["GET", "POST"])
def shelter_registration():
    user = session.get("user")
    if not user:
        return redirect(url_for("auth.login"))
    denied = require_session_role("Pet Shelter", allow_registration=True)
    if denied:
        return denied

    saved_registration = session.get("shelter_registration")
    registration = dict(saved_registration) if isinstance(saved_registration, dict) else {}
    try:
        requested_step = int(request.form.get("current_step", 1)) if request.method == "POST" else int(request.args.get("step", 1))
    except (TypeError, ValueError):
        requested_step = 1
    step = max(1, min(6, requested_step))
    try:
        last_completed_step = int(registration.get("last_completed_step", 0))
    except (TypeError, ValueError):
        last_completed_step = 0
    last_completed_step = max(0, min(5, last_completed_step))
    first_incomplete_step = min(6, last_completed_step + 1)

    stored_user = get_stored_user(user.get("name", "")) if isinstance(user, dict) else None
    stored_profile = (stored_user or {}).get("profile")
    stored_profile = stored_profile if isinstance(stored_profile, dict) else {}
    shelter_registration_status = stored_profile.get("shelter_registration")
    registration_complete = bool(
        isinstance(shelter_registration_status, dict)
        and shelter_registration_status.get("registration_complete") is True
    )
    registered = request.args.get("registered") == "1" and registration_complete

    if registration_complete and not registered:
        if shelter_registration_status.get("verification_status") == "Approved":
            return redirect(url_for("auth.shelter_dashboard"))
        return redirect(url_for("auth.registration_status"))

    if registered:
        step = 6
    elif step > first_incomplete_step:
        return redirect(url_for("auth.shelter_registration", step=first_incomplete_step))

    errors = []

    if request.method == "POST":
        direction = request.form.get("direction", "next")
        if direction not in {"next", "back"}:
            abort(400)

        if step == 1:
            registration.update({
                "shelter_name": request.form.get("shelter_name", "").strip(),
                "shelter_type": request.form.get("shelter_type", "").strip(),
                "organization_id": request.form.get("organization_id", "").strip(),
                "pets_housed": request.form.get("pets_housed", "").strip(),
                "pet_types": request.form.getlist("pet_types"),
            })
            if direction == "next" and not registration["shelter_name"]:
                errors.append("Shelter name is required.")
            if direction == "next" and not registration["shelter_type"]:
                errors.append("Shelter type is required.")
            if direction == "next" and not registration["pets_housed"]:
                errors.append("Number of pets currently housed is required.")
            if direction == "next" and not registration["pet_types"]:
                errors.append("Select at least one pet type.")
        elif step == 2:
            registration.update({
                "contact_person": request.form.get("contact_person", "").strip(),
                "email": request.form.get("email", "").strip(),
                "mobile": request.form.get("mobile", "").strip(),
                "alternate_contact": request.form.get("alternate_contact", "").strip(),
            })
            if direction == "next" and not registration["contact_person"]:
                errors.append("Contact person name is required.")
            if direction == "next" and not registration["email"]:
                errors.append("Email address is required.")
            if direction == "next" and not registration["mobile"]:
                errors.append("Mobile number is required.")
        elif step == 3:
            registration.update({
                "address": request.form.get("address", "").strip(),
                "city": request.form.get("city", "").strip(),
                "state": request.form.get("state", "").strip(),
                "pin_code": request.form.get("pin_code", "").strip(),
                "location_link": request.form.get("location_link", "").strip(),
            })
            for field, label in (("address", "Full address"), ("city", "City"), ("state", "State"), ("pin_code", "PIN code")):
                if direction == "next" and not registration[field]:
                    errors.append(f"{label} is required.")
        elif step == 4:
            counts = {}
            for pet_type in ("dogs", "cats", "fish", "turtle"):
                value = request.form.get(pet_type, "0").strip() or "0"
                if direction == "next" and not value.isdigit():
                    errors.append(f"{pet_type.capitalize()} count must be a number.")
                counts[pet_type] = value
            registration["pet_counts"] = counts
        elif step == 5:
            upload_dir = os.path.join(current_app.root_path, "static", "uploads")
            os.makedirs(upload_dir, exist_ok=True)
            for field in ("registration_certificate", "representative_id", "address_proof", "shelter_photograph"):
                uploaded = request.files.get(field)
                if uploaded and uploaded.filename:
                    filename = secure_filename(uploaded.filename)
                    uploaded.save(os.path.join(upload_dir, filename))
                    registration[field] = url_for("static", filename=f"uploads/{filename}")
            for field, label in (("representative_id", "Owner / Representative ID proof"), ("address_proof", "Address proof")):
                if direction == "next" and not registration.get(field):
                    errors.append(f"{label} is required.")
        elif step == 6:
            registration.update({
                "account_email_mobile": request.form.get("account_email_mobile", "").strip(),
                "password": request.form.get("password", ""),
                "confirm_password": request.form.get("confirm_password", ""),
                "agreement_accuracy": request.form.get("agreement_accuracy") == "on",
                "agreement_guidelines": request.form.get("agreement_guidelines") == "on",
            })
            if direction == "next":
                errors.extend(_validate_shelter_registration(registration))

            if direction == "next" and not errors:
                stored_user = get_stored_user(user.get("name", ""))
                stored_profile = (stored_user or {}).get("profile")
                profile = dict(stored_profile) if isinstance(stored_profile, dict) else {}
                existing_profile = session.get("profile")
                if isinstance(existing_profile, dict):
                    profile.update(existing_profile)
                profile.update({
                    key: value
                    for key, value in registration.items()
                    if key not in {"password", "confirm_password", "last_completed_step"}
                })
                profile["password_hash"] = generate_password_hash(registration["password"])
                profile["selected_role"] = "Pet Shelter"
                verification = profile.get("verification")
                verification = dict(verification) if isinstance(verification, dict) else {}
                verification.update({
                    "registration_certificate": registration.get("registration_certificate", ""),
                    "representative_id": registration.get("representative_id", ""),
                    "address_proof": registration.get("address_proof", ""),
                    "shelter_photograph": registration.get("shelter_photograph", ""),
                    "agreed": True,
                    "agreement_accuracy": True,
                    "agreement_guidelines": True,
                })
                profile["verification"] = verification
                profile["shelter_registration"] = {
                    "registration_complete": True,
                    "submitted_at": datetime.now().isoformat(timespec="seconds"),
                    "verification_status": "Pending",
                }
                session["profile"] = profile
                session["selected_role"] = "Pet Shelter"
                session["user"]["phone"] = registration["account_email_mobile"]
                persist_profile()
                session.pop("shelter_registration", None)
                return redirect(url_for("auth.shelter_registration", step=6, registered=1))

            registration.pop("password", None)
            registration.pop("confirm_password", None)

        if not errors:
            if direction == "next":
                registration["last_completed_step"] = max(last_completed_step, step)
            session["shelter_registration"] = registration
            target_step = max(1, step - 1) if direction == "back" else min(6, step + 1)
            return redirect(url_for("auth.shelter_registration", step=target_step))

        session["shelter_registration"] = registration

    if registered:
        registration = {}

    return render_template(
        "shelter_registration.html",
        user=user,
        registration=registration,
        step=step,
        errors=errors,
        registered=registered,
    )


def _validate_shelter_registration(registration):
    errors = []
    required_fields = (
        ("shelter_name", "Shelter name"),
        ("shelter_type", "Shelter type"),
        ("contact_person", "Contact person name"),
        ("email", "Email address"),
        ("mobile", "Mobile number"),
        ("address", "Full address"),
        ("city", "City"),
        ("state", "State"),
        ("pin_code", "PIN code"),
        ("account_email_mobile", "Email / mobile number"),
    )
    for field, label in required_fields:
        if not str(registration.get(field, "")).strip():
            errors.append(f"{label} is required.")

    pets_housed = str(registration.get("pets_housed", "")).strip()
    if not pets_housed or not pets_housed.isdigit():
        errors.append("Number of pets currently housed must be a non-negative number.")
    if not registration.get("pet_types"):
        errors.append("Select at least one pet type.")

    pet_counts = registration.get("pet_counts")
    if not isinstance(pet_counts, dict):
        pet_counts = {}
    for pet_type in ("dogs", "cats", "fish", "turtle"):
        count = str(pet_counts.get(pet_type, "0")).strip() or "0"
        if not count.isdigit():
            errors.append(f"{pet_type.capitalize()} count must be a number.")

    for field, label in (
        ("representative_id", "Owner / Representative ID proof"),
        ("address_proof", "Address proof"),
    ):
        if not str(registration.get(field, "")).strip():
            errors.append(f"{label} is required.")

    if not registration.get("password"):
        errors.append("Password is required.")
    if registration.get("password") != registration.get("confirm_password"):
        errors.append("Passwords do not match.")
    if not registration.get("agreement_accuracy") or not registration.get("agreement_guidelines"):
        errors.append("Both agreements must be selected.")
    return errors


@auth_bp.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("auth.login"))
