import json
import re

import pytest
from werkzeug.security import generate_password_hash

from main import create_app
from routes.auth import get_db_connection, initialize_database, save_user_profile
from utils.backup import validate_backup


def make_app(tmp_path):
    app = create_app()
    app.config.update(TESTING=True)
    project_root = tmp_path / "project"
    (project_root / "static").mkdir(parents=True)
    app.static_folder = str(project_root / "static")
    app.instance_path = str(project_root / "instance")
    app.config.update(
        ACCOUNT_DELETION_PROJECT_ROOT=str(project_root),
        ACCOUNT_DELETION_BACKUP_ROOT=str(tmp_path / "backups"),
    )
    with app.app_context():
        initialize_database()
    return app


def add_account(app, name, role, profile=None, email=None, phone="555-0100"):
    with app.app_context():
        conn = get_db_connection()
        cursor = conn.execute(
            "INSERT INTO users (name, normalized_name, email, phone, password_hash, selected_role, profile) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                name,
                name.strip().lower(),
                email,
                phone,
                generate_password_hash("test-password"),
                role,
                json.dumps(profile or {}),
            ),
        )
        conn.commit()
        account_id = cursor.lastrowid
        conn.close()
    return account_id


def login_as_admin(client, with_csrf=True):
    with client.session_transaction() as session:
        session["user"] = {"name": "Test Admin"}
        session["is_admin"] = True
        if with_csrf:
            session["_csrf_token"] = "test-csrf-token"


def delete(client, role, account_id, csrf_token="test-csrf-token"):
    route = "shelters" if role == "Pet Shelter" else "veterinarians"
    return client.post(
        f"/admin/{route}/{account_id}/delete",
        data={"csrf_token": csrf_token},
    )


def account_exists(app, account_id):
    with app.app_context():
        conn = get_db_connection()
        row = conn.execute("SELECT 1 FROM users WHERE id = ?", (account_id,)).fetchone()
        conn.close()
    return row is not None


@pytest.mark.parametrize(
    ("role", "profile"),
    [
        ("Pet Shelter", {}),
        ("Pet Shelter", {"shelter_registration": {"verification_status": "Legacy"}}),
        ("Pet Shelter", {"shelter_registration": {"registration_complete": False}}),
        ("Pet Shelter", {"shelter_registration": {
            "registration_complete": True,
            "submitted_at": "2026-10-25T12:00:00",
            "verification_status": "Pending",
        }}),
        ("Pet Shelter", {"shelter_registration": {
            "registration_complete": True,
            "submitted_at": "2026-10-25T12:00:00",
            "verification_status": "Approved",
        }}),
        ("Pet Shelter", {"shelter_registration": {
            "registration_complete": True,
            "submitted_at": "2026-10-25T12:00:00",
            "verification_status": "Rejected",
        }}),
        ("Veterinarian", {}),
        ("Veterinarian", {"veterinarian_registration": {"verification_status": "Incomplete"}}),
        ("Veterinarian", {"veterinarian_registration": {"last_completed_step": 2}}),
        ("Veterinarian", {"veterinarian_registration": {
            "submitted_at": "2026-10-25T12:00:00",
            "verification_status": "Pending",
        }}),
        ("Veterinarian", {"veterinarian_registration": {
            "submitted_at": "2026-10-25T12:00:00",
            "verification_status": "Verified",
        }}),
        ("Veterinarian", {"veterinarian_registration": {
            "submitted_at": "2026-10-25T12:00:00",
            "verification_status": "Rejected",
        }}),
    ],
)
def test_admin_can_delete_shelter_and_veterinarian_statuses(tmp_path, role, profile):
    app = make_app(tmp_path)
    name = f"Delete Target {role}"
    email = f"target-{role.lower().replace(' ', '-')}@example.test"
    target_id = add_account(app, name, role, profile, email)
    other_role = "Veterinarian" if role == "Pet Shelter" else "Pet Shelter"
    other_id = add_account(app, f"Keep {other_role}", other_role)
    route = "shelters" if role == "Pet Shelter" else "veterinarians"

    with app.test_client() as client:
        login_as_admin(client)
        response = delete(client, role, target_id)
        page = client.get(f"/admin/{route}")

    assert response.status_code == 302
    assert page.status_code == 200
    assert name.encode() not in page.data
    assert not account_exists(app, target_id)
    assert account_exists(app, other_id)
    backup_directories = list((tmp_path / "backups").iterdir())
    assert len(backup_directories) == 1
    assert validate_backup(backup_directories[0])["complete"] is True


def test_deleted_account_name_and_email_cannot_log_in(tmp_path):
    app = make_app(tmp_path)
    target_id = add_account(
        app,
        "Login Removed Veterinarian",
        "Veterinarian",
        email="removed-vet@example.test",
    )

    with app.test_client() as client:
        login_as_admin(client)
        response = delete(client, "Veterinarian", target_id)
        name_login = client.post("/password-login", data={
            "name": "Login Removed Veterinarian",
            "password": "test-password",
        })
        email_login = client.post("/password-login", data={
            "name": "removed-vet@example.test",
            "password": "test-password",
        })

    assert response.status_code == 302
    assert name_login.status_code == 200
    assert b"This account is no longer available." in name_login.data
    assert email_login.status_code == 200
    assert b"This account is no longer available." in email_login.data


def test_deleted_account_cannot_use_otp_or_recovery_flow(tmp_path, monkeypatch):
    from routes import auth

    app = make_app(tmp_path)
    app.config["PASSWORD_RESET_PEPPER"] = "test-password-reset-pepper"
    account_id = add_account(
        app,
        "OTP Removed Shelter",
        "Pet Shelter",
        profile={"shelter_name": "OTP Removed Shelter"},
        email="otp-removed@example.test",
    )
    with app.test_client() as admin:
        login_as_admin(admin)
        assert delete(admin, "Pet Shelter", account_id).status_code == 302

    monkeypatch.setattr(auth, "generate_otp", lambda: "123456")
    with app.test_client() as client:
        response = client.post("/login", data={
            "name": "OTP Removed Shelter",
            "phone": "",
        })
        assert response.status_code == 200
        assert b"Please enter both your name and phone number." in response.data

        response = client.post("/login", data={
            "name": "OTP Removed Shelter",
            "phone": "555-0100",
        })
        assert response.status_code == 200
        assert b"This account is no longer available." in response.data
        with client.session_transaction() as session:
            assert "login_otp" not in session

        monkeypatch.setattr(auth, "is_password_reset_delivery_configured", lambda _: True)
        delivered = []
        monkeypatch.setattr(
            auth,
            "send_password_reset_otp",
            lambda method, destination, otp: delivered.append((method, destination, otp)),
        )
        forgot_page = client.get("/forgot-password")
        assert forgot_page.status_code == 200
        with client.session_transaction() as session:
            csrf_token = session["_csrf_token"]
        recovery_response = client.post("/forgot-password", data={
            "csrf_token": csrf_token,
            "method": "email",
            "contact": "otp-removed@example.test",
        })
        assert recovery_response.status_code == 302
        assert recovery_response.headers["Location"].endswith("/verify-password-reset-otp")
        assert not delivered

    with app.app_context():
        restored_id = save_user_profile("OTP Removed Shelter", {
            "name": "OTP Removed Shelter",
            "email": "otp-removed@example.test",
            "phone": "555-0100",
            "selected_role": "Pet Shelter",
        })
    assert restored_id is None
    assert not account_exists(app, account_id)


def test_otp_issued_before_deletion_is_rejected_after_account_removal(tmp_path, monkeypatch):
    from routes import auth

    app = make_app(tmp_path)
    account_id = add_account(
        app,
        "OTP Race Veterinarian",
        "Veterinarian",
        phone="555-0198",
    )
    with app.app_context():
        conn = get_db_connection()
        conn.execute("UPDATE users SET password_hash = NULL WHERE id = ?", (account_id,))
        conn.commit()
        conn.close()

    monkeypatch.setattr(auth, "generate_otp", lambda: "234567")
    former_account = app.test_client()
    response = former_account.post("/login", data={
        "name": "OTP Race Veterinarian",
        "phone": "555-0198",
    })
    assert response.status_code == 302

    admin = app.test_client()
    login_as_admin(admin)
    assert delete(admin, "Veterinarian", account_id).status_code == 302

    response = former_account.post("/verify-otp", data={"otp": "234567"})
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/login")
    with former_account.session_transaction() as session:
        assert "user" not in session
        assert "login_otp" not in session


def test_deleted_account_session_is_invalidated(tmp_path):
    app = make_app(tmp_path)
    account_id = add_account(
        app,
        "Session Removed Shelter",
        "Pet Shelter",
        profile={"shelter_registration": {
            "registration_complete": True,
            "submitted_at": "2026-10-25T12:00:00",
            "verification_status": "Approved",
        }},
    )
    former_account = app.test_client()
    admin = app.test_client()
    response = former_account.post("/password-login", data={
        "name": "Session Removed Shelter",
        "password": "test-password",
    })
    assert response.status_code == 302
    login_as_admin(admin)
    assert delete(admin, "Pet Shelter", account_id).status_code == 302

    protected = former_account.get("/shelter-dashboard")
    assert protected.status_code == 302
    assert protected.headers["Location"].endswith("/login")
    with former_account.session_transaction() as session:
        assert "user" not in session


def test_non_admin_cannot_delete_account(tmp_path):
    app = make_app(tmp_path)
    target_id = add_account(app, "Protected Shelter", "Pet Shelter")

    with app.test_client() as client:
        with client.session_transaction() as session:
            session["user"] = {"name": "Regular User"}
            session["_csrf_token"] = "test-csrf-token"
        response = delete(client, "Pet Shelter", target_id)

    assert response.status_code == 302
    assert account_exists(app, target_id)


def test_delete_requires_post_and_valid_csrf_token(tmp_path):
    app = make_app(tmp_path)
    target_id = add_account(app, "CSRF Protected Vet", "Veterinarian")

    with app.test_client() as client:
        login_as_admin(client)
        get_response = client.get(f"/admin/veterinarians/{target_id}/delete")
        invalid_csrf = delete(client, "Veterinarian", target_id, "invalid-token")

    assert get_response.status_code == 405
    assert invalid_csrf.status_code == 400
    assert account_exists(app, target_id)


def test_invalid_ids_and_wrong_roles_are_rejected(tmp_path):
    app = make_app(tmp_path)
    adopter_id = add_account(app, "Not A Shelter", "Adopter")

    with app.test_client() as client:
        login_as_admin(client)
        missing_id = delete(client, "Pet Shelter", adopter_id + 100)
        wrong_role = delete(client, "Pet Shelter", adopter_id)

    assert missing_id.status_code == 404
    assert wrong_role.status_code == 404
    assert account_exists(app, adopter_id)


@pytest.mark.parametrize(
    ("role", "table", "foreign_key"),
    [
        ("Pet Shelter", "pets", "shelter_id"),
        ("Veterinarian", "appointments", "veterinarian_id"),
    ],
)
def test_deletion_anonymizes_shared_history_and_keeps_other_users(tmp_path, role, table, foreign_key):
    app = make_app(tmp_path)
    target_id = add_account(app, f"Referenced {role}", role)
    shelter_id = target_id if role == "Pet Shelter" else add_account(app, "Appointment Shelter", "Pet Shelter")
    veterinarian_id = target_id if role == "Veterinarian" else add_account(app, "Appointment Veterinarian", "Veterinarian")
    adopter_id = add_account(app, "Appointment Adopter", "Adopter")

    with app.app_context():
        image_directory = tmp_path / "project" / "static" / "uploads"
        image_directory.mkdir(parents=True)
        (image_directory / "history.jpg").write_bytes(b"pet image")
        conn = get_db_connection()
        pet_cursor = conn.execute(
            "INSERT INTO pets (shelter_id, name, pet_type, description, image_path) "
            "VALUES (?, ?, ?, ?, ?)",
            (shelter_id, "History Pet", "dog", "History fixture", "static/uploads/history.jpg"),
        )
        if table == "appointments":
            conn.execute(
                "INSERT INTO appointments "
                "(adopter_id, pet_id, veterinarian_id, appointment_date, appointment_time, reason) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (adopter_id, pet_cursor.lastrowid, veterinarian_id, "2026-10-25", "10:00", "Checkup"),
            )
        conn.commit()
        conn.close()

    with app.test_client() as client:
        login_as_admin(client)
        response = delete(client, role, target_id)

    assert response.status_code == 302
    assert not account_exists(app, target_id)
    with app.app_context():
        conn = get_db_connection()
        assert conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {foreign_key} = ?", (target_id,)).fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM users WHERE id = ?", (adopter_id,)).fetchone()[0] == 1
        if table == "pets":
            pet = conn.execute(
                "SELECT shelter_id, status FROM pets WHERE name = 'History Pet'"
            ).fetchone()
            assert pet["shelter_id"] is None
            assert pet["status"] == "Unavailable"
        else:
            appointment = conn.execute(
                "SELECT veterinarian_id, status FROM appointments WHERE reason = 'Checkup'"
            ).fetchone()
            assert appointment["veterinarian_id"] is None
            assert appointment["status"] == "Cancelled"
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        conn.close()


def test_unique_veterinarian_upload_is_removed_and_shared_upload_is_retained(tmp_path):
    app = make_app(tmp_path)
    unique_key = "vet_profile_photo_" + "a" * 32 + ".jpg"
    shared_key = "vet_registration_certificate_" + "b" * 32 + ".pdf"
    profile = {
        "veterinarian_registration": {
            "files": {
                "profile_photo": {"storage_key": unique_key},
                "registration_certificate": {"storage_key": shared_key},
            }
        }
    }
    target_id = add_account(app, "File Owner Veterinarian", "Veterinarian", profile)
    add_account(app, "Other Veterinarian", "Veterinarian", {
        "veterinarian_registration": {"files": {"legacy": {"storage_key": shared_key}}}
    })
    upload_dir = tmp_path / "project" / "instance" / "uploads" / "veterinarians"
    upload_dir.mkdir(parents=True)
    unique_path = upload_dir / unique_key
    shared_path = upload_dir / shared_key
    unique_path.write_bytes(b"exclusive")
    shared_path.write_bytes(b"shared")

    with app.test_client() as client:
        login_as_admin(client)
        response = delete(client, "Veterinarian", target_id)

    assert response.status_code == 302
    assert not unique_path.exists()
    assert shared_path.read_bytes() == b"shared"


def test_shelter_upload_removal_preserves_a_file_referenced_by_another_account(tmp_path):
    app = make_app(tmp_path)
    target_id = add_account(app, "File Owner Shelter", "Pet Shelter", {
        "verification": {
            "registration_certificate": "/static/uploads/shelter-owned.pdf",
            "representative_id": "/static/uploads/shared-shelter.jpg",
        }
    })
    add_account(app, "Other Shelter", "Pet Shelter", {
        "verification": {"shelter_photograph": "/static/uploads/shared-shelter.jpg"}
    })
    upload_dir = tmp_path / "project" / "static" / "uploads"
    upload_dir.mkdir(parents=True)
    exclusive_file = upload_dir / "shelter-owned.pdf"
    shared_file = upload_dir / "shared-shelter.jpg"
    exclusive_file.write_bytes(b"exclusive document")
    shared_file.write_bytes(b"shared image")

    with app.test_client() as client:
        login_as_admin(client)
        response = delete(client, "Pet Shelter", target_id)

    assert response.status_code == 302
    assert not exclusive_file.exists()
    assert shared_file.read_bytes() == b"shared image"


def test_veterinarian_delete_retains_anonymized_history_and_preserves_other_vet_data(tmp_path):
    app = make_app(tmp_path)
    target_id = add_account(app, "History Veterinarian", "Veterinarian")
    other_vet_id = add_account(app, "Unrelated Veterinarian", "Veterinarian")
    shelter_id = add_account(app, "History Pet Shelter", "Pet Shelter")
    adopter_id = add_account(app, "History Adopter", "Adopter")
    image_directory = tmp_path / "project" / "static" / "uploads"
    image_directory.mkdir(parents=True)
    (image_directory / "history.jpg").write_bytes(b"pet image")

    with app.app_context():
        conn = get_db_connection()
        pet_id = conn.execute(
            "INSERT INTO pets (shelter_id, name, pet_type, description, image_path) "
            "VALUES (?, ?, ?, ?, ?)",
            (shelter_id, "History Pet", "dog", "History fixture", "static/uploads/history.jpg"),
        ).lastrowid
        conn.execute(
            "INSERT INTO adoption_requests (adopter_id, pet_id, status) "
            "VALUES (?, ?, 'Completed')",
            (adopter_id, pet_id),
        )
        target_appointment = conn.execute(
            "INSERT INTO appointments "
            "(adopter_id, pet_id, veterinarian_id, appointment_date, appointment_time, reason) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (adopter_id, pet_id, target_id, "2026-10-25", "10:00", "Former vet visit"),
        ).lastrowid
        conn.execute(
            "INSERT INTO appointments "
            "(adopter_id, pet_id, veterinarian_id, appointment_date, appointment_time, reason) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (adopter_id, pet_id, other_vet_id, "2026-10-26", "11:00", "Unrelated vet visit"),
        )
        conn.execute(
            "INSERT INTO medical_records "
            "(pet_id, veterinarian_id, consultation_date, reason, diagnosis) "
            "VALUES (?, ?, ?, ?, ?)",
            (pet_id, target_id, "2026-10-25", "Checkup", "Healthy"),
        )
        conn.execute(
            "INSERT INTO vaccination_records "
            "(pet_id, veterinarian_id, vaccine_name, vaccination_date) "
            "VALUES (?, ?, ?, ?)",
            (pet_id, target_id, "Rabies", "2026-10-25"),
        )
        conn.execute(
            "INSERT INTO notifications "
            "(adopter_id, appointment_id, event_type, event_key, title, message) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (adopter_id, target_appointment, "appointment_created", "appointment:target", "Visit", "Visit scheduled"),
        )
        conn.execute(
            "INSERT INTO notifications "
            "(veterinarian_id, event_type, event_key, title, message) "
            "VALUES (?, ?, ?, ?, ?)",
            (target_id, "appointment_assigned", "vet:target", "Visit", "Visit assigned"),
        )
        conn.commit()
        conn.close()

    with app.test_client() as client:
        login_as_admin(client)
        response = delete(client, "Veterinarian", target_id)

    assert response.status_code == 302
    assert not account_exists(app, target_id)
    with app.app_context():
        conn = get_db_connection()
        assert conn.execute("SELECT COUNT(*) FROM appointments").fetchone()[0] == 2
        retained_appointment = conn.execute(
            "SELECT veterinarian_id, status FROM appointments WHERE id = ?",
            (target_appointment,),
        ).fetchone()
        assert retained_appointment["veterinarian_id"] is None
        assert retained_appointment["status"] == "Cancelled"
        assert conn.execute(
            "SELECT COUNT(*) FROM medical_records WHERE veterinarian_id IS NULL"
        ).fetchone()[0] == 1
        assert conn.execute(
            "SELECT COUNT(*) FROM vaccination_records WHERE veterinarian_id IS NULL"
        ).fetchone()[0] == 1
        assert conn.execute(
            "SELECT COUNT(*) FROM notifications WHERE veterinarian_id = ?",
            (target_id,),
        ).fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM notifications WHERE adopter_id = ?",
            (adopter_id,),
        ).fetchone()[0] == 2
        assert conn.execute(
            "SELECT COUNT(*) FROM appointments WHERE veterinarian_id = ?",
            (other_vet_id,),
        ).fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM users WHERE id = ?", (other_vet_id,)).fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM users WHERE id = ?", (adopter_id,)).fetchone()[0] == 1
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        conn.close()
    with app.test_client() as adopter:
        with adopter.session_transaction() as session:
            session["user"] = {"name": "History Adopter"}
            session["selected_role"] = "Adopter"
        assert "Former veterinarian" in adopter.get("/appointments").get_data(as_text=True)
        health = adopter.get("/pet-health").get_data(as_text=True)
        assert "Rabies" in health
        assert "Former veterinarian" in health


def test_shelter_delete_retains_adopter_history_and_cancels_open_requests(tmp_path):
    app = make_app(tmp_path)
    shelter_id = add_account(app, "History Shelter", "Pet Shelter")
    adopter_id = add_account(app, "Shelter History Adopter", "Adopter")
    image_path = tmp_path / "project" / "static" / "uploads" / "adopted-pet.jpg"
    image_path.parent.mkdir(parents=True)
    image_path.write_bytes(b"retained pet image")
    with app.app_context():
        conn = get_db_connection()
        pet_id = conn.execute(
            "INSERT INTO pets (shelter_id, name, pet_type, description, image_path) "
            "VALUES (?, ?, ?, ?, ?)",
            (shelter_id, "Adopter Pet", "dog", "Retained history", "static/uploads/adopted-pet.jpg"),
        ).lastrowid
        request_id = conn.execute(
            "INSERT INTO adoption_requests (adopter_id, pet_id) VALUES (?, ?)",
            (adopter_id, pet_id),
        ).lastrowid
        conn.commit()
        conn.close()

    with app.test_client() as client:
        login_as_admin(client)
        assert delete(client, "Pet Shelter", shelter_id).status_code == 302

    with app.app_context():
        conn = get_db_connection()
        pet = conn.execute(
            "SELECT shelter_id, status FROM pets WHERE id = ?", (pet_id,)
        ).fetchone()
        adoption = conn.execute(
            "SELECT status FROM adoption_requests WHERE id = ?", (request_id,)
        ).fetchone()
        assert pet["shelter_id"] is None
        assert pet["status"] == "Unavailable"
        assert adoption["status"] == "Cancelled"
        assert conn.execute(
            "SELECT COUNT(*) FROM notifications WHERE adopter_id = ? AND adoption_request_id = ?",
            (adopter_id, request_id),
        ).fetchone()[0] == 1
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        conn.close()
    assert image_path.read_bytes() == b"retained pet image"


def test_delete_confirmation_has_cancel_and_separate_post_submit(tmp_path):
    app = make_app(tmp_path)
    target_id = add_account(app, "Confirmation Shelter", "Pet Shelter")

    with app.test_client() as client:
        login_as_admin(client)
        response = client.get("/admin/shelters")
        html = response.get_data(as_text=True)

    assert response.status_code == 200
    assert "Permanently Delete Account?" in html
    assert "This will permanently delete this account and its associated data." in html
    assert '<form method="dialog">' in html
    assert "Cancel" in html
    assert "Yes, Permanently Delete" in html
    assert re.search(
        rf'<form method="post" action="/admin/shelters/{target_id}/delete">',
        html,
    )
    assert account_exists(app, target_id)
