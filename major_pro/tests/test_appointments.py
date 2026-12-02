import json
import re
import sqlite3
from datetime import datetime, timedelta

from main import create_app
from routes.auth import get_db_connection, initialize_database, migrate_database


def make_app(tmp_path, initialize=True):
    app = create_app()
    app.config.update(TESTING=True)
    app.instance_path = str(tmp_path / "instance")
    if initialize:
        with app.app_context():
            initialize_database()
    app.static_folder = str(tmp_path / "static")
    return app


def add_user(app, name, role):
    with app.app_context():
        conn = get_db_connection()
        cursor = conn.execute(
            "INSERT INTO users (name, normalized_name, email, selected_role, profile) VALUES (?, ?, ?, ?, '{}')",
            (name, name.lower(), f"{name.lower().replace(' ', '.')}@example.test", role),
        )
        user_id = cursor.lastrowid
        conn.commit()
        conn.close()
    return user_id


def add_pet(app, shelter_id, name="Milo", status="Adopted", pet_type="dog"):
    with app.app_context():
        conn = get_db_connection()
        cursor = conn.execute(
            "INSERT INTO pets (shelter_id, name, pet_type, description, image_path, status) VALUES (?, ?, ?, ?, ?, ?)",
            (shelter_id, name, pet_type, f"Friendly {pet_type}", f"uploads/{name.lower()}.jpg", status),
        )
        pet_id = cursor.lastrowid
        conn.commit()
        conn.close()
    return pet_id


def add_completed_adoption(app, adopter_id, pet_id):
    with app.app_context():
        conn = get_db_connection()
        conn.execute(
            "INSERT INTO adoption_requests (adopter_id, pet_id, status) VALUES (?, ?, 'Completed')",
            (adopter_id, pet_id),
        )
        conn.commit()
        conn.close()


def set_veterinarian_registration(app, veterinarian_id, **overrides):
    registration = {
        "submitted_at": "2026-01-01T12:00:00",
        "verification_status": "Verified",
        "specialization": "General Practice",
        "animals_treated": ["dog"],
        "services": ["General Consultation", "Vaccination"],
        "consultation_modes": ["Online Consultation", "Home Visit"],
        "working_days": ["Monday"],
        "availability_start": "09:00",
        "availability_end": "17:00",
    }
    registration.update(overrides)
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


def appointment_data(token, pet_id, veterinarian_id, appointment_date=None, appointment_time="10:00", **overrides):
    values = {
        "csrf_token": token,
        "pet_id": str(pet_id),
        "veterinarian_id": str(veterinarian_id),
        "appointment_date": appointment_date or (datetime.now() + timedelta(days=3)).strftime("%Y-%m-%d"),
        "appointment_time": appointment_time,
        "service_type": "General Consultation",
        "consultation_mode": "Online Consultation",
        "reason": "Annual wellness check",
        "notes": "Please review the previous vaccination record.",
    }
    values.update(overrides)
    return values


def appointment_rows(app):
    with app.app_context():
        conn = get_db_connection()
        rows = conn.execute("SELECT * FROM appointments ORDER BY id").fetchall()
        conn.close()
    return [dict(row) for row in rows]


def test_adopter_appointments_requires_auth_and_shows_empty_state(tmp_path):
    app = make_app(tmp_path)
    add_user(app, "Appointments Adopter", "Adopter")

    with app.test_client() as client:
        assert client.get("/appointments").status_code == 302
        login_as(client, "Appointments Adopter", "Adopter")
        response = client.get("/appointments")
        html = response.get_data(as_text=True)
        assert response.status_code == 200
        assert "Appointments" in html
        assert "Schedule and manage veterinary appointments for your pets." in html
        assert "No upcoming appointments." in html
        assert "adopter-hub-nav__link is-active" in html


def test_deactivated_veterinarian_is_not_offered_for_new_appointments(tmp_path):
    app = make_app(tmp_path)
    shelter_id = add_user(app, "Archived Vet Shelter", "Pet Shelter")
    adopter_name = "Archived Vet Adopter"
    adopter_id = add_user(app, adopter_name, "Adopter")
    veterinarian_id = add_user(app, "Dr Archived Vet", "Veterinarian")
    with app.app_context():
        conn = get_db_connection()
        conn.execute(
            "UPDATE users SET profile = ? WHERE id = ?",
            (json.dumps({"account_status": "deactivated"}), veterinarian_id),
        )
        conn.commit()
        conn.close()
    pet_id = add_pet(app, shelter_id)
    add_completed_adoption(app, adopter_id, pet_id)

    with app.test_client() as client:
        login_as(client, adopter_name, "Adopter")
        html = client.get("/appointments?book=1").get_data(as_text=True)
        assert "Dr Archived Vet" not in html
        assert "No registered veterinarians are available yet." in html

    with app.test_client() as archived_vet:
        login_as(archived_vet, "Dr Archived Vet", "Veterinarian")
        assert archived_vet.get("/veterinarian/appointments").status_code == 403


def test_verified_veterinarians_who_treat_selected_pet_are_offered_and_bookable(tmp_path):
    app = make_app(tmp_path)
    shelter_id = add_user(app, "Eligible Vet Shelter", "Pet Shelter")
    adopter_name = "Eligible Vet Adopter"
    adopter_id = add_user(app, adopter_name, "Adopter")
    eligible_id = add_user(app, "Dr Eligible Real Vet", "Veterinarian")
    pending_id = add_user(app, "Dr Pending Vet", "Veterinarian")
    rejected_id = add_user(app, "Dr Rejected Vet", "Veterinarian")
    deactivated_id = add_user(app, "Dr Deactivated Vet", "Veterinarian")
    set_veterinarian_registration(app, eligible_id)
    set_veterinarian_registration(app, pending_id, verification_status="Pending")
    set_veterinarian_registration(app, rejected_id, verification_status="Rejected")
    with app.app_context():
        conn = get_db_connection()
        conn.execute(
            "UPDATE users SET profile = ? WHERE id = ?",
            (json.dumps({"account_status": "deactivated"}), deactivated_id),
        )
        conn.commit()
        conn.close()
    pet_id = add_pet(app, shelter_id, "Eligible Appointment Pet", pet_type="dog")
    add_completed_adoption(app, adopter_id, pet_id)
    next_monday = datetime.now().date() + timedelta(days=(7 - datetime.now().weekday()) % 7 or 7)
    appointment_date = next_monday.strftime("%Y-%m-%d")

    with app.test_client() as client:
        login_as(client, adopter_name, "Adopter")
        page = client.get("/appointments?book=1")
        html = page.get_data(as_text=True)
        assert "Dr Eligible Real Vet" in html
        assert "data-animals='[&#34;dog&#34;]'" in html or 'data-animals=\'["dog"]\'' in html
        assert "Dr Pending Vet" not in html
        assert "Dr Rejected Vet" not in html
        assert "Dr Deactivated Vet" not in html
        response = client.post(
            "/appointments",
            data=appointment_data(
                csrf_token(html),
                pet_id,
                eligible_id,
                appointment_date=appointment_date,
                service_type="General Consultation",
                consultation_mode="Online Consultation",
            ),
        )
        assert response.status_code == 302
        saved = appointment_rows(app)
        assert len(saved) == 1
        assert saved[0]["adopter_id"] == adopter_id
        assert saved[0]["pet_id"] == pet_id
        assert saved[0]["veterinarian_id"] == eligible_id

        rejected_booking = client.post(
            "/appointments",
            data=appointment_data(
                csrf_token(html),
                pet_id,
                deactivated_id,
                appointment_date=(next_monday + timedelta(days=7)).strftime("%Y-%m-%d"),
                service_type="General Consultation",
                consultation_mode="Online Consultation",
            ),
        )
        assert rejected_booking.status_code == 200
        assert "This veterinarian is not available for appointments." in rejected_booking.get_data(as_text=True)


def test_unavailable_veterinarian_stays_selected_with_clear_validation_message(tmp_path):
    app = make_app(tmp_path)
    shelter_id = add_user(app, "Schedule Retention Shelter", "Pet Shelter")
    adopter_name = "Schedule Retention Adopter"
    adopter_id = add_user(app, adopter_name, "Adopter")
    veterinarian_id = add_user(app, "Dr Schedule Retention", "Veterinarian")
    set_veterinarian_registration(app, veterinarian_id)
    pet_id = add_pet(app, shelter_id, "Schedule Retention Pet", pet_type="dog")
    add_completed_adoption(app, adopter_id, pet_id)
    next_monday = datetime.now().date() + timedelta(days=(7 - datetime.now().weekday()) % 7 or 7)
    next_tuesday = next_monday + timedelta(days=1)

    with app.test_client() as client:
        login_as(client, adopter_name, "Adopter")
        page = client.get("/appointments?book=1")
        token = csrf_token(page.get_data(as_text=True))
        invalid_requests = (
            appointment_data(token, pet_id, veterinarian_id, appointment_date=next_tuesday.strftime("%Y-%m-%d")),
            appointment_data(
                token,
                pet_id,
                veterinarian_id,
                appointment_date=next_monday.strftime("%Y-%m-%d"),
                appointment_time="18:00",
            ),
            appointment_data(
                token,
                pet_id,
                veterinarian_id,
                appointment_date=next_monday.strftime("%Y-%m-%d"),
                service_type="Unavailable Service",
                consultation_mode="Online Consultation",
            ),
            appointment_data(
                token,
                pet_id,
                veterinarian_id,
                appointment_date=next_monday.strftime("%Y-%m-%d"),
                service_type="General Consultation",
                consultation_mode="Unavailable Mode",
            ),
        )
        for data in invalid_requests:
            response = client.post("/appointments", data=data)
            html = response.get_data(as_text=True)
            assert response.status_code == 200
            assert f'<option value="{veterinarian_id}"' in html
            assert f'<option value="{veterinarian_id}"' in html and "selected" in html.split(
                f'<option value="{veterinarian_id}"', 1
            )[1].split(">", 1)[0]
            assert (
                "This veterinarian does not offer the selected pet, service, or mode, "
                "or is not available on the selected date or time."
            ) in html
        assert appointment_rows(app) == []

        page = client.get("/appointments?book=1")
        script = page.get_data(as_text=True)
        assert "appointment-veterinarian-availability" in script
        assert "veterinarianSelect.value = ''" not in script
        assert "[petSelect, veterinarianSelect, serviceSelect, modeSelect, dateInput]" in script
        assert "veterinarianId," in script
        assert "data-selected-time" in script


def test_appointment_availability_returns_registered_hours_and_available_ampm_slots(tmp_path):
    app = make_app(tmp_path)
    shelter_id = add_user(app, "Slot Availability Shelter", "Pet Shelter")
    adopter_name = "Slot Availability Adopter"
    adopter_id = add_user(app, adopter_name, "Adopter")
    other_adopter_id = add_user(app, "Slot Availability Other Adopter", "Adopter")
    veterinarian_id = add_user(app, "Dr Slot Availability", "Veterinarian")
    set_veterinarian_registration(
        app,
        veterinarian_id,
        availability_start="09:00",
        availability_end="11:00",
    )
    pet_id = add_pet(app, shelter_id, "Slot Availability Pet")
    add_completed_adoption(app, adopter_id, pet_id)
    next_monday = datetime.now().date() + timedelta(days=(7 - datetime.now().weekday()) % 7 or 7)
    appointment_date = next_monday.strftime("%Y-%m-%d")
    with app.app_context():
        conn = get_db_connection()
        conn.execute(
            """
            INSERT INTO appointments
                (adopter_id, pet_id, veterinarian_id, appointment_date, appointment_time, reason)
            VALUES (?, ?, ?, ?, '09:30', 'Existing appointment')
            """,
            (other_adopter_id, pet_id, veterinarian_id, appointment_date),
        )
        conn.commit()
        conn.close()

    with app.test_client() as client:
        login_as(client, adopter_name, "Adopter")
        page = client.get("/appointments?book=1").get_data(as_text=True)
        assert 'id="appointment-time" name="appointment_time"' in page
        assert 'type="time"' not in page
        assert "loadAvailableSlots" in page
        assert "[petSelect, veterinarianSelect, serviceSelect, modeSelect, dateInput]" in page
        assert "Dr Slot Availability" in page
        response = client.get(
            "/appointments/availability",
            query_string={
                "pet_id": pet_id,
                "veterinarian_id": veterinarian_id,
                "date": appointment_date,
                "service_type": "General Consultation",
                "consultation_mode": "Online Consultation",
            },
        )
        assert response.status_code == 200
        payload = response.get_json()
        assert payload["schedule"]["start"] == "09:00"
        assert payload["schedule"]["end"] == "11:00"
        assert [slot["value"] for slot in payload["slots"]] == ["09:00", "10:00", "10:30"]
        assert [slot["label"] for slot in payload["slots"]] == ["9:00 AM", "10:00 AM", "10:30 AM"]

        unavailable_date = (next_monday + timedelta(days=1)).strftime("%Y-%m-%d")
        unavailable = client.get(
            "/appointments/availability",
            query_string={"pet_id": pet_id, "veterinarian_id": veterinarian_id, "date": unavailable_date},
        ).get_json()
        assert unavailable["slots"] == []
        assert "not available for the selected pet or date" in unavailable["message"]


def test_appointment_availability_requires_configured_working_hours_and_excludes_past_slots(tmp_path):
    app = make_app(tmp_path)
    shelter_id = add_user(app, "No Hours Shelter", "Pet Shelter")
    adopter_name = "No Hours Adopter"
    adopter_id = add_user(app, adopter_name, "Adopter")
    unconfigured_vet_id = add_user(app, "Dr No Hours", "Veterinarian")
    today_vet_id = add_user(app, "Dr Today Hours", "Veterinarian")
    now = datetime.now()
    today = now.date()
    set_veterinarian_registration(
        app,
        today_vet_id,
        working_days=[today.strftime("%A")],
        availability_start="00:00",
        availability_end="23:30",
    )
    pet_id = add_pet(app, shelter_id, "No Hours Pet")
    add_completed_adoption(app, adopter_id, pet_id)

    with app.test_client() as client:
        login_as(client, adopter_name, "Adopter")
        unconfigured = client.get(
            "/appointments/availability",
            query_string={"pet_id": pet_id, "veterinarian_id": unconfigured_vet_id, "date": today.isoformat()},
        ).get_json()
        assert unconfigured["slots"] == []
        assert "has not configured working hours" in unconfigured["message"]

        response = client.get(
            "/appointments/availability",
            query_string={"pet_id": pet_id, "veterinarian_id": today_vet_id, "date": today.isoformat()},
        )
        assert response.status_code == 200
        slots = response.get_json()["slots"]
        assert all(datetime.combine(today, datetime.strptime(slot["value"], "%H:%M").time()) > now for slot in slots)


def test_booking_rejects_time_not_generated_by_veterinarian_schedule(tmp_path):
    app = make_app(tmp_path)
    shelter_id = add_user(app, "Invalid Slot Shelter", "Pet Shelter")
    adopter_name = "Invalid Slot Adopter"
    adopter_id = add_user(app, adopter_name, "Adopter")
    veterinarian_id = add_user(app, "Dr Invalid Slot", "Veterinarian")
    set_veterinarian_registration(app, veterinarian_id)
    pet_id = add_pet(app, shelter_id, "Invalid Slot Pet")
    add_completed_adoption(app, adopter_id, pet_id)
    next_monday = datetime.now().date() + timedelta(days=(7 - datetime.now().weekday()) % 7 or 7)

    with app.test_client() as client:
        login_as(client, adopter_name, "Adopter")
        page = client.get("/appointments?book=1")
        response = client.post(
            "/appointments",
            data=appointment_data(
                csrf_token(page.get_data(as_text=True)),
                pet_id,
                veterinarian_id,
                appointment_date=next_monday.strftime("%Y-%m-%d"),
                appointment_time="09:15",
            ),
        )
        assert response.status_code == 200
        assert "not available on the selected date or time" in response.get_data(as_text=True)
    assert appointment_rows(app) == []


def test_appointment_consultation_mode_migration_preserves_existing_rows(tmp_path):
    app = make_app(tmp_path, initialize=False)
    instance_path = tmp_path / "instance"
    instance_path.mkdir(parents=True, exist_ok=True)
    legacy_db = sqlite3.connect(instance_path / "users.db")
    legacy_db.executescript(
        """
        CREATE TABLE users (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            normalized_name TEXT NOT NULL UNIQUE,
            phone TEXT,
            email TEXT,
            password_hash TEXT,
            selected_role TEXT,
            profile TEXT
        );
        CREATE TABLE pets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            shelter_id INTEGER NOT NULL REFERENCES users(id),
            name TEXT NOT NULL,
            pet_type TEXT NOT NULL,
            description TEXT NOT NULL,
            image_path TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'Available',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE appointments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            adopter_id INTEGER NOT NULL REFERENCES users(id),
            pet_id INTEGER NOT NULL REFERENCES pets(id),
            veterinarian_id INTEGER NOT NULL REFERENCES users(id),
            appointment_date TEXT NOT NULL,
            appointment_time TEXT NOT NULL,
            reason TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'Scheduled',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        INSERT INTO users (id, name, normalized_name, selected_role) VALUES
            (1, 'Legacy Shelter', 'legacy shelter', 'Pet Shelter'),
            (2, 'Legacy Adopter', 'legacy adopter', 'Adopter'),
            (3, 'Legacy Vet', 'legacy vet', 'Veterinarian');
        INSERT INTO pets (id, shelter_id, name, pet_type, description, image_path)
            VALUES (1, 1, 'Legacy Pet', 'dog', 'Existing pet', 'uploads/legacy.jpg');
        INSERT INTO appointments
            (id, adopter_id, pet_id, veterinarian_id, appointment_date, appointment_time, reason)
            VALUES (1, 2, 1, 3, '2026-12-01', '10:00', 'Existing appointment');
        """
    )
    legacy_db.commit()
    legacy_db.close()

    with app.app_context():
        migrate_database(str(tmp_path / "users.db.pre-migration.bak"))

    with app.app_context():
        conn = get_db_connection()
        columns = {row[1] for row in conn.execute("PRAGMA table_info(appointments)").fetchall()}
        appointment = conn.execute("SELECT * FROM appointments WHERE id = 1").fetchone()
        conn.close()

    assert "service_type" in columns
    assert "consultation_mode" in columns
    assert appointment["reason"] == "Existing appointment"
    assert appointment["service_type"] is None
    assert appointment["consultation_mode"] is None


def test_adopter_books_persists_and_sees_appointment(tmp_path):
    app = make_app(tmp_path)
    shelter_id = add_user(app, "Appointment Shelter", "Pet Shelter")
    adopter_name = "Appointment Adopter"
    adopter_id = add_user(app, adopter_name, "Adopter")
    veterinarian_name = "Dr Appointment Vet"
    veterinarian_id = add_user(app, veterinarian_name, "Veterinarian")
    set_veterinarian_registration(
        app,
        veterinarian_id,
        working_days=["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
    )
    pet_id = add_pet(app, shelter_id, "Milo")
    add_completed_adoption(app, adopter_id, pet_id)

    with app.test_client() as client:
        login_as(client, adopter_name, "Adopter")
        page = client.get("/appointments?book=1")
        html = page.get_data(as_text=True)
        next_monday = datetime.now().date() + timedelta(days=(7 - datetime.now().weekday()) % 7 or 7)
        assert page.status_code == 200
        assert "Milo · Dog" in html
        assert veterinarian_name in html
        response = client.post(
            "/appointments",
            data=appointment_data(
                csrf_token(html),
                pet_id,
                veterinarian_id,
                appointment_date=next_monday.strftime("%Y-%m-%d"),
            ),
        )
        assert response.status_code == 302
        appointment_page = client.get("/appointments")
        rendered = appointment_page.get_data(as_text=True)
        assert "Annual wellness check" in rendered
        assert veterinarian_name in rendered
        assert "Scheduled" in rendered
        client.get("/appointments")

    rows = appointment_rows(app)
    assert len(rows) == 1
    assert rows[0]["adopter_id"] == adopter_id
    assert rows[0]["pet_id"] == pet_id
    assert rows[0]["veterinarian_id"] == veterinarian_id
    assert rows[0]["status"] == "Scheduled"

    restarted_app = make_app(tmp_path)
    with restarted_app.test_client() as client:
        login_as(client, adopter_name, "Adopter")
        assert "Annual wellness check" in client.get("/appointments").get_data(as_text=True)
    assert len(appointment_rows(restarted_app)) == 1


def test_booking_rejects_past_date_nonexistent_vet_and_unowned_pet(tmp_path):
    app = make_app(tmp_path)
    shelter_id = add_user(app, "Validation Shelter", "Pet Shelter")
    adopter_name = "Validation Adopter"
    adopter_id = add_user(app, adopter_name, "Adopter")
    other_adopter_id = add_user(app, "Other Adopter", "Adopter")
    veterinarian_id = add_user(app, "Valid Vet", "Veterinarian")
    adopted_pet = add_pet(app, shelter_id, "Adopter Pet")
    other_pet = add_pet(app, shelter_id, "Other Pet")
    add_completed_adoption(app, adopter_id, adopted_pet)
    add_completed_adoption(app, other_adopter_id, other_pet)

    with app.test_client() as client:
        login_as(client, adopter_name, "Adopter")
        page = client.get("/appointments?book=1")
        token = csrf_token(page.get_data(as_text=True))
        past_date = (datetime.now() - timedelta(days=2)).strftime("%Y-%m-%d")
        attempts = (
            appointment_data(token, adopted_pet, veterinarian_id, appointment_date=past_date),
            appointment_data(token, adopted_pet, 999999),
            appointment_data(token, other_pet, veterinarian_id),
        )
        responses = [client.post("/appointments", data=data) for data in attempts]
        assert all(response.status_code == 200 for response in responses)
        assert "Appointments must be scheduled in the future." in responses[0].get_data(as_text=True)
        assert "Select a registered veterinarian." in responses[1].get_data(as_text=True)
        assert "not available in your completed adoptions" in responses[2].get_data(as_text=True)

    assert appointment_rows(app) == []


def test_conflicting_veterinarian_or_adopter_slots_are_rejected(tmp_path):
    app = make_app(tmp_path)
    shelter_id = add_user(app, "Conflict Shelter", "Pet Shelter")
    adopter_name = "Conflict Adopter"
    adopter_id = add_user(app, adopter_name, "Adopter")
    vet_name = "Conflict Vet"
    veterinarian_id = add_user(app, vet_name, "Veterinarian")
    set_veterinarian_registration(
        app,
        veterinarian_id,
        working_days=["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
    )
    second_vet_id = add_user(app, "Second Vet", "Veterinarian")
    pet_one = add_pet(app, shelter_id, "Conflict Pet One")
    pet_two = add_pet(app, shelter_id, "Conflict Pet Two")
    add_completed_adoption(app, adopter_id, pet_one)
    add_completed_adoption(app, adopter_id, pet_two)
    future_date = (datetime.now().date() + timedelta(days=(7 - datetime.now().weekday()) % 7 or 7)).strftime("%Y-%m-%d")

    with app.test_client() as client:
        login_as(client, adopter_name, "Adopter")
        page = client.get("/appointments?book=1")
        token = csrf_token(page.get_data(as_text=True))
        assert client.post(
            "/appointments",
            data=appointment_data(token, pet_one, veterinarian_id, appointment_date=future_date),
        ).status_code == 302
        conflict = client.post(
            "/appointments",
            data=appointment_data(token, pet_two, veterinarian_id, appointment_date=future_date),
        )
        assert conflict.status_code == 200
        assert "already has an appointment at that time" in conflict.get_data(as_text=True)

    assert len(appointment_rows(app)) == 1


def test_adopter_only_sees_and_cancels_own_upcoming_appointments(tmp_path):
    app = make_app(tmp_path)
    shelter_id = add_user(app, "Ownership Shelter", "Pet Shelter")
    adopter_one_name = "Appointment Owner"
    adopter_one_id = add_user(app, adopter_one_name, "Adopter")
    adopter_two_name = "Appointment Stranger"
    adopter_two_id = add_user(app, adopter_two_name, "Adopter")
    veterinarian_id = add_user(app, "Ownership Vet", "Veterinarian")
    set_veterinarian_registration(
        app,
        veterinarian_id,
        working_days=["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
    )
    pet_one = add_pet(app, shelter_id, "Owned Pet")
    pet_two = add_pet(app, shelter_id, "Stranger Pet")
    add_completed_adoption(app, adopter_one_id, pet_one)
    add_completed_adoption(app, adopter_two_id, pet_two)
    future_date = (datetime.now().date() + timedelta(days=(7 - datetime.now().weekday()) % 7 or 7)).strftime("%Y-%m-%d")

    with app.test_client() as owner:
        login_as(owner, adopter_one_name, "Adopter")
        page = owner.get("/appointments?book=1")
        response = owner.post(
            "/appointments",
            data=appointment_data(csrf_token(page.get_data(as_text=True)), pet_one, veterinarian_id, appointment_date=future_date),
        )
        assert response.status_code == 302
        list_page = owner.get("/appointments")
        html = list_page.get_data(as_text=True)
        appointment_id = appointment_rows(app)[0]["id"]
        assert "Owned Pet" in html
        assert "Stranger Pet" not in html
        assert owner.post(
            f"/appointments/{appointment_id}/cancel",
            data={"csrf_token": csrf_token(html)},
        ).status_code == 302

    assert appointment_rows(app)[0]["status"] == "Cancelled"
    with app.test_client() as stranger:
        login_as(stranger, adopter_two_name, "Adopter")
        stranger_page = stranger.get("/appointments")
        assert "Owned Pet" not in stranger_page.get_data(as_text=True)
        response = stranger.post(
            f"/appointments/{appointment_id}/cancel",
            data={"csrf_token": session_csrf_token(stranger)},
        )
        assert response.status_code == 404


def test_completed_appointment_cannot_be_cancelled(tmp_path):
    app = make_app(tmp_path)
    shelter_id = add_user(app, "Completed Appointment Shelter", "Pet Shelter")
    adopter_name = "Completed Appointment Adopter"
    adopter_id = add_user(app, adopter_name, "Adopter")
    vet_id = add_user(app, "Completed Appointment Vet", "Veterinarian")
    pet_id = add_pet(app, shelter_id)
    add_completed_adoption(app, adopter_id, pet_id)
    with app.app_context():
        conn = get_db_connection()
        cursor = conn.execute(
            "INSERT INTO appointments (adopter_id, pet_id, veterinarian_id, appointment_date, appointment_time, reason, status) VALUES (?, ?, ?, ?, ?, ?, 'Completed')",
            (adopter_id, pet_id, vet_id, (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d"), "09:00", "Completed check"),
        )
        appointment_id = cursor.lastrowid
        conn.commit()
        conn.close()

    with app.test_client() as client:
        login_as(client, adopter_name, "Adopter")
        page = client.get("/appointments")
        token = session_csrf_token(client)
        response = client.post(
            f"/appointments/{appointment_id}/cancel",
            data={"csrf_token": token},
        )
        assert response.status_code == 302
        assert "Only upcoming scheduled appointments can be cancelled." in client.get("/appointments").get_data(as_text=True)

    assert appointment_rows(app)[0]["status"] == "Completed"


def test_booking_uses_verified_veterinarian_services_animals_modes_and_hours(tmp_path):
    app = make_app(tmp_path)
    shelter_id = add_user(app, "Capability Shelter", "Pet Shelter")
    adopter_name = "Capability Adopter"
    adopter_id = add_user(app, adopter_name, "Adopter")
    veterinarian_id = add_user(app, "Dr Capability Vet", "Veterinarian")
    set_veterinarian_registration(app, veterinarian_id)
    pending_id = add_user(app, "Dr Pending Vet", "Veterinarian")
    set_veterinarian_registration(app, pending_id, verification_status="Pending")
    dog_id = add_pet(app, shelter_id, "Supported Dog", pet_type="dog")
    cat_id = add_pet(app, shelter_id, "Unsupported Cat", pet_type="cat")
    add_completed_adoption(app, adopter_id, dog_id)
    add_completed_adoption(app, adopter_id, cat_id)

    appointment_date = datetime.now().date() + timedelta(days=1)
    while appointment_date.strftime("%A") != "Monday":
        appointment_date += timedelta(days=1)
    date_value = appointment_date.strftime("%Y-%m-%d")
    tuesday_date = (appointment_date + timedelta(days=1)).strftime("%Y-%m-%d")

    with app.test_client() as client:
        login_as(client, adopter_name, "Adopter")
        page = client.get("/appointments?book=1")
        html = page.get_data(as_text=True)
        assert page.status_code == 200
        assert "Dr Capability Vet" in html
        assert "Dr Capability Vet · Verified · General Practice" in html
        assert "Dr Pending Vet" not in html
        assert "General Consultation" in html
        assert "Vaccination" in html
        assert "Surgery" not in html
        token = csrf_token(html)

        incompatible_species = client.post("/appointments", data=appointment_data(
            token, cat_id, veterinarian_id, appointment_date=date_value,
            service_type="Vaccination", consultation_mode="Online Consultation",
        ))
        assert incompatible_species.status_code == 200
        assert "does not offer the selected pet" in incompatible_species.get_data(as_text=True)

        incompatible_service = client.post("/appointments", data=appointment_data(
            token, dog_id, veterinarian_id, appointment_date=date_value,
            service_type="Surgery", consultation_mode="Online Consultation",
        ))
        assert incompatible_service.status_code == 200
        assert "does not offer the selected pet" in incompatible_service.get_data(as_text=True)

        incompatible_mode = client.post("/appointments", data=appointment_data(
            token, dog_id, veterinarian_id, appointment_date=date_value,
            service_type="Vaccination", consultation_mode="In-clinic",
        ))
        assert incompatible_mode.status_code == 200
        assert "does not offer the selected pet" in incompatible_mode.get_data(as_text=True)

        outside_hours = client.post("/appointments", data=appointment_data(
            token, dog_id, veterinarian_id, appointment_date=date_value,
            appointment_time="18:00", service_type="Vaccination",
            consultation_mode="Online Consultation",
        ))
        assert outside_hours.status_code == 200
        assert "does not offer the selected pet" in outside_hours.get_data(as_text=True)

        outside_days = client.post("/appointments", data=appointment_data(
            token, dog_id, veterinarian_id, appointment_date=tuesday_date,
            service_type="Vaccination", consultation_mode="Online Consultation",
        ))
        assert outside_days.status_code == 200
        assert "does not offer the selected pet" in outside_days.get_data(as_text=True)

        booked = client.post("/appointments", data=appointment_data(
            token, dog_id, veterinarian_id, appointment_date=date_value,
            service_type="Vaccination", consultation_mode="Online Consultation",
        ))
        assert booked.status_code == 302

    saved = appointment_rows(app)
    assert len(saved) == 1
    assert saved[0]["service_type"] == "Vaccination"
    assert saved[0]["consultation_mode"] == "Online Consultation"
    with app.test_client() as veterinarian:
        login_as(veterinarian, "Dr Capability Vet", "Veterinarian")
        appointment_list = veterinarian.get("/veterinarian/appointments").get_data(as_text=True)
        assert "Vaccination" in appointment_list
        assert "Online Consultation" in appointment_list
        detail = veterinarian.get(f"/veterinarian/appointments/{saved[0]['id']}").get_data(as_text=True)
        assert "Consultation mode" in detail
        assert "Online Consultation" in detail


def test_veterinarian_sees_only_assigned_appointments_and_can_complete_past_slot(tmp_path):
    app = make_app(tmp_path)
    shelter_id = add_user(app, "Vet View Shelter", "Pet Shelter")
    adopter_id = add_user(app, "Vet View Adopter", "Adopter")
    vet_name = "Assigned Vet"
    vet_id = add_user(app, vet_name, "Veterinarian")
    other_vet_id = add_user(app, "Other Vet", "Veterinarian")
    pet_id = add_pet(app, shelter_id, "Vet View Pet")
    add_completed_adoption(app, adopter_id, pet_id)
    with app.app_context():
        conn = get_db_connection()
        conn.execute(
            "INSERT INTO appointments (adopter_id, pet_id, veterinarian_id, appointment_date, appointment_time, reason) VALUES (?, ?, ?, ?, ?, ?)",
            (adopter_id, pet_id, vet_id, (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d"), "09:00", "Vaccination"),
        )
        conn.execute(
            "INSERT INTO appointments (adopter_id, pet_id, veterinarian_id, appointment_date, appointment_time, reason) VALUES (?, ?, ?, ?, ?, ?)",
            (adopter_id, pet_id, other_vet_id, (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d"), "10:00", "Other vet visit"),
        )
        conn.commit()
        appointment_id = conn.execute("SELECT id FROM appointments WHERE veterinarian_id = ?", (vet_id,)).fetchone()["id"]
        conn.close()

    with app.test_client() as vet:
        login_as(vet, vet_name, "Veterinarian")
        assert "View Appointments" in vet.get("/veterinarian-dashboard").get_data(as_text=True)
        page = vet.get("/veterinarian/appointments")
        html = page.get_data(as_text=True)
        assert page.status_code == 200
        assert "Vaccination" in html
        assert "Other vet visit" not in html
        complete = vet.post(
            f"/veterinarian/appointments/{appointment_id}/complete",
            data={"csrf_token": csrf_token(html)},
        )
        assert complete.status_code == 302

    with app.test_client() as other_vet:
        login_as(other_vet, "Other Vet", "Veterinarian")
        other_page = other_vet.get("/veterinarian/appointments")
        other_html = other_page.get_data(as_text=True)
        other_table_body = other_html.split("<tbody>", 1)[1].split("</tbody>", 1)[0]
        assert "Vaccination" not in other_table_body
        denied = other_vet.post(
            f"/veterinarian/appointments/{appointment_id}/complete",
            data={"csrf_token": session_csrf_token(other_vet)},
        )
        assert denied.status_code == 404

    rows = appointment_rows(app)
    assert next(row for row in rows if row["id"] == appointment_id)["status"] == "Completed"


def test_veterinarian_appointments_requires_auth_and_shows_empty_state(tmp_path):
    app = make_app(tmp_path)
    veterinarian_name = "Empty Appointment Vet"
    add_user(app, veterinarian_name, "Veterinarian")
    with app.test_client() as client:
        assert client.get("/veterinarian/appointments").status_code == 302
        login_as(client, veterinarian_name, "Veterinarian")
        response = client.get("/veterinarian/appointments")
        html = response.get_data(as_text=True)
        assert response.status_code == 200
        assert "Review and manage your veterinary appointments." in html
        assert "No appointments are assigned to you yet." in html
        assert 'class="veterinarian-hub-nav__link is-active"' in html


def test_veterinarian_can_view_only_assigned_details_and_complete_past_appointment(tmp_path):
    app = make_app(tmp_path)
    shelter_id = add_user(app, "Detail Appointment Shelter", "Pet Shelter")
    adopter_name = "Detail Appointment Adopter"
    adopter_id = add_user(app, adopter_name, "Adopter")
    veterinarian_name = "Detail Appointment Vet"
    veterinarian_id = add_user(app, veterinarian_name, "Veterinarian")
    other_veterinarian_name = "Other Detail Vet"
    add_user(app, other_veterinarian_name, "Veterinarian")
    pet_id = add_pet(app, shelter_id, "Detail Pet")
    add_completed_adoption(app, adopter_id, pet_id)
    appointment_date = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
    with app.app_context():
        conn = get_db_connection()
        cursor = conn.execute(
            "INSERT INTO appointments (adopter_id, pet_id, veterinarian_id, appointment_date, appointment_time, reason, notes) VALUES (?, ?, ?, ?, '09:30', 'Annual checkup', 'Review medication history')",
            (adopter_id, pet_id, veterinarian_id, appointment_date),
        )
        appointment_id = cursor.lastrowid
        conn.commit()
        conn.close()

    with app.test_client() as veterinarian:
        login_as(veterinarian, veterinarian_name, "Veterinarian")
        list_page = veterinarian.get("/veterinarian/appointments")
        html = list_page.get_data(as_text=True)
        assert list_page.status_code == 200
        assert "Past" in html
        assert "Detail Pet" in html
        assert "Annual checkup" in html
        assert f"/veterinarian/appointments/{appointment_id}" in html
        details = veterinarian.get(f"/veterinarian/appointments/{appointment_id}")
        details_html = details.get_data(as_text=True)
        assert details.status_code == 200
        assert "Detail Pet" in details_html
        assert "Friendly dog" in details_html
        assert adopter_name in details_html
        assert "Review medication history" in details_html
        assert "Scheduled" in details_html
        complete = veterinarian.post(
            f"/veterinarian/appointments/{appointment_id}/complete",
            data={"csrf_token": csrf_token(details_html)},
        )
        assert complete.status_code == 302
        assert "Appointment marked completed." in veterinarian.get("/veterinarian/appointments").get_data(as_text=True)

    with app.test_client() as other_veterinarian:
        login_as(other_veterinarian, other_veterinarian_name, "Veterinarian")
        other_veterinarian.get("/veterinarian/appointments")
        assert other_veterinarian.get(f"/veterinarian/appointments/{appointment_id}").status_code == 404
        assert other_veterinarian.post(
            f"/veterinarian/appointments/{appointment_id}/complete",
            data={"csrf_token": session_csrf_token(other_veterinarian)},
        ).status_code == 404
        assert other_veterinarian.get("/veterinarian/appointments/999999").status_code == 404

    rows = appointment_rows(app)
    appointment = next(row for row in rows if row["id"] == appointment_id)
    assert appointment["status"] == "Completed"

    with app.test_client() as adopter:
        login_as(adopter, adopter_name, "Adopter")
        adopter_html = adopter.get("/appointments").get_data(as_text=True)
        assert "Annual checkup" in adopter_html
        assert "Completed" in adopter_html
        assert "Appointment completed" in adopter.get("/notifications").get_data(as_text=True)


def test_future_cancelled_and_completed_appointments_cannot_be_completed(tmp_path):
    app = make_app(tmp_path)
    shelter_id = add_user(app, "Transition Shelter", "Pet Shelter")
    adopter_id = add_user(app, "Transition Adopter", "Adopter")
    veterinarian_name = "Transition Vet"
    veterinarian_id = add_user(app, veterinarian_name, "Veterinarian")
    pet_id = add_pet(app, shelter_id, "Transition Pet")
    add_completed_adoption(app, adopter_id, pet_id)
    future_date = (datetime.now() + timedelta(days=2)).strftime("%Y-%m-%d")
    past_date = (datetime.now() - timedelta(days=2)).strftime("%Y-%m-%d")
    with app.app_context():
        conn = get_db_connection()
        future_id = conn.execute(
            "INSERT INTO appointments (adopter_id, pet_id, veterinarian_id, appointment_date, appointment_time, reason) VALUES (?, ?, ?, ?, '10:00', 'Future check')",
            (adopter_id, pet_id, veterinarian_id, future_date),
        ).lastrowid
        cancelled_id = conn.execute(
            "INSERT INTO appointments (adopter_id, pet_id, veterinarian_id, appointment_date, appointment_time, reason, status) VALUES (?, ?, ?, ?, '10:00', 'Cancelled check', 'Cancelled')",
            (adopter_id, pet_id, veterinarian_id, past_date),
        ).lastrowid
        completed_id = conn.execute(
            "INSERT INTO appointments (adopter_id, pet_id, veterinarian_id, appointment_date, appointment_time, reason, status) VALUES (?, ?, ?, ?, '11:00', 'Completed check', 'Completed')",
            (adopter_id, pet_id, veterinarian_id, past_date),
        ).lastrowid
        conn.commit()
        conn.close()

    with app.test_client() as veterinarian:
        login_as(veterinarian, veterinarian_name, "Veterinarian")
        page = veterinarian.get("/veterinarian/appointments")
        token = session_csrf_token(veterinarian)
        future_response = veterinarian.post(
            f"/veterinarian/appointments/{future_id}/complete",
            data={"csrf_token": token},
        )
        assert future_response.status_code == 302
        assert "Only past scheduled appointments can be marked completed." in veterinarian.get("/veterinarian/appointments").get_data(as_text=True)
        for appointment_id in (cancelled_id, completed_id):
            assert veterinarian.post(
                f"/veterinarian/appointments/{appointment_id}/complete",
                data={"csrf_token": token},
            ).status_code == 302

    rows = {row["id"]: row for row in appointment_rows(app)}
    assert rows[future_id]["status"] == "Scheduled"
    assert rows[cancelled_id]["status"] == "Cancelled"
    assert rows[completed_id]["status"] == "Completed"