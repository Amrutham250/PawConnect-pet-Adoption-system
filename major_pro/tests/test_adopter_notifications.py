import json
import re
import sqlite3
from datetime import datetime, timedelta

from main import create_app
from routes.auth import create_adopter_notification, get_db_connection, initialize_database, migrate_database


def make_app(tmp_path, initialize=True):
    app = create_app()
    app.config.update(TESTING=True)
    app.instance_path = str(tmp_path / "instance")
    if initialize:
        with app.app_context():
            initialize_database()
    return app


def add_user(app, name, role):
    with app.app_context():
        conn = get_db_connection()
        cursor = conn.execute(
            "INSERT INTO users (name, normalized_name, selected_role, profile) VALUES (?, ?, ?, '{}')",
            (name, name.lower(), role),
        )
        user_id = cursor.lastrowid
        conn.commit()
        conn.close()
    return user_id


def add_pet(app, shelter_id, name="Milo", status="Available"):
    with app.app_context():
        conn = get_db_connection()
        cursor = conn.execute(
            "INSERT INTO pets (shelter_id, name, pet_type, description, image_path, status) VALUES (?, ?, 'dog', 'Friendly dog', ?, ?)",
            (shelter_id, name, f"uploads/{name.lower()}.jpg", status),
        )
        pet_id = cursor.lastrowid
        conn.commit()
        conn.close()
    return pet_id


def add_request(app, adopter_id, pet_id, status="Pending"):
    with app.app_context():
        conn = get_db_connection()
        cursor = conn.execute(
            "INSERT INTO adoption_requests (adopter_id, pet_id, status) VALUES (?, ?, ?)",
            (adopter_id, pet_id, status),
        )
        request_id = cursor.lastrowid
        conn.commit()
        conn.close()
    return request_id


def add_notice(app, adopter_id, event_key, title, request_id=None):
    with app.app_context():
        conn = get_db_connection()
        create_adopter_notification(
            conn,
            adopter_id,
            "adoption_approved",
            event_key,
            title,
            "A notification for this adopter.",
            request_id,
        )
        conn.commit()
        conn.close()


def login_as(client, name, role="Adopter"):
    with client.session_transaction() as session:
        session["user"] = {"name": name}
        session["selected_role"] = role
        session["profile"] = {"selected_role": role}


def csrf_token(html):
    match = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert match
    return match.group(1)


def notification_rows(app):
    with app.app_context():
        conn = get_db_connection()
        rows = conn.execute("SELECT * FROM notifications ORDER BY id").fetchall()
        conn.close()
    return [dict(row) for row in rows]


def test_adopter_notifications_auth_empty_state_and_refresh(tmp_path):
    app = make_app(tmp_path)
    adopter_name = "Empty Notice Adopter"
    adopter_id = add_user(app, adopter_name, "Adopter")
    with app.test_client() as client:
        assert client.get("/notifications").status_code == 302
        login_as(client, adopter_name)
        for _ in range(3):
            response = client.get("/notifications")
            html = response.get_data(as_text=True)
            assert response.status_code == 200
            assert "Stay updated on your adoption requests and pet-care activities." in html
            assert "You're all caught up! No notifications yet." in html
            assert 'class="adopter-hub-nav__link is-active"' in html
            assert "notification-bell__count" not in html
    assert notification_rows(app) == []
    assert adopter_id


def test_shelter_status_changes_notify_only_affected_adopters(tmp_path):
    app = make_app(tmp_path)
    shelter_name = "Status Notice Shelter"
    adopter_name = "Approved Applicant"
    competing_name = "Competing Applicant"
    shelter_id = add_user(app, shelter_name, "Pet Shelter")
    adopter_id = add_user(app, adopter_name, "Adopter")
    competing_id = add_user(app, competing_name, "Adopter")
    pet_id = add_pet(app, shelter_id, "Status Pet")
    request_id = add_request(app, adopter_id, pet_id)
    competing_request_id = add_request(app, competing_id, pet_id)

    with app.test_client() as shelter:
        login_as(shelter, shelter_name, "Pet Shelter")
        page = shelter.get("/shelter/adoption-requests")
        token = csrf_token(page.get_data(as_text=True))
        approved = shelter.post(
            "/shelter/adoption-requests",
            data={"csrf_token": token, "request_id": request_id, "status": "Approved"},
        )
        assert approved.status_code == 302
        completed = shelter.post(
            "/shelter/adoption-requests",
            data={"csrf_token": token, "request_id": request_id, "status": "Completed"},
        )
        assert completed.status_code == 302
        assert shelter.post(
            "/shelter/adoption-requests",
            data={"csrf_token": token, "request_id": request_id, "status": "Completed"},
        ).status_code == 302

    rows = notification_rows(app)
    adopter_rows = [row for row in rows if row["adopter_id"] == adopter_id]
    competing_rows = [row for row in rows if row["adopter_id"] == competing_id]
    assert [row["event_type"] for row in adopter_rows] == ["adoption_approved", "adoption_completed"]
    assert [row["event_type"] for row in competing_rows] == ["adoption_rejected"]
    assert competing_rows[0]["adoption_request_id"] == competing_request_id

    with app.test_client() as client:
        login_as(client, adopter_name)
        html = client.get("/notifications").get_data(as_text=True)
        assert "Adoption request approved" in html
        assert f"/adoption-requests#request-{request_id}" in html
        assert f"/my-pets#pet-{pet_id}" in html
        assert 'aria-label="Notifications, 2 unread"' in html
        login_as(client, competing_name)
        competing_html = client.get("/notifications").get_data(as_text=True)
        assert "Adoption request rejected" in competing_html
        assert "Adoption request approved" not in competing_html


def test_failed_adoption_transition_does_not_create_notification(tmp_path):
    app = make_app(tmp_path)
    shelter_name = "Failed Status Shelter"
    adopter_name = "Failed Status Applicant"
    shelter_id = add_user(app, shelter_name, "Pet Shelter")
    adopter_id = add_user(app, adopter_name, "Adopter")
    pet_id = add_pet(app, shelter_id, "Unavailable Status Pet", "Unavailable")
    request_id = add_request(app, adopter_id, pet_id)
    with app.test_client() as shelter:
        login_as(shelter, shelter_name, "Pet Shelter")
        page = shelter.get("/shelter/adoption-requests")
        token = csrf_token(page.get_data(as_text=True))
        response = shelter.post(
            "/shelter/adoption-requests",
            data={"csrf_token": token, "request_id": request_id, "status": "Approved"},
        )
        assert response.status_code == 302
    assert not [row for row in notification_rows(app) if row["adopter_id"] == adopter_id]


def test_adopter_cancel_generates_persistent_notice(tmp_path):
    app = make_app(tmp_path)
    shelter_id = add_user(app, "Cancel Notice Shelter", "Pet Shelter")
    adopter_name = "Cancel Notice Applicant"
    adopter_id = add_user(app, adopter_name, "Adopter")
    pet_id = add_pet(app, shelter_id, "Cancel Pet")
    request_id = add_request(app, adopter_id, pet_id)
    with app.test_client() as client:
        login_as(client, adopter_name)
        page = client.get("/adoption-requests")
        response = client.post(
            f"/adoption-requests/{request_id}/cancel",
            data={"csrf_token": csrf_token(page.get_data(as_text=True))},
        )
        assert response.status_code == 302
        assert "Adoption request cancelled" in client.get("/notifications").get_data(as_text=True)
    adopter_rows = [row for row in notification_rows(app) if row["adopter_id"] == adopter_id]
    assert len(adopter_rows) == 1
    assert adopter_rows[0]["event_type"] == "adoption_cancelled"


def test_read_one_and_read_all_are_owned_and_persistent(tmp_path):
    app = make_app(tmp_path)
    owner_name = "Read Notice Owner"
    owner_id = add_user(app, owner_name, "Adopter")
    stranger_name = "Read Notice Stranger"
    stranger_id = add_user(app, stranger_name, "Adopter")
    add_notice(app, owner_id, "owner:first", "Owner notice one")
    add_notice(app, owner_id, "owner:second", "Owner notice two")
    add_notice(app, stranger_id, "stranger:first", "Private stranger notice")

    rows = notification_rows(app)
    owner_notice_ids = [row["id"] for row in rows if row["adopter_id"] == owner_id]
    stranger_notice_id = next(row["id"] for row in rows if row["adopter_id"] == stranger_id)
    with app.test_client() as client:
        login_as(client, owner_name)
        page = client.get("/notifications")
        html = page.get_data(as_text=True)
        token = csrf_token(html)
        assert "Private stranger notice" not in html
        assert 'aria-label="Notifications, 2 unread"' in html
        assert client.post(
            f"/notifications/{stranger_notice_id}/read",
            data={"csrf_token": token},
        ).status_code == 404
        assert client.post(
            f"/notifications/{owner_notice_ids[0]}/read",
            data={"csrf_token": token},
        ).status_code == 302
        assert "Read</span>" in client.get("/notifications").get_data(as_text=True)
        assert client.post(
            "/notifications/read-all",
            data={"csrf_token": token},
        ).status_code == 302

    restarted_app = make_app(tmp_path)
    with restarted_app.test_client() as client:
        login_as(client, owner_name)
        html = client.get("/notifications").get_data(as_text=True)
        assert "Unread" not in html
        assert "notification-bell__count" not in html
    persisted = notification_rows(restarted_app)
    assert all(row["is_read"] == 1 for row in persisted if row["adopter_id"] == owner_id)
    assert next(row for row in persisted if row["id"] == stranger_notice_id)["is_read"] == 0


def test_successful_appointment_events_are_persisted_without_refresh_duplicates(tmp_path):
    app = make_app(tmp_path)
    shelter_id = add_user(app, "Appointment Notice Shelter", "Pet Shelter")
    adopter_name = "Appointment Notice Adopter"
    adopter_id = add_user(app, adopter_name, "Adopter")
    veterinarian_name = "Appointment Notice Vet"
    veterinarian_id = add_user(app, veterinarian_name, "Veterinarian")
    pet_id = add_pet(app, shelter_id, "Appointment Notice Pet", "Adopted")
    request_id = add_request(app, adopter_id, pet_id, "Completed")
    appointment_date = (datetime.now() + timedelta(days=4)).strftime("%Y-%m-%d")
    appointment_day = datetime.strptime(appointment_date, "%Y-%m-%d").strftime("%A")
    with app.app_context():
        conn = get_db_connection()
        conn.execute(
            "UPDATE users SET profile = ? WHERE id = ?",
            (json.dumps({"veterinarian_registration": {
                "submitted_at": "2026-01-01T12:00:00",
                "verification_status": "Verified",
                "animals_treated": ["dog"],
                "services": ["General Consultation"],
                "consultation_modes": ["Online Consultation"],
                "working_days": [appointment_day],
                "availability_start": "09:00",
                "availability_end": "17:00",
            }}), veterinarian_id),
        )
        conn.commit()
        conn.close()

    with app.test_client() as client:
        login_as(client, adopter_name)
        page = client.get("/appointments?book=1")
        token = csrf_token(page.get_data(as_text=True))
        response = client.post(
            "/appointments",
            data={
                "csrf_token": token,
                "pet_id": pet_id,
                "veterinarian_id": veterinarian_id,
                "appointment_date": appointment_date,
                "appointment_time": "10:00",
                "service_type": "General Consultation",
                "consultation_mode": "Online Consultation",
                "reason": "Wellness visit",
                "notes": "",
            },
        )
        assert response.status_code == 302
        page = client.get("/appointments")
        with app.app_context():
            conn = get_db_connection()
            appointment_id = conn.execute("SELECT id FROM appointments").fetchone()["id"]
            conn.close()
        assert client.post(
            f"/appointments/{appointment_id}/cancel",
            data={"csrf_token": csrf_token(page.get_data(as_text=True))},
        ).status_code == 302
        for _ in range(3):
            client.get("/notifications")

    event_types = [row["event_type"] for row in notification_rows(app) if row["adopter_id"] == adopter_id]
    assert event_types == ["appointment_created", "appointment_cancelled"]

    past_date = (datetime.now() - timedelta(days=2)).strftime("%Y-%m-%d")
    with app.app_context():
        conn = get_db_connection()
        conn.execute(
            "INSERT INTO appointments (adopter_id, pet_id, veterinarian_id, appointment_date, appointment_time, reason) VALUES (?, ?, ?, ?, '10:00', 'Completed visit')",
            (adopter_id, pet_id, veterinarian_id, past_date),
        )
        conn.commit()
        conn.close()
    with app.test_client() as veterinarian:
        login_as(veterinarian, veterinarian_name, "Veterinarian")
        page = veterinarian.get("/veterinarian/appointments")
        with app.app_context():
            conn = get_db_connection()
            appointment_id = conn.execute("SELECT MAX(id) FROM appointments").fetchone()[0]
            conn.close()
        response = veterinarian.post(
            f"/veterinarian/appointments/{appointment_id}/complete",
            data={"csrf_token": csrf_token(page.get_data(as_text=True))},
        )
        assert response.status_code == 302

    event_types = [row["event_type"] for row in notification_rows(app) if row["adopter_id"] == adopter_id]
    assert event_types[-1] == "appointment_completed"
    assert request_id


def test_legacy_shelter_notifications_survive_schema_migration(tmp_path):
    app = make_app(tmp_path, initialize=False)
    instance_dir = tmp_path / "instance"
    instance_dir.mkdir(parents=True, exist_ok=True)
    database_path = instance_dir / "users.db"
    conn = sqlite3.connect(database_path)
    conn.executescript(
        """
        CREATE TABLE users (
            id INTEGER PRIMARY KEY, name TEXT NOT NULL, normalized_name TEXT NOT NULL UNIQUE,
            phone TEXT, email TEXT, password_hash TEXT, selected_role TEXT, profile TEXT
        );
        CREATE TABLE pets (
            id INTEGER PRIMARY KEY AUTOINCREMENT, shelter_id INTEGER NOT NULL REFERENCES users(id),
            name TEXT NOT NULL, pet_type TEXT NOT NULL, description TEXT NOT NULL,
            image_path TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'Available',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE adoption_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT, adopter_id INTEGER NOT NULL REFERENCES users(id),
            pet_id INTEGER NOT NULL REFERENCES pets(id), requested_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            status TEXT NOT NULL DEFAULT 'Pending'
        );
        CREATE TABLE notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT, shelter_id INTEGER NOT NULL REFERENCES users(id),
            adoption_request_id INTEGER NOT NULL REFERENCES adoption_requests(id), event_type TEXT NOT NULL,
            event_key TEXT NOT NULL UNIQUE, title TEXT NOT NULL, message TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, is_read INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX notifications_by_shelter_created
            ON notifications (shelter_id, created_at DESC, id DESC);
        INSERT INTO users (id, name, normalized_name, selected_role, profile)
            VALUES (1, 'Legacy Shelter', 'legacy shelter', 'Pet Shelter', '{}'),
                   (2, 'Legacy Adopter', 'legacy adopter', 'Adopter', '{}');
        INSERT INTO pets (id, shelter_id, name, pet_type, description, image_path, status)
            VALUES (1, 1, 'Legacy Pet', 'dog', 'A pet', 'legacy.jpg', 'Available');
        INSERT INTO adoption_requests (id, adopter_id, pet_id, status) VALUES (1, 2, 1, 'Pending');
        INSERT INTO notifications (id, shelter_id, adoption_request_id, event_type, event_key, title, message)
            VALUES (1, 1, 1, 'request_submitted', 'request_submitted:1', 'Existing notice', 'Preserve this notice');
        """
    )
    conn.close()

    backup_path = tmp_path / "users.db.pre-migration.bak"
    with app.app_context():
        migrate_database(str(backup_path))

    with app.test_client() as client:
        login_as(client, "Legacy Shelter", "Pet Shelter")
        page = client.get("/shelter/notifications")
        html = page.get_data(as_text=True)
        assert page.status_code == 200
        assert "Existing notice" in html

    with app.app_context():
        conn = get_db_connection()
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(notifications)")}
        conn.close()
    assert "adopter_id" in columns
    preserved = notification_rows(app)
    assert len(preserved) == 1
    assert preserved[0]["shelter_id"] == 1
    assert preserved[0]["title"] == "Existing notice"