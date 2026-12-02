import sqlite3
from pathlib import Path

import pytest

from main import create_app
from routes.auth import get_db_connection, get_user_db_path, initialize_database, migrate_database


def make_app(tmp_path, initialized=True):
    app = create_app()
    app.config.update(TESTING=True)
    app.instance_path = str(tmp_path / "instance")
    if initialized:
        with app.app_context():
            initialize_database()
    return app


def schema_snapshot(conn):
    return conn.execute(
        """
        SELECT type, name, sql FROM sqlite_master
        WHERE name NOT LIKE 'sqlite_%'
        ORDER BY type, name
        """
    ).fetchall()


def test_explicit_initialization_creates_schema_and_enables_foreign_keys(tmp_path):
    app = make_app(tmp_path, initialized=False)

    with app.app_context():
        path = initialize_database()
        conn = get_db_connection()
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        foreign_keys = conn.execute("PRAGMA foreign_keys").fetchone()[0]
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO pets (shelter_id, name, pet_type, description, image_path) "
                "VALUES (9999, 'Orphan', 'dog', 'Invalid owner', 'orphan.jpg')"
            )
        conn.close()

    assert path == str(Path(app.instance_path) / "users.db")
    assert {
        "users",
        "deleted_login_identifiers",
        "pets",
        "adoption_requests",
        "notifications",
        "appointments",
        "care_tasks",
        "medical_records",
        "vaccination_records",
    }.issubset(tables)
    assert foreign_keys == 1


def test_routine_connection_does_not_change_schema_or_migrate(tmp_path):
    app = make_app(tmp_path)
    with app.app_context():
        conn = get_db_connection()
        conn.execute(
            "INSERT INTO users (name, normalized_name) VALUES (?, ?)",
            ("Persistent User", "persistent user"),
        )
        conn.commit()
        before_version = conn.execute("PRAGMA schema_version").fetchone()[0]
        before_schema = schema_snapshot(conn)
        conn.close()

        conn = get_db_connection()
        after_version = conn.execute("PRAGMA schema_version").fetchone()[0]
        after_schema = schema_snapshot(conn)
        saved_user = conn.execute(
            "SELECT name FROM users WHERE normalized_name = ?",
            ("persistent user",),
        ).fetchone()["name"]
        conn.close()

    assert after_version == before_version
    assert after_schema == before_schema
    assert saved_user == "Persistent User"


def test_missing_database_connection_does_not_create_database(tmp_path):
    app = make_app(tmp_path, initialized=False)
    with app.app_context():
        path = get_user_db_path()
        with pytest.raises(FileNotFoundError, match="Run the explicit database initialization"):
            get_db_connection()

    assert not (tmp_path / "instance" / "users.db").exists()
    assert path.endswith("users.db")


def test_existing_current_schema_is_compatible_without_schema_writes(tmp_path):
    app = make_app(tmp_path)
    with app.app_context():
        conn = get_db_connection()
        conn.execute(
            "INSERT INTO users (name, normalized_name) VALUES (?, ?)",
            ("Existing User", "existing user"),
        )
        conn.commit()
        before_version = conn.execute("PRAGMA schema_version").fetchone()[0]
        conn.close()

        initialize_database()
        conn = get_db_connection()
        after_version = conn.execute("PRAGMA schema_version").fetchone()[0]
        saved = conn.execute(
            "SELECT name FROM users WHERE normalized_name = ?",
            ("existing user",),
        ).fetchone()["name"]
        conn.close()

    assert after_version == before_version
    assert saved == "Existing User"


def test_explicit_migration_creates_verified_backup_and_preserves_rows(tmp_path):
    database_path = tmp_path / "legacy.db"
    legacy = sqlite3.connect(database_path)
    legacy.executescript(
        """
        CREATE TABLE users (
            id INTEGER PRIMARY KEY, name TEXT NOT NULL,
            normalized_name TEXT NOT NULL UNIQUE, phone TEXT, email TEXT,
            password_hash TEXT, selected_role TEXT, profile TEXT
        );
        CREATE TABLE pets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            shelter_id INTEGER NOT NULL REFERENCES users(id),
            name TEXT NOT NULL, pet_type TEXT NOT NULL, description TEXT NOT NULL,
            image_path TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'Available',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE appointments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            adopter_id INTEGER NOT NULL REFERENCES users(id),
            pet_id INTEGER NOT NULL REFERENCES pets(id),
            veterinarian_id INTEGER NOT NULL REFERENCES users(id),
            appointment_date TEXT NOT NULL, appointment_time TEXT NOT NULL,
            reason TEXT NOT NULL, notes TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'Scheduled',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        INSERT INTO users (id, name, normalized_name, selected_role)
            VALUES (1, 'Legacy User', 'legacy user', 'Adopter');
        """
    )
    legacy.commit()
    legacy.close()

    backup_path = tmp_path / "verified-backup.db"
    migrate_database(str(backup_path), str(database_path))

    with sqlite3.connect(database_path) as migrated, sqlite3.connect(backup_path) as backup:
        migrated_columns = {
            row[1] for row in migrated.execute("PRAGMA table_info(appointments)")
        }
        migrated_user = migrated.execute(
            "SELECT name FROM users WHERE id = 1"
        ).fetchone()[0]
        backup_user = backup.execute(
            "SELECT name FROM users WHERE id = 1"
        ).fetchone()[0]
        foreign_key_violations = migrated.execute("PRAGMA foreign_key_check").fetchall()

    assert {"service_type", "consultation_mode"}.issubset(migrated_columns)
    assert migrated_user == "Legacy User"
    assert backup_user == "Legacy User"
    assert foreign_key_violations == []


def test_explicit_migration_makes_history_owner_foreign_keys_nullable(tmp_path):
    database_path = tmp_path / "history-legacy.db"
    legacy = sqlite3.connect(database_path)
    legacy.executescript(
        """
        CREATE TABLE users (
            id INTEGER PRIMARY KEY, name TEXT NOT NULL,
            normalized_name TEXT NOT NULL UNIQUE, phone TEXT, email TEXT,
            password_hash TEXT, selected_role TEXT, profile TEXT
        );
        CREATE TABLE pets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            shelter_id INTEGER NOT NULL REFERENCES users(id),
            name TEXT NOT NULL, pet_type TEXT NOT NULL, description TEXT NOT NULL,
            image_path TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'Available',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE appointments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            adopter_id INTEGER NOT NULL REFERENCES users(id),
            pet_id INTEGER NOT NULL REFERENCES pets(id),
            veterinarian_id INTEGER NOT NULL REFERENCES users(id),
            appointment_date TEXT NOT NULL, appointment_time TEXT NOT NULL,
            reason TEXT NOT NULL, notes TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'Scheduled',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE medical_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            pet_id INTEGER NOT NULL REFERENCES pets(id),
            veterinarian_id INTEGER NOT NULL REFERENCES users(id),
            consultation_date TEXT NOT NULL, reason TEXT NOT NULL,
            diagnosis TEXT NOT NULL, treatment TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '', follow_up_date TEXT,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE vaccination_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            pet_id INTEGER NOT NULL REFERENCES pets(id),
            veterinarian_id INTEGER NOT NULL REFERENCES users(id),
            vaccine_name TEXT NOT NULL, vaccination_date TEXT NOT NULL,
            next_due_date TEXT, batch_number TEXT,
            dosage_notes TEXT NOT NULL DEFAULT '', notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        INSERT INTO users (id, name, normalized_name, selected_role) VALUES
            (1, 'Legacy Shelter', 'legacy shelter', 'Pet Shelter'),
            (2, 'Legacy Vet', 'legacy vet', 'Veterinarian'),
            (3, 'Legacy Adopter', 'legacy adopter', 'Adopter');
        INSERT INTO pets (id, shelter_id, name, pet_type, description, image_path)
            VALUES (4, 1, 'Legacy Pet', 'dog', 'History', 'legacy.jpg');
        INSERT INTO appointments
            (id, adopter_id, pet_id, veterinarian_id, appointment_date,
             appointment_time, reason)
            VALUES (5, 3, 4, 2, '2026-10-25', '10:00', 'History');
        INSERT INTO medical_records
            (id, pet_id, veterinarian_id, consultation_date, reason, diagnosis)
            VALUES (6, 4, 2, '2026-10-25', 'History', 'Healthy');
        INSERT INTO vaccination_records
            (id, pet_id, veterinarian_id, vaccine_name, vaccination_date)
            VALUES (7, 4, 2, 'Rabies', '2026-10-25');
        """
    )
    legacy.commit()
    legacy.close()

    backup_path = tmp_path / "history-legacy-backup.db"
    migrate_database(str(backup_path), str(database_path))

    with sqlite3.connect(database_path) as migrated:
        nullable_columns = {
            table: {
                row[1]: row[3]
                for row in migrated.execute(f'PRAGMA table_info("{table}")')
            }
            for table in ("pets", "appointments", "medical_records", "vaccination_records")
        }
        retained_rows = {
            table: migrated.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
            for table in ("pets", "appointments", "medical_records", "vaccination_records")
        }
        foreign_key_violations = migrated.execute("PRAGMA foreign_key_check").fetchall()

    assert nullable_columns["pets"]["shelter_id"] == 0
    for table in ("appointments", "medical_records", "vaccination_records"):
        assert nullable_columns[table]["veterinarian_id"] == 0
    assert retained_rows == {
        "pets": 1,
        "appointments": 1,
        "medical_records": 1,
        "vaccination_records": 1,
    }
    assert foreign_key_violations == []
