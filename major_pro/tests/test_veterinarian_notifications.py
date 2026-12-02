import json
import re
from datetime import datetime, timedelta

from main import create_app
from routes.auth import get_db_connection, initialize_database


def make_app(tmp_path):
    app = create_app()
    app.config.update(TESTING=True)
    app.instance_path = str(tmp_path / "instance")
    with app.app_context():
        initialize_database()
    return app


def add_user(app, name, role):
    with app.app_context():
        conn = get_db_connection()
        cursor = conn.execute(
            "INSERT INTO users (name, normalized_name, email, selected_role, profile) VALUES (?, ?, ?, ?, '{}')",
            (name, name.strip().lower(), f"{name.lower().replace(' ', '.')}@example.test", role),
        )
        user_id = cursor.lastrowid
        conn.commit()
        conn.close()
    return user_id


def add_pet(app, shelter_id, name):
    with app.app_context():
        conn = get_db_connection()
        cursor = conn.execute(
            "INSERT INTO pets (shelter_id, name, pet_type, description, image_path, status) VALUES (?, ?, 'dog', 'Friendly dog', ?, 'Adopted')",
            (shelter_id, name, f"uploads/{name.lower()}.jpg"),
        )
        pet_id = cursor.lastrowid
        conn.commit()
        conn.close()
    return pet_id


def complete_adoption(app, adopter_id, pet_id):
    with app.app_context():
        conn = get_db_connection()
        conn.execute(
            "INSERT INTO adoption_requests (adopter_id, pet_id, status) VALUES (?, ?, 'Completed')",
            (adopter_id, pet_id),
        )
        conn.commit()
        conn.close()


def configure_veterinarian(app, veterinarian_id, appointment_date):
    working_day = datetime.strptime(appointment_date, "%Y-%m-%d").strftime("%A")
    registration = {
        "submitted_at": "2026-01-01T12:00:00",
        "verification_status": "Verified",
        "animals_treated": ["dog"],
        "services": ["General Consultation"],
        "consultation_modes": ["Online Consultation"],
        "working_days": [working_day],
        "availability_start": "08:00",
        "availability_end": "17:00",
    }
    with app.app_context():
        conn = get_db_connection()
        conn.execute(
            "UPDATE users SET profile = ? WHERE id = ?",
            (json.dumps({"veterinarian_registration": registration}), veterinarian_id),
        )
        conn.commit()
        conn.close()


def login_as(client, name, role):
    with client.session_transaction() as session:
        session["user"] = {"name": name}
        session["selected_role"] = role
        session["profile"] = {"selected_role": role}


def csrf_token(html):
    match = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert match
    return match.group(1)


def session_csrf_token(client):
    with client.session_transaction() as session:
        return session["_csrf_token"]


def notification_rows(app):
    with app.app_context():
        conn = get_db_connection()
        rows = conn.execute(
            "SELECT * FROM notifications WHERE veterinarian_id IS NOT NULL ORDER BY id"
        ).fetchall()
        conn.close()
    return [dict(row) for row in rows]


def book_appointment(client, pet_id, veterinarian_id, date, time):
    page = client.get("/appointments?book=1")
    return client.post(
        "/appointments",
        data={
            "csrf_token": csrf_token(page.get_data(as_text=True)),
            "pet_id": str(pet_id),
            "veterinarian_id": str(veterinarian_id),
            "appointment_date": date,
            "appointment_time": time,
            "service_type": "General Consultation",
            "consultation_mode": "Online Consultation",
            "reason": "Annual checkup",
            "notes": "Bring prior records.",
        },
    )


def test_veterinarian_notifications_auth_empty_state_and_header_bell(tmp_path):
    app = make_app(tmp_path)
    veterinarian_name = "Empty Vet Notifications"
    add_user(app, veterinarian_name, "Veterinarian")
    with app.test_client() as client:
        assert client.get("/veterinarian/notifications").status_code == 302
        assert client.get("/veterinarian/notifications/read-all").status_code == 405
        login_as(client, veterinarian_name, "Veterinarian")
        response = client.get("/veterinarian/notifications")
        html = response.get_data(as_text=True)
        assert response.status_code == 200
        assert "Stay updated on appointments and pet healthcare activities." in html
        assert "You're all caught up! No notifications yet." in html
        assert 'class="veterinarian-hub-nav__link is-active"' in html
        assert 'class="btn btn-outline-secondary icon-pill notification-bell"' in html
        assert 'href="/veterinarian/notifications"' in html
        assert 'aria-label="Notifications"' in html
        assert notification_rows(app) == []


def test_appointment_events_create_owned_notifications_with_valid_links(tmp_path):
    app = make_app(tmp_path)
    shelter_id = add_user(app, "Vet Event Shelter", "Pet Shelter")
    adopter_name = "Vet Event Adopter"
    adopter_id = add_user(app, adopter_name, "Adopter")
    veterinarian_name = "Vet Event Doctor"
    veterinarian_id = add_user(app, veterinarian_name, "Veterinarian")
    other_veterinarian_name = "Second Event Doctor"
    other_veterinarian_id = add_user(app, other_veterinarian_name, "Veterinarian")
    pet_id = add_pet(app, shelter_id, "Vet Event Pet")
    other_pet_id = add_pet(app, shelter_id, "Other Vet Event Pet")
    complete_adoption(app, adopter_id, pet_id)
    complete_adoption(app, adopter_id, other_pet_id)
    future_date = (datetime.now() + timedelta(days=5)).strftime("%Y-%m-%d")
    configure_veterinarian(app, veterinarian_id, future_date)
    configure_veterinarian(app, other_veterinarian_id, future_date)
    past_date = (datetime.now() - timedelta(days=2)).strftime("%Y-%m-%d")

    with app.test_client() as adopter:
        login_as(adopter, adopter_name, "Adopter")
        assert book_appointment(adopter, pet_id, veterinarian_id, future_date, "09:30").status_code == 302
        assert book_appointment(adopter, other_pet_id, other_veterinarian_id, future_date, "11:30").status_code == 302

    with app.app_context():
        conn = get_db_connection()
        assigned_id = conn.execute(
            "SELECT id FROM appointments WHERE veterinarian_id = ?", (veterinarian_id,)
        ).fetchone()["id"]
        conn.execute(
            "INSERT INTO appointments (adopter_id, pet_id, veterinarian_id, appointment_date, appointment_time, reason) VALUES (?, ?, ?, ?, '10:30', 'Past checkup')",
            (adopter_id, pet_id, veterinarian_id, past_date),
        )
        completed_id = conn.execute("SELECT MAX(id) FROM appointments").fetchone()[0]
        conn.commit()
        conn.close()

    with app.test_client() as veterinarian:
        login_as(veterinarian, veterinarian_name, "Veterinarian")
        for _ in range(3):
            page = veterinarian.get("/veterinarian/notifications")
            html = page.get_data(as_text=True)
            assert page.status_code == 200
            assert f"/veterinarian/appointments/{assigned_id}" in html
            assert "Vet Event Pet" in html
            assert "Other Vet Event Pet" not in html
            assert 'aria-label="Notifications, 1 unread"' in html
        details = veterinarian.get(f"/veterinarian/appointments/{assigned_id}")
        assert details.status_code == 200
        page = veterinarian.get("/veterinarian/notifications")
        assert veterinarian.post(
            f"/veterinarian/appointments/{completed_id}/complete",
            data={"csrf_token": session_csrf_token(veterinarian)},
        ).status_code == 302
        completed_html = veterinarian.get("/veterinarian/notifications").get_data(as_text=True)
        assert "Appointment completed" in completed_html
        assert 'aria-label="Notifications, 2 unread"' in completed_html

    rows = notification_rows(app)
    assigned_rows = [row for row in rows if row["veterinarian_id"] == veterinarian_id]
    other_rows = [row for row in rows if row["veterinarian_id"] == other_veterinarian_id]
    assert [row["event_type"] for row in assigned_rows] == ["appointment_assigned", "appointment_completed"]
    assert [row["event_type"] for row in other_rows] == ["appointment_assigned"]
    assert assigned_rows[0]["appointment_id"] == assigned_id
    assert len(rows) == 3


def test_cancellation_notifications_and_read_state_are_owned_and_persistent(tmp_path):
    app = make_app(tmp_path)
    shelter_id = add_user(app, "Cancellation Vet Notice Shelter", "Pet Shelter")
    adopter_name = "Cancellation Vet Notice Adopter"
    adopter_id = add_user(app, adopter_name, "Adopter")
    veterinarian_name = "Cancellation Vet Notice Doctor"
    veterinarian_id = add_user(app, veterinarian_name, "Veterinarian")
    other_veterinarian_name = "Other Cancellation Doctor"
    other_veterinarian_id = add_user(app, other_veterinarian_name, "Veterinarian")
    pet_id = add_pet(app, shelter_id, "Cancellation Vet Notice Pet")
    other_pet_id = add_pet(app, shelter_id, "Other Cancellation Notice Pet")
    complete_adoption(app, adopter_id, pet_id)
    complete_adoption(app, adopter_id, other_pet_id)
    future_date = (datetime.now() + timedelta(days=4)).strftime("%Y-%m-%d")
    configure_veterinarian(app, veterinarian_id, future_date)
    configure_veterinarian(app, other_veterinarian_id, future_date)

    with app.test_client() as adopter:
        login_as(adopter, adopter_name, "Adopter")
        book_appointment(adopter, pet_id, veterinarian_id, future_date, "08:30")
        book_appointment(adopter, other_pet_id, other_veterinarian_id, future_date, "12:30")
        page = adopter.get("/appointments")
        with app.app_context():
            conn = get_db_connection()
            appointment_id = conn.execute(
                "SELECT id FROM appointments WHERE veterinarian_id = ?", (veterinarian_id,)
            ).fetchone()["id"]
            conn.close()
        assert adopter.post(
            f"/appointments/{appointment_id}/cancel",
            data={"csrf_token": csrf_token(page.get_data(as_text=True))},
        ).status_code == 302

    rows = notification_rows(app)
    own_notification = next(row for row in rows if row["veterinarian_id"] == veterinarian_id and row["event_type"] == "appointment_assigned")
    other_notification = next(row for row in rows if row["veterinarian_id"] == other_veterinarian_id)
    with app.test_client() as veterinarian:
        login_as(veterinarian, veterinarian_name, "Veterinarian")
        page = veterinarian.get("/veterinarian/notifications")
        html = page.get_data(as_text=True)
        assert "Appointment cancelled" in html
        assert "Other Cancellation Notice Pet" not in html
        token = csrf_token(html)
        assert veterinarian.post(
            f"/veterinarian/notifications/{other_notification['id']}/read",
            data={"csrf_token": token},
        ).status_code == 404
        assert veterinarian.post(
            f"/veterinarian/notifications/{own_notification['id']}/read",
            data={"csrf_token": token},
        ).status_code == 302
        refreshed = veterinarian.get("/veterinarian/notifications").get_data(as_text=True)
        assert 'class="adopter-notification__state">Read</span>' in refreshed
        assert veterinarian.post(
            "/veterinarian/notifications/read-all",
            data={"csrf_token": csrf_token(refreshed)},
        ).status_code == 302

    restarted_app = make_app(tmp_path)
    with restarted_app.test_client() as veterinarian:
        login_as(veterinarian, veterinarian_name, "Veterinarian")
        html = veterinarian.get("/veterinarian/notifications").get_data(as_text=True)
        assert "Unread" not in html
        assert "notification-bell__count" not in html
    rows = notification_rows(restarted_app)
    assert all(row["is_read"] == 1 for row in rows if row["veterinarian_id"] == veterinarian_id)
    assert next(row for row in rows if row["id"] == other_notification["id"])["is_read"] == 0


def test_veterinarian_event_notifications_do_not_appear_to_adopter_or_shelter(tmp_path):
    app = make_app(tmp_path)
    shelter_name = "Audience Vet Notice Shelter"
    adopter_name = "Audience Vet Notice Adopter"
    veterinarian_name = "Audience Vet Notice Doctor"
    shelter_id = add_user(app, shelter_name, "Pet Shelter")
    adopter_id = add_user(app, adopter_name, "Adopter")
    veterinarian_id = add_user(app, veterinarian_name, "Veterinarian")
    pet_id = add_pet(app, shelter_id, "Audience Vet Notice Pet")
    complete_adoption(app, adopter_id, pet_id)
    future_date = (datetime.now() + timedelta(days=3)).strftime("%Y-%m-%d")
    configure_veterinarian(app, veterinarian_id, future_date)
    with app.test_client() as adopter:
        login_as(adopter, adopter_name, "Adopter")
        book_appointment(adopter, pet_id, veterinarian_id, future_date, "14:00")
        assert "Appointment scheduled" in adopter.get("/notifications").get_data(as_text=True)
        assert "New appointment assigned" not in adopter.get("/notifications").get_data(as_text=True)
    with app.test_client() as shelter:
        login_as(shelter, shelter_name, "Pet Shelter")
        html = shelter.get("/shelter/notifications").get_data(as_text=True)
        assert "New adoption request" not in html
        assert "New appointment assigned" not in html
    with app.test_client() as veterinarian:
        login_as(veterinarian, veterinarian_name, "Veterinarian")
        html = veterinarian.get("/veterinarian/notifications").get_data(as_text=True)
        assert "New appointment assigned" in html
        assert "Appointment scheduled" not in html
