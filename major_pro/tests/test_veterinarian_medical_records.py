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
            "INSERT INTO pets (shelter_id, name, pet_type, description, image_path, status) VALUES (?, ?, 'dog', ?, ?, 'Adopted')",
            (shelter_id, name, f"Description for {name}", f"uploads/{name.lower()}.jpg"),
        )
        pet_id = cursor.lastrowid
        conn.commit()
        conn.close()
    return pet_id


def assign_appointment(app, adopter_id, pet_id, veterinarian_id):
    with app.app_context():
        conn = get_db_connection()
        conn.execute(
            "INSERT INTO appointments (adopter_id, pet_id, veterinarian_id, appointment_date, appointment_time, reason) VALUES (?, ?, ?, ?, '10:00', 'Checkup')",
            (adopter_id, pet_id, veterinarian_id, (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")),
        )
        conn.commit()
        conn.close()


def add_medical_record(app, pet_id, veterinarian_id, date, reason, diagnosis):
    with app.app_context():
        conn = get_db_connection()
        cursor = conn.execute(
            "INSERT INTO medical_records (pet_id, veterinarian_id, consultation_date, reason, diagnosis) VALUES (?, ?, ?, ?, ?)",
            (pet_id, veterinarian_id, date, reason, diagnosis),
        )
        record_id = cursor.lastrowid
        conn.commit()
        conn.close()
    return record_id


def login_as(client, name, role="Veterinarian"):
    with client.session_transaction() as session:
        session["user"] = {"name": name}
        session["selected_role"] = role
        session["profile"] = {"selected_role": role}


def csrf_token(html):
    match = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert match
    return match.group(1)


def medical_record_data(token, pet_id, **overrides):
    values = {
        "csrf_token": token,
        "pet_id": str(pet_id),
        "consultation_date": (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d"),
        "reason": "Reduced appetite",
        "diagnosis": "Mild dehydration",
        "treatment": "Oral fluids",
        "notes": "Recheck if symptoms continue.",
        "follow_up_date": (datetime.now() + timedelta(days=5)).strftime("%Y-%m-%d"),
    }
    values.update(overrides)
    return values


def medical_record_rows(app):
    with app.app_context():
        conn = get_db_connection()
        rows = conn.execute("SELECT * FROM medical_records ORDER BY id").fetchall()
        conn.close()
    return [dict(row) for row in rows]


def test_veterinarian_medical_records_requires_auth_and_handles_empty_states(tmp_path):
    app = make_app(tmp_path)
    veterinarian_name = "Empty Records Vet"
    add_user(app, veterinarian_name, "Veterinarian")
    with app.test_client() as client:
        assert client.get("/veterinarian-hub/medical-records").status_code == 302
        assert client.post("/veterinarian-hub/medical-records").status_code == 302
        login_as(client, veterinarian_name)
        response = client.get("/veterinarian-hub/medical-records")
        html = response.get_data(as_text=True)
        assert response.status_code == 200
        assert "Pet Medical Records" in html
        assert "View medical history and document veterinary consultations." in html
        assert "No pets with appointments assigned to you are available for medical records." in html
        assert 'class="veterinarian-hub-nav__link is-active"' in html


def test_only_appointment_assigned_pets_and_their_history_are_shown(tmp_path):
    app = make_app(tmp_path)
    shelter_id = add_user(app, "History Records Shelter", "Pet Shelter")
    adopter_id = add_user(app, "History Records Adopter", "Adopter")
    veterinarian_name = "Assigned Records Vet"
    veterinarian_id = add_user(app, veterinarian_name, "Veterinarian")
    other_veterinarian_id = add_user(app, "Other Records Vet", "Veterinarian")
    assigned_pet_id = add_pet(app, shelter_id, "Assigned Pet")
    unassigned_pet_id = add_pet(app, shelter_id, "Private Pet")
    assign_appointment(app, adopter_id, assigned_pet_id, veterinarian_id)
    old_date = (datetime.now() - timedelta(days=20)).strftime("%Y-%m-%d")
    recent_date = (datetime.now() - timedelta(days=2)).strftime("%Y-%m-%d")
    add_medical_record(app, assigned_pet_id, other_veterinarian_id, old_date, "Earlier concern", "Earlier diagnosis")
    add_medical_record(app, assigned_pet_id, veterinarian_id, recent_date, "Recent concern", "Recent diagnosis")
    add_medical_record(app, unassigned_pet_id, veterinarian_id, recent_date, "Private concern", "Private diagnosis")

    with app.test_client() as client:
        login_as(client, veterinarian_name)
        list_html = client.get("/veterinarian-hub/medical-records").get_data(as_text=True)
        assert "Assigned Pet" in list_html
        assert "Private Pet" not in list_html
        history = client.get(f"/veterinarian-hub/medical-records?pet_id={assigned_pet_id}")
        html = history.get_data(as_text=True)
        assert history.status_code == 200
        assert "Recent diagnosis" in html and "Earlier diagnosis" in html
        assert html.index("Recent concern") < html.index("Earlier concern")
        assert "Private diagnosis" not in html
        assert "Recorded by Other Records Vet" in html
        assert client.get(f"/veterinarian-hub/medical-records?pet_id={unassigned_pet_id}").get_data(as_text=True).find("Private diagnosis") == -1


def test_valid_record_creation_persists_and_is_rendered_after_reload(tmp_path):
    app = make_app(tmp_path)
    shelter_id = add_user(app, "Create Records Shelter", "Pet Shelter")
    adopter_id = add_user(app, "Create Records Adopter", "Adopter")
    veterinarian_name = "Create Records Vet"
    veterinarian_id = add_user(app, veterinarian_name, "Veterinarian")
    pet_id = add_pet(app, shelter_id, "Create Record Pet")
    assign_appointment(app, adopter_id, pet_id, veterinarian_id)

    with app.test_client() as client:
        login_as(client, veterinarian_name)
        empty_history = client.get(f"/veterinarian-hub/medical-records?pet_id={pet_id}")
        assert "No medical history has been recorded for this pet yet." in empty_history.get_data(as_text=True)
        page = client.get(f"/veterinarian-hub/medical-records?pet_id={pet_id}&add=1")
        response = client.post(
            "/veterinarian-hub/medical-records",
            data=medical_record_data(csrf_token(page.get_data(as_text=True)), pet_id),
        )
        assert response.status_code == 302
        html = client.get(response.location).get_data(as_text=True)
        assert "Mild dehydration" in html
        assert "Oral fluids" in html
        assert "Recheck if symptoms continue." in html
        assert veterinarian_name in html

    rows = medical_record_rows(app)
    assert len(rows) == 1
    assert rows[0]["pet_id"] == pet_id
    assert rows[0]["veterinarian_id"] == veterinarian_id
    assert rows[0]["follow_up_date"]

    restarted_app = make_app(tmp_path)
    with restarted_app.test_client() as client:
        login_as(client, veterinarian_name)
        assert "Mild dehydration" in client.get(f"/veterinarian-hub/medical-records?pet_id={pet_id}").get_data(as_text=True)


def test_invalid_fields_and_unassigned_pet_are_rejected(tmp_path):
    app = make_app(tmp_path)
    shelter_id = add_user(app, "Invalid Records Shelter", "Pet Shelter")
    adopter_id = add_user(app, "Invalid Records Adopter", "Adopter")
    veterinarian_name = "Invalid Records Vet"
    veterinarian_id = add_user(app, veterinarian_name, "Veterinarian")
    pet_id = add_pet(app, shelter_id, "Assigned For Validation")
    unassigned_pet_id = add_pet(app, shelter_id, "Not Assigned For Validation")
    assign_appointment(app, adopter_id, pet_id, veterinarian_id)

    with app.test_client() as client:
        login_as(client, veterinarian_name)
        page = client.get(f"/veterinarian-hub/medical-records?pet_id={pet_id}&add=1")
        token = csrf_token(page.get_data(as_text=True))
        invalid_values = (
            medical_record_data(token, pet_id, reason=""),
            medical_record_data(token, pet_id, diagnosis=""),
            medical_record_data(token, pet_id, consultation_date=(datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")),
            medical_record_data(token, pet_id, follow_up_date=(datetime.now() - timedelta(days=5)).strftime("%Y-%m-%d")),
        )
        for values in invalid_values:
            response = client.post("/veterinarian-hub/medical-records", data=values)
            assert response.status_code == 200
        unauthorized = client.post(
            "/veterinarian-hub/medical-records",
            data=medical_record_data(token, unassigned_pet_id),
        )
        assert unauthorized.status_code == 200
        assert "not available in your assigned appointments" in unauthorized.get_data(as_text=True)
        assert client.post(
            "/veterinarian-hub/medical-records",
            data=medical_record_data("", pet_id),
        ).status_code == 400
    assert medical_record_rows(app) == []


def test_only_record_creator_can_edit_and_pet_link_cannot_be_changed(tmp_path):
    app = make_app(tmp_path)
    shelter_id = add_user(app, "Edit Records Shelter", "Pet Shelter")
    adopter_id = add_user(app, "Edit Records Adopter", "Adopter")
    veterinarian_name = "Creator Records Vet"
    veterinarian_id = add_user(app, veterinarian_name, "Veterinarian")
    other_veterinarian_id = add_user(app, "Noncreator Records Vet", "Veterinarian")
    pet_id = add_pet(app, shelter_id, "Edit Record Pet")
    another_pet_id = add_pet(app, shelter_id, "Another Edit Pet")
    assign_appointment(app, adopter_id, pet_id, veterinarian_id)
    assign_appointment(app, adopter_id, another_pet_id, veterinarian_id)
    date = (datetime.now() - timedelta(days=3)).strftime("%Y-%m-%d")
    own_record_id = add_medical_record(app, pet_id, veterinarian_id, date, "Creator reason", "Creator diagnosis")
    other_record_id = add_medical_record(app, pet_id, other_veterinarian_id, date, "Other reason", "Other diagnosis")

    with app.test_client() as client:
        login_as(client, veterinarian_name)
        history = client.get(f"/veterinarian-hub/medical-records?pet_id={pet_id}").get_data(as_text=True)
        assert f"/veterinarian-hub/medical-records/{own_record_id}/edit" in history
        assert f"/veterinarian-hub/medical-records/{other_record_id}/edit" not in history
        assert client.get(f"/veterinarian-hub/medical-records/{other_record_id}/edit").status_code == 404
        assert client.post(f"/veterinarian-hub/medical-records/{other_record_id}/edit", data={}).status_code == 404

        edit_page = client.get(f"/veterinarian-hub/medical-records/{own_record_id}/edit")
        updated = client.post(
            f"/veterinarian-hub/medical-records/{own_record_id}/edit",
            data=medical_record_data(
                csrf_token(edit_page.get_data(as_text=True)),
                another_pet_id,
                reason="Updated reason",
                diagnosis="Updated diagnosis",
            ),
        )
        assert updated.status_code == 302

    rows = {row["id"]: row for row in medical_record_rows(app)}
    assert rows[own_record_id]["pet_id"] == pet_id
    assert rows[own_record_id]["veterinarian_id"] == veterinarian_id
    assert rows[own_record_id]["reason"] == "Updated reason"
    assert rows[other_record_id]["diagnosis"] == "Other diagnosis"
