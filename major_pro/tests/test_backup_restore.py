import hashlib
import json
import sqlite3
from pathlib import Path

import pytest

from utils import backup


def project_tree(tmp_path):
    project = tmp_path / "project"
    (project / "instance" / "uploads" / "veterinarians").mkdir(parents=True)
    (project / "static" / "uploads").mkdir(parents=True)
    (project / "static" / "images" / "pets").mkdir(parents=True)
    database = project / "instance" / "users.db"
    connection = sqlite3.connect(database)
    connection.executescript(
        """
        CREATE TABLE users (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            normalized_name TEXT NOT NULL,
            selected_role TEXT,
            profile TEXT
        );
        CREATE TABLE pets (
            id INTEGER PRIMARY KEY,
            image_path TEXT NOT NULL
        );
        """
    )
    connection.commit()
    connection.close()
    return project, database


def add_referenced_uploads(database):
    connection = sqlite3.connect(database)
    connection.execute(
        "INSERT INTO users (name, normalized_name, selected_role, profile) "
        "VALUES ('Backup Test', 'backup test', 'Veterinarian', ?)",
        (json.dumps({
            "veterinarian_registration": {
                "files": {
                    "registration_certificate": {
                        "storage_key": "vet_registration_certificate_abc123.pdf"
                    }
                }
            }
        }),),
    )
    connection.execute(
        "INSERT INTO pets (id, image_path) VALUES (1, 'uploads/pet_image.jpg')"
    )
    connection.commit()
    connection.close()


def create_source_files(project):
    files = {
        project / "instance" / "uploads" / "veterinarians" / "vet_registration_certificate_abc123.pdf": b"certificate-bytes",
        project / "static" / "uploads" / "pet_image.jpg": b"pet-image-bytes",
        project / "static" / "images" / "pets" / "catalog.png": b"catalog-image",
    }
    for path, contents in files.items():
        path.write_bytes(contents)
    return files


def create_complete_backup(tmp_path):
    project, database = project_tree(tmp_path)
    add_referenced_uploads(database)
    files = create_source_files(project)
    result = backup.create_backup(
        database,
        project,
        tmp_path / "external-backups",
    )
    assert result["complete"]
    return project, database, files, result


def test_backup_copies_database_and_managed_files_with_verified_manifest(tmp_path):
    project, _, files, result = create_complete_backup(tmp_path)

    manifest = backup.validate_backup(result["backup_dir"])

    assert manifest["complete"] is True
    assert manifest["backup_time"]
    assert len(manifest["files"]) == 4
    assert not backup._is_within(result["backup_dir"], project / "static" / "uploads")
    for source_path, original in files.items():
        source_relative = source_path.relative_to(project).as_posix()
        entry = next(item for item in manifest["files"] if item["source_path"] == source_relative)
        copied = result["backup_dir"] / "files" / source_relative
        assert copied.read_bytes() == original
        assert entry["size"] == len(original)
        assert entry["sha256"] == hashlib.sha256(original).hexdigest()


def test_backup_reports_missing_database_referenced_uploads(tmp_path):
    project, database = project_tree(tmp_path)
    add_referenced_uploads(database)
    (project / "static" / "uploads" / "pet_image.jpg").write_bytes(b"present")

    result = backup.create_backup(database, project, tmp_path / "backups")

    assert not result["complete"]
    warning_paths = {item["path"] for item in result["manifest"]["warnings"]}
    assert "instance/uploads/veterinarians/vet_registration_certificate_abc123.pdf" in warning_paths
    assert "static/uploads/pet_image.jpg" not in warning_paths
    with pytest.raises(backup.BackupError, match="incomplete"):
        backup.validate_backup(result["backup_dir"])


def test_backup_reports_unreadable_files_instead_of_silently_skipping(tmp_path, monkeypatch):
    project, database = project_tree(tmp_path)
    file_path = project / "static" / "uploads" / "unreadable.jpg"
    file_path.write_bytes(b"unreadable")
    real_copy = backup._copy_file

    def fail_copy(source, destination):
        if source == file_path:
            raise OSError("simulated read failure")
        return real_copy(source, destination)

    monkeypatch.setattr(backup, "_copy_file", fail_copy)
    result = backup.create_backup(database, project, tmp_path / "backups")

    assert not result["complete"]
    assert result["manifest"]["warnings"] == [
        {"path": "static/uploads/unreadable.jpg", "reason": "file could not be read or copied"}
    ]


@pytest.mark.parametrize("tamper", ["checksum", "path", "json"])
def test_backup_validation_rejects_invalid_manifests_and_files(tmp_path, tamper):
    _, _, _, result = create_complete_backup(tmp_path)
    manifest_path = result["backup_dir"] / backup.MANIFEST_NAME
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    if tamper == "checksum":
        payload = result["backup_dir"] / "files" / "static" / "uploads" / "pet_image.jpg"
        payload.write_bytes(b"tampered")
    elif tamper == "path":
        manifest["files"][1]["backup_path"] = "files/../../outside"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    else:
        manifest_path.write_text("{invalid", encoding="utf-8")

    with pytest.raises(backup.BackupError):
        backup.validate_backup(result["backup_dir"])


def test_restore_refuses_overwrite_without_confirmation(tmp_path):
    project, database, files, result = create_complete_backup(tmp_path)
    live_pet_image = project / "static" / "uploads" / "pet_image.jpg"
    live_pet_image.write_bytes(b"live-content")

    with pytest.raises(backup.BackupError, match="explicit confirmation"):
        backup.restore_backup(
            result["backup_dir"],
            database,
            project,
            safety_backup_root=tmp_path / "safety",
        )

    assert live_pet_image.read_bytes() == b"live-content"
    assert not (tmp_path / "safety").exists()


def test_confirmed_restore_creates_safety_backup_and_restores_files_and_database(tmp_path):
    project, database, _, result = create_complete_backup(tmp_path)
    live_pet_image = project / "static" / "uploads" / "pet_image.jpg"
    live_pet_image.write_bytes(b"live-content")
    live_vet_file = (
        project / "instance" / "uploads" / "veterinarians"
        / "vet_registration_certificate_abc123.pdf"
    )
    live_vet_file.write_bytes(b"changed-cert")

    connection = sqlite3.connect(database)
    try:
        connection.execute("INSERT INTO users (name, normalized_name) VALUES ('Live', 'live')")
        connection.commit()
    finally:
        connection.close()

    restored = backup.restore_backup(
        result["backup_dir"],
        database,
        project,
        confirm_overwrite=True,
        safety_backup_root=tmp_path / "safety-backups",
    )

    assert restored["restored_files"] == 4
    assert restored["safety_backup"]
    safety_manifest = backup.validate_backup(restored["safety_backup"])
    assert safety_manifest["complete"] is True
    assert live_pet_image.read_bytes() == b"pet-image-bytes"
    assert live_vet_file.read_bytes() == b"certificate-bytes"
    connection = sqlite3.connect(database)
    try:
        users = connection.execute("SELECT name FROM users ORDER BY name").fetchall()
    finally:
        connection.close()
    assert users == [("Backup Test",)]


def test_restore_rejects_manifest_paths_outside_managed_locations(tmp_path):
    project, database, _, result = create_complete_backup(tmp_path)
    manifest_path = result["backup_dir"] / backup.MANIFEST_NAME
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    file_entry = next(item for item in manifest["files"] if item["kind"] == "application_file")
    file_entry["source_path"] = "templates/unexpected.txt"
    file_entry["backup_path"] = "files/templates/unexpected.txt"
    original = result["backup_dir"] / "files" / "instance" / "uploads" / "veterinarians" / "vet_registration_certificate_abc123.pdf"
    moved = result["backup_dir"] / "files" / "templates" / "unexpected.txt"
    moved.parent.mkdir(parents=True)
    original.replace(moved)
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(backup.BackupError, match="outside managed"):
        backup.restore_backup(result["backup_dir"], database, project)


def test_restore_rolls_back_files_if_database_replacement_fails(tmp_path, monkeypatch):
    project, database, _, result = create_complete_backup(tmp_path)
    live_pet_image = project / "static" / "uploads" / "pet_image.jpg"
    live_pet_image.write_bytes(b"live-content")
    live_vet_file = (
        project / "instance" / "uploads" / "veterinarians"
        / "vet_registration_certificate_abc123.pdf"
    )
    live_vet_file.write_bytes(b"changed-cert")
    real_replace = backup.os.replace
    database_failure = {"raised": False}

    def fail_database_once(source, destination):
        if Path(destination) == database and not database_failure["raised"]:
            database_failure["raised"] = True
            raise OSError("simulated database replacement failure")
        return real_replace(source, destination)

    monkeypatch.setattr(backup.os, "replace", fail_database_once)

    with pytest.raises(OSError, match="simulated database replacement failure"):
        backup.restore_backup(
            result["backup_dir"],
            database,
            project,
            confirm_overwrite=True,
            safety_backup_root=tmp_path / "safety-backups",
        )

    assert database_failure["raised"]
    assert live_pet_image.read_bytes() == b"live-content"
    assert live_vet_file.read_bytes() == b"changed-cert"
