from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Iterable

import click
from flask import current_app


MANIFEST_NAME = "manifest.json"
MANIFEST_VERSION = 1
DATABASE_SOURCE_PATH = "instance/users.db"
DEFAULT_MANAGED_ROOTS = (
    "instance/uploads",
    "static/uploads",
    "static/images/pets",
)


class BackupError(RuntimeError):
    pass


def default_backup_root() -> Path:
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_DATA_HOME")
    return Path(base or Path.home()) / "PawConnectBackups"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file_handle:
        for block in iter(lambda: file_handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _is_within(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def _has_symlink_component(path: Path, root: Path) -> bool:
    current = path
    while current != root:
        if current.is_symlink():
            return True
        if current.parent == current:
            return True
        current = current.parent
    return root.is_symlink()


def _safe_relative_path(value: str) -> PurePosixPath:
    if not isinstance(value, str) or not value or "\\" in value or "\x00" in value:
        raise BackupError("Manifest contains an unsafe relative path.")
    path = PurePosixPath(value)
    if path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        raise BackupError("Manifest contains an unsafe relative path.")
    if path.parts and ":" in path.parts[0]:
        raise BackupError("Manifest contains an unsafe relative path.")
    return path


def _managed_roots(
    project_root: Path,
    managed_roots: Iterable[str] | None,
) -> list[tuple[str, Path]]:
    roots = []
    for relative in managed_roots or DEFAULT_MANAGED_ROOTS:
        safe = _safe_relative_path(relative).as_posix()
        source = project_root / Path(*PurePosixPath(safe).parts)
        roots.append((safe, source))
    return roots


def _database_referenced_files(database_path: Path) -> set[str]:
    refs: set[str] = set()
    source_uri = database_path.resolve().as_uri() + "?mode=ro"
    try:
        conn = sqlite3.connect(source_uri, uri=True)
    except sqlite3.Error as exc:
        raise BackupError("Unable to inspect database file references.") from exc
    try:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        if "pets" in tables:
            columns = {row[1] for row in conn.execute("PRAGMA table_info(pets)")}
            if "image_path" in columns:
                for (value,) in conn.execute(
                    "SELECT image_path FROM pets WHERE image_path IS NOT NULL"
                ):
                    if isinstance(value, str):
                        normalized = value.lstrip("/")
                        if normalized.startswith("static/"):
                            refs.add(normalized)
                        elif normalized.startswith(("uploads/", "images/pets/")):
                            refs.add(f"static/{normalized}")
        if "users" in tables:
            columns = {row[1] for row in conn.execute("PRAGMA table_info(users)")}
            if "profile" in columns:
                for (profile_json,) in conn.execute(
                    "SELECT profile FROM users WHERE profile IS NOT NULL"
                ):
                    try:
                        profile = json.loads(profile_json)
                    except (TypeError, ValueError):
                        continue
                    _collect_profile_file_refs(profile, refs)
    except sqlite3.Error as exc:
        raise BackupError("Unable to inspect database file references.") from exc
    finally:
        conn.close()
    return refs


def _collect_profile_file_refs(value, refs: set[str], key: str = "") -> None:
    if isinstance(value, dict):
        for child_key, child_value in value.items():
            _collect_profile_file_refs(child_value, refs, str(child_key))
    elif isinstance(value, list):
        for child_value in value:
            _collect_profile_file_refs(child_value, refs, key)
    elif isinstance(value, str):
        if key == "storage_key" and value and Path(value).name == value:
            refs.add(f"instance/uploads/veterinarians/{value}")
        elif value.startswith("/static/uploads/"):
            refs.add("static/" + value.removeprefix("/static/"))
        elif value.startswith("static/uploads/"):
            refs.add(value)


def _copy_file(source: Path, destination: Path) -> dict:
    destination.parent.mkdir(parents=True, exist_ok=True)
    with source.open("rb") as source_handle, destination.open("xb") as destination_handle:
        shutil.copyfileobj(source_handle, destination_handle)
    source_hash = _sha256(source)
    copied_hash = _sha256(destination)
    if source_hash != copied_hash:
        raise OSError("The file changed while it was being copied.")
    return {
        "size": destination.stat().st_size,
        "sha256": copied_hash,
    }


def create_backup(
    database_path: str | Path,
    project_root: str | Path,
    destination_root: str | Path,
    managed_roots: Iterable[str] | None = None,
) -> dict:
    database_path = Path(database_path).resolve()
    project_root = Path(project_root).resolve()
    destination_root = Path(destination_root).resolve()
    roots = _managed_roots(project_root, managed_roots)
    for _, source_root in roots:
        if _is_within(destination_root, source_root):
            raise BackupError("Backup destination must be outside application upload directories.")
    if _is_within(destination_root, project_root / "static" / "uploads") or _is_within(
        destination_root, project_root / "instance" / "uploads"
    ):
        raise BackupError("Backup destination must be outside application upload directories.")
    if not database_path.is_file():
        raise BackupError("The application database file does not exist.")

    destination_root.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    backup_dir = destination_root / f"pawconnect-{timestamp}"
    backup_dir.mkdir()
    warnings: list[dict[str, str]] = []
    files: list[dict[str, object]] = []

    database_target = backup_dir / "database" / "users.db"
    database_target.parent.mkdir(parents=True, exist_ok=True)
    try:
        source = sqlite3.connect(database_path.resolve().as_uri() + "?mode=ro", uri=True)
        target = sqlite3.connect(database_target)
        try:
            source.backup(target)
            target.commit()
            integrity = target.execute("PRAGMA integrity_check").fetchone()[0]
            if integrity != "ok":
                raise BackupError("The SQLite backup failed its integrity check.")
        finally:
            target.close()
            source.close()
        files.append(
            {
                "source_path": DATABASE_SOURCE_PATH,
                "backup_path": "database/users.db",
                "size": database_target.stat().st_size,
                "sha256": _sha256(database_target),
                "kind": "database",
            }
        )
    except (OSError, sqlite3.Error) as exc:
        raise BackupError("Unable to create a consistent SQLite database backup.") from exc

    discovered: dict[str, Path] = {}
    for relative_root, source_root in roots:
        if not source_root.exists():
            continue
        if (
            not _is_within(source_root, project_root)
            or _has_symlink_component(source_root, project_root)
        ):
            warnings.append(
                {"path": relative_root, "reason": "managed upload directory has an unsafe path"}
            )
            continue
        for current, directories, filenames in os.walk(source_root, followlinks=False):
            current_path = Path(current)
            symlink_directories = [name for name in directories if (current_path / name).is_symlink()]
            for name in symlink_directories:
                directories.remove(name)
                warnings.append(
                    {
                        "path": (current_path / name).relative_to(project_root).as_posix(),
                        "reason": "symbolic-link directory was not followed",
                    }
                )
            for filename in filenames:
                source_file = current_path / filename
                relative_file = source_file.relative_to(project_root).as_posix()
                if source_file.is_symlink():
                    warnings.append({"path": relative_file, "reason": "symbolic-link file was not copied"})
                    continue
                discovered[relative_file] = source_file

    expected_refs = _database_referenced_files(database_target)
    for expected in sorted(expected_refs):
        safe = _safe_relative_path(expected).as_posix()
        expected_path = project_root / Path(*PurePosixPath(safe).parts)
        if not _is_within(expected_path, project_root) or _has_symlink_component(
            expected_path, project_root
        ):
            warnings.append({"path": safe, "reason": "referenced file has an unsafe path"})
            continue
        if safe not in discovered:
            if expected_path.is_file() and not expected_path.is_symlink():
                discovered[safe] = expected_path
            else:
                warnings.append({"path": safe, "reason": "referenced file is missing or unreadable"})

    for relative_file, source_file in sorted(discovered.items()):
        safe = _safe_relative_path(relative_file).as_posix()
        destination = backup_dir / "files" / Path(*PurePosixPath(safe).parts)
        try:
            details = _copy_file(source_file, destination)
            files.append(
                {
                    "source_path": safe,
                    "backup_path": f"files/{safe}",
                    **details,
                    "kind": "application_file",
                }
            )
        except OSError:
            warnings.append({"path": safe, "reason": "file could not be read or copied"})

    manifest = {
        "format_version": MANIFEST_VERSION,
        "backup_time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "complete": not warnings,
        "files": files,
        "warnings": warnings,
    }
    manifest_path = backup_dir / MANIFEST_NAME
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return {"backup_dir": backup_dir, "manifest": manifest, "complete": not warnings}


def validate_backup(backup_dir: str | Path) -> dict:
    backup_dir = Path(backup_dir).resolve()
    manifest_path = backup_dir / MANIFEST_NAME
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise BackupError("Backup manifest is missing or invalid.") from exc
    if (
        not isinstance(manifest, dict)
        or manifest.get("format_version") != MANIFEST_VERSION
        or manifest.get("complete") is not True
        or not isinstance(manifest.get("files"), list)
    ):
        raise BackupError("Backup manifest is incomplete or unsupported.")

    seen_backup_paths: set[str] = set()
    seen_source_paths: set[str] = set()
    database_found = False
    for entry in manifest["files"]:
        if not isinstance(entry, dict):
            raise BackupError("Backup manifest contains an invalid file entry.")
        source_path = _safe_relative_path(entry.get("source_path"))
        backup_path = _safe_relative_path(entry.get("backup_path"))
        if source_path.as_posix() in seen_source_paths or backup_path.as_posix() in seen_backup_paths:
            raise BackupError("Backup manifest contains duplicate file paths.")
        seen_source_paths.add(source_path.as_posix())
        seen_backup_paths.add(backup_path.as_posix())
        if backup_path.parts[0] not in {"database", "files"}:
            raise BackupError("Backup manifest contains an unsupported backup path.")
        if backup_path.parts[0] == "database":
            if backup_path.as_posix() != "database/users.db" or source_path.as_posix() != DATABASE_SOURCE_PATH:
                raise BackupError("Backup manifest contains an invalid database entry.")
            database_found = True
        elif backup_path.as_posix() != f"files/{source_path.as_posix()}":
            raise BackupError("Backup manifest file path does not match its source path.")
        file_path = backup_dir / Path(*backup_path.parts)
        if not _is_within(file_path, backup_dir) or not file_path.is_file() or file_path.is_symlink():
            raise BackupError("A backup file is missing or has an unsafe path.")
        try:
            if file_path.stat().st_size != entry.get("size") or _sha256(file_path) != entry.get("sha256"):
                raise BackupError("A backup file failed size or checksum verification.")
        except OSError as exc:
            raise BackupError("A backup file could not be read for verification.") from exc
    if not database_found:
        raise BackupError("Backup manifest does not contain the SQLite database.")

    database = backup_dir / "database" / "users.db"
    try:
        connection = sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
        finally:
            connection.close()
    except sqlite3.Error as exc:
        raise BackupError("The backed-up SQLite database could not be validated.") from exc
    if integrity != "ok":
        raise BackupError("The backed-up SQLite database failed its integrity check.")
    return manifest


def _restoration_targets(
    manifest: dict,
    backup_dir: Path,
    project_root: Path,
    database_path: Path,
    managed_roots: Iterable[str] | None,
) -> list[tuple[Path, Path]]:
    allowed_roots = _managed_roots(project_root, managed_roots)
    targets = []
    for entry in manifest["files"]:
        source_relative = _safe_relative_path(entry["source_path"])
        source_path = source_relative.as_posix()
        backup_path = backup_dir / Path(*_safe_relative_path(entry["backup_path"]).parts)
        if entry["kind"] == "database":
            target = database_path
        else:
            if not any(
                source_path == root or source_path.startswith(root + "/")
                for root, _ in allowed_roots
            ):
                raise BackupError("Backup contains a file outside managed application paths.")
            target = project_root / Path(*source_relative.parts)
            if not _is_within(target, project_root):
                raise BackupError("Backup contains an unsafe restoration path.")
        targets.append((backup_path, target))
    return targets


def restore_backup(
    backup_dir: str | Path,
    database_path: str | Path,
    project_root: str | Path,
    managed_roots: Iterable[str] | None = None,
    confirm_overwrite: bool = False,
    safety_backup_root: str | Path | None = None,
) -> dict:
    backup_dir = Path(backup_dir).resolve()
    project_root = Path(project_root).resolve()
    database_path = Path(database_path).resolve()
    manifest = validate_backup(backup_dir)
    targets = _restoration_targets(
        manifest, backup_dir, project_root, database_path, managed_roots
    )
    existing_targets = {target for _, target in targets if target.exists()}
    conflicts = list(existing_targets)
    if conflicts and not confirm_overwrite:
        raise BackupError(
            "Restoration would overwrite existing files. Re-run with explicit confirmation."
        )

    safety_backup = None
    safety_files = {}
    if confirm_overwrite:
        if not database_path.is_file():
            raise BackupError("Cannot create a safety backup because the live database is missing.")
        safety_root = Path(safety_backup_root or default_backup_root()).resolve()
        safety_backup = create_backup(
            database_path,
            project_root,
            safety_root,
            managed_roots,
        )
        safety_files = {
            entry["source_path"]: safety_backup["backup_dir"]
            / Path(*_safe_relative_path(entry["backup_path"]).parts)
            for entry in safety_backup["manifest"]["files"]
        }
        for _, target in targets:
            if target in existing_targets:
                source_relative = (
                    DATABASE_SOURCE_PATH
                    if target == database_path
                    else target.relative_to(project_root).as_posix()
                )
                if source_relative not in safety_files:
                    raise BackupError(
                        "Safety backup did not capture an existing destination; restoration was not started."
                    )

    staged: list[tuple[Path, Path]] = []
    replaced: list[Path] = []
    targets.sort(key=lambda item: item[1] == database_path)
    try:
        for backup_file, target in targets:
            target.parent.mkdir(parents=True, exist_ok=True)
            if _has_symlink_component(target, project_root):
                raise BackupError("Refusing to restore through a symbolic link.")
            if not _is_within(target, project_root):
                raise BackupError("Refusing to restore outside the application directory.")
            with tempfile.NamedTemporaryFile(
                dir=target.parent, prefix=".pawconnect-restore-", delete=False
            ) as temporary:
                temporary_path = Path(temporary.name)
                with backup_file.open("rb") as source:
                    shutil.copyfileobj(source, temporary)
            staged.append((temporary_path, target))

        for temporary_path, target in staged:
            if target.exists() and (
                not confirm_overwrite or target not in existing_targets
            ):
                raise BackupError("A destination appeared during restoration; refusing to overwrite it.")
            os.replace(temporary_path, target)
            replaced.append(target)
    except Exception:
        for temporary_path, _ in staged:
            try:
                temporary_path.unlink(missing_ok=True)
            except OSError:
                pass
        rollback_errors = []
        for target in reversed(replaced):
            try:
                if target in existing_targets:
                    source_relative = (
                        DATABASE_SOURCE_PATH
                        if target == database_path
                        else target.relative_to(project_root).as_posix()
                    )
                    original = safety_files[source_relative]
                    with tempfile.NamedTemporaryFile(
                        dir=target.parent, prefix=".pawconnect-rollback-", delete=False
                    ) as temporary:
                        temporary_path = Path(temporary.name)
                        with original.open("rb") as source:
                            shutil.copyfileobj(source, temporary)
                    os.replace(temporary_path, target)
                else:
                    target.unlink(missing_ok=True)
            except OSError:
                rollback_errors.append(target)
        if rollback_errors:
            raise BackupError(
                "Restoration failed and automatic rollback was incomplete; use the safety backup."
            )
        raise

    return {
        "restored_files": len(targets),
        "safety_backup": safety_backup["backup_dir"] if safety_backup else None,
        "safety_backup_complete": safety_backup["complete"] if safety_backup else None,
        "safety_backup_warnings": (
            safety_backup["manifest"]["warnings"] if safety_backup else []
        ),
    }


@click.group("backup")
def backup_cli():
    """Create and restore verified PawConnect backups."""


@backup_cli.command("create")
@click.option(
    "--destination",
    required=True,
    type=click.Path(file_okay=False, path_type=Path),
    help="External directory under which a timestamped backup directory is created.",
)
def create_backup_command(destination: Path):
    result = create_backup(
        Path(current_app.instance_path) / "users.db",
        Path(current_app.root_path),
        destination,
    )
    click.echo(f"Backup directory: {result['backup_dir']}")
    click.echo(f"Complete: {'yes' if result['complete'] else 'no'}")
    for warning in result["manifest"]["warnings"]:
        click.echo(f"Warning: {warning['path']}: {warning['reason']}", err=True)
    if not result["complete"]:
        raise click.ClickException("Backup is incomplete; resolve the reported files before relying on it.")


@backup_cli.command("restore")
@click.argument(
    "backup_directory",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
)
@click.option(
    "--confirm-overwrite",
    is_flag=True,
    help="Confirm overwriting existing application files after creating a safety backup.",
)
@click.option(
    "--safety-backup-destination",
    type=click.Path(file_okay=False, path_type=Path),
    default=None,
    help="External destination root for the pre-restore safety backup.",
)
def restore_backup_command(
    backup_directory: Path,
    confirm_overwrite: bool,
    safety_backup_destination: Path | None,
):
    result = restore_backup(
        backup_directory,
        Path(current_app.instance_path) / "users.db",
        Path(current_app.root_path),
        confirm_overwrite=confirm_overwrite,
        safety_backup_root=safety_backup_destination,
    )
    click.echo(f"Restored files: {result['restored_files']}")
    if result["safety_backup"]:
        click.echo(f"Safety backup: {result['safety_backup']}")
        click.echo(
            f"Safety backup complete: {'yes' if result['safety_backup_complete'] else 'no'}"
        )
        for warning in result["safety_backup_warnings"]:
            click.echo(
                f"Safety backup warning: {warning['path']}: {warning['reason']}",
                err=True,
            )
