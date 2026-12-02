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
            "INSERT INTO pets (shelter_id, name, pet_type, description, image_path, status) VALUES (?, ?, 'cat', ?, ?, 'Adopted')",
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
            "INSERT INTO appointments (adopter_id, pet_id, veterinarian_id, appointment_date, appointment_time, reason) VALUES (?, ?, ?, ?, '10:00', 'Vaccination visit')",
            (adopter_id, pet_id, veterinarian_id, (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")),
        )
        conn.commit()
        conn.close()


def complete_adoption(app, adopter_id, pet_id):
    with app.app_context():
        conn = get_db_connection()
        conn.execute(
            "INSERT INTO adoption_requests (adopter_id, pet_id, status) VALUES (?, ?, 'Completed')",
            (adopter_id, pet_id),
        )
        conn.commit()
        conn.close()


def add_vaccination(app, pet_id, veterinarian_id, vaccine_name="FVRCP", veterinarian_notes="Private dosage info"):
    vaccination_date = (datetime.now() - timedelta(days=5)).strftime("%Y-%m-%d")
    due_date = (datetime.now() + timedelta(days=360)).strftime("%Y-%m-%d")
    with app.app_context():
        conn = get_db_connection()
        cursor = conn.execute(
            """
            INSERT INTO vaccination_records
                (pet_id, veterinarian_id, vaccine_name, vaccination_date, next_due_date,
                 batch_number, dosage_notes, notes)
            VALUES (?, ?, ?, ?, ?, 'BATCH-PRIVATE', 'Dosage-private', ?)
            """,
            (pet_id, veterinarian_id, vaccine_name, vaccination_date, due_date, veterinarian_notes),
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


def vaccination_data(token, pet_id, **overrides):
    values = {
        "csrf_token": token,
        "pet_id": str(pet_id),
        "vaccine_name": "Rabies",
        "vaccination_date": (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d"),
        "next_due_date": (datetime.now() + timedelta(days=364)).strftime("%Y-%m-%d"),
        "batch_number": "RAB-2048",
        "dosage_notes": "Administered per label.",
        "notes": "Monitor for mild reaction.",
    }
    values.update(overrides)
    return values


def vaccination_rows(app):
    with app.app_context():
        conn = get_db_connection()
        rows = conn.execute("SELECT * FROM vaccination_records ORDER BY id").fetchall()
        conn.close()
    return [dict(row) for row in rows]


def test_vaccination_page_requires_veterinarian_and_shows_empty_states(tmp_path):
    app = make_app(tmp_path)
    veterinarian_name = "Empty Vaccination Vet"
    add_user(app, veterinarian_name, "Veterinarian")
    with app.test_client() as client:
        assert client.get("/veterinarian-hub/vaccination-records").status_code == 302
        assert client.post("/veterinarian-hub/vaccination-records").status_code == 302
        login_as(client, veterinarian_name)
        response = client.get("/veterinarian-hub/vaccination-records")
        html = response.get_data(as_text=True)
        assert response.status_code == 200
        assert "Record and review vaccinations for authorized pets." in html
        assert "No pets with appointments assigned to you are available for vaccination records." in html
        assert 'class="veterinarian-hub-nav__link is-active"' in html


def test_only_appointment_assigned_pets_and_real_vaccination_history_are_shown(tmp_path):
    app = make_app(tmp_path)
    shelter_id = add_user(app, "History Vaccination Shelter", "Pet Shelter")
    adopter_id = add_user(app, "History Vaccination Adopter", "Adopter")
    veterinarian_name = "Assigned Vaccination Vet"
    veterinarian_id = add_user(app, veterinarian_name, "Veterinarian")
    other_veterinarian_id = add_user(app, "Other Vaccination Vet", "Veterinarian")
    assigned_pet_id = add_pet(app, shelter_id, "Assigned Vaccine Pet")
    unassigned_pet_id = add_pet(app, shelter_id, "Unassigned Vaccine Pet")
    assign_appointment(app, adopter_id, assigned_pet_id, veterinarian_id)
    older_id = add_vaccination(app, assigned_pet_id, other_veterinarian_id, "Older vaccine")
    recent_id = add_vaccination(app, assigned_pet_id, veterinarian_id, "Recent vaccine")
    add_vaccination(app, unassigned_pet_id, veterinarian_id, "Private pet vaccine")

    with app.test_client() as client:
        login_as(client, veterinarian_name)
        list_html = client.get("/veterinarian-hub/vaccination-records").get_data(as_text=True)
        assert "Assigned Vaccine Pet" in list_html
        assert "Unassigned Vaccine Pet" not in list_html
        unauthorized_history = client.get(f"/veterinarian-hub/vaccination-records?pet_id={unassigned_pet_id}")
        assert "Private pet vaccine" not in unauthorized_history.get_data(as_text=True)
        history = client.get(f"/veterinarian-hub/vaccination-records?pet_id={assigned_pet_id}")
        html = history.get_data(as_text=True)
        assert history.status_code == 200
        assert "Older vaccine" in html and "Recent vaccine" in html
        assert html.index("Recent vaccine") < html.index("Older vaccine")
        assert "Private pet vaccine" not in html
        assert f"/veterinarian-hub/vaccination-records/{recent_id}/edit" in html
        assert f"/veterinarian-hub/vaccination-records/{older_id}/edit" not in html


def test_create_vaccination_persists_and_survives_restart(tmp_path):
    app = make_app(tmp_path)
    shelter_id = add_user(app, "Create Vaccine Shelter", "Pet Shelter")
    adopter_id = add_user(app, "Create Vaccine Adopter", "Adopter")
    veterinarian_name = "Create Vaccine Vet"
    veterinarian_id = add_user(app, veterinarian_name, "Veterinarian")
    pet_id = add_pet(app, shelter_id, "Create Vaccine Pet")
    assign_appointment(app, adopter_id, pet_id, veterinarian_id)

    with app.test_client() as client:
        login_as(client, veterinarian_name)
        empty_history = client.get(f"/veterinarian-hub/vaccination-records?pet_id={pet_id}")
        assert "No vaccination records have been recorded for this pet yet." in empty_history.get_data(as_text=True)
        page = client.get(f"/veterinarian-hub/vaccination-records?pet_id={pet_id}&add=1")
        response = client.post(
            "/veterinarian-hub/vaccination-records",
            data=vaccination_data(csrf_token(page.get_data(as_text=True)), pet_id),
        )
        assert response.status_code == 302
        html = client.get(response.location).get_data(as_text=True)
        assert "Rabies" in html
        assert "RAB-2048" in html
        assert veterinarian_name in html

    rows = vaccination_rows(app)
    assert len(rows) == 1
    assert rows[0]["pet_id"] == pet_id
    assert rows[0]["veterinarian_id"] == veterinarian_id
    assert rows[0]["dosage_notes"] == "Administered per label."

    restarted_app = make_app(tmp_path)
    with restarted_app.test_client() as client:
        login_as(client, veterinarian_name)
        assert "Rabies" in client.get(f"/veterinarian-hub/vaccination-records?pet_id={pet_id}").get_data(as_text=True)


def test_invalid_vaccine_fields_dates_and_unassigned_pet_are_rejected(tmp_path):
    app = make_app(tmp_path)
    shelter_id = add_user(app, "Invalid Vaccine Shelter", "Pet Shelter")
    adopter_id = add_user(app, "Invalid Vaccine Adopter", "Adopter")
    veterinarian_name = "Invalid Vaccine Vet"
    veterinarian_id = add_user(app, veterinarian_name, "Veterinarian")
    pet_id = add_pet(app, shelter_id, "Assigned Vaccine Validation Pet")
    unassigned_pet_id = add_pet(app, shelter_id, "Unassigned Vaccine Validation Pet")
    assign_appointment(app, adopter_id, pet_id, veterinarian_id)

    with app.test_client() as client:
        login_as(client, veterinarian_name)
        page = client.get(f"/veterinarian-hub/vaccination-records?pet_id={pet_id}&add=1")
        token = csrf_token(page.get_data(as_text=True))
        invalid_cases = (
            vaccination_data(token, pet_id, vaccine_name=""),
            vaccination_data(token, pet_id, vaccination_date="not-a-date"),
            vaccination_data(token, pet_id, vaccination_date=(datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")),
            vaccination_data(token, pet_id, next_due_date=(datetime.now() - timedelta(days=3)).strftime("%Y-%m-%d")),
        )
        for form_data in invalid_cases:
            response = client.post("/veterinarian-hub/vaccination-records", data=form_data)
            assert response.status_code == 200
        unauthorized = client.post(
            "/veterinarian-hub/vaccination-records",
            data=vaccination_data(token, unassigned_pet_id),
        )
        assert unauthorized.status_code == 200
        assert "not available in your assigned appointments" in unauthorized.get_data(as_text=True)
        assert client.post(
            "/veterinarian-hub/vaccination-records",
            data=vaccination_data("", pet_id),
        ).status_code == 400
    assert vaccination_rows(app) == []


def test_only_creator_can_edit_and_record_cannot_be_reassigned(tmp_path):
    app = make_app(tmp_path)
    shelter_id = add_user(app, "Edit Vaccine Shelter", "Pet Shelter")
    adopter_id = add_user(app, "Edit Vaccine Adopter", "Adopter")
    veterinarian_name = "Creator Vaccine Vet"
    veterinarian_id = add_user(app, veterinarian_name, "Veterinarian")
    other_veterinarian_name = "Other Creator Vaccine Vet"
    other_veterinarian_id = add_user(app, other_veterinarian_name, "Veterinarian")
    pet_id = add_pet(app, shelter_id, "Edit Vaccine Pet")
    other_pet_id = add_pet(app, shelter_id, "Other Edit Vaccine Pet")
    assign_appointment(app, adopter_id, pet_id, veterinarian_id)
    assign_appointment(app, adopter_id, other_pet_id, veterinarian_id)
    assign_appointment(app, adopter_id, pet_id, other_veterinarian_id)
    own_record_id = add_vaccination(app, pet_id, veterinarian_id, "Owned vaccine")
    other_record_id = add_vaccination(app, pet_id, other_veterinarian_id, "Other vet vaccine")

    with app.test_client() as client:
        login_as(client, veterinarian_name)
        edit_page = client.get(f"/veterinarian-hub/vaccination-records/{own_record_id}/edit")
        tampered = client.post(
            f"/veterinarian-hub/vaccination-records/{own_record_id}/edit",
            data=vaccination_data(
                csrf_token(edit_page.get_data(as_text=True)),
                other_pet_id,
                vaccine_name="Edited vaccine",
            ),
        )
        assert tampered.status_code == 302
        assert client.get(f"/veterinarian-hub/vaccination-records/{other_record_id}/edit").status_code == 404
        assert client.post(f"/veterinarian-hub/vaccination-records/{other_record_id}/edit", data={}).status_code == 404

    rows = {row["id"]: row for row in vaccination_rows(app)}
    assert rows[own_record_id]["pet_id"] == pet_id
    assert rows[own_record_id]["veterinarian_id"] == veterinarian_id
    assert rows[own_record_id]["vaccine_name"] == "Edited vaccine"
    assert rows[other_record_id]["vaccine_name"] == "Other vet vaccine"


def test_adopter_pet_health_shares_only_completed_adoption_vaccine_summary(tmp_path):
    app = make_app(tmp_path)
    shelter_id = add_user(app, "Pet Health Share Shelter", "Pet Shelter")
    adopter_name = "Pet Health Share Adopter"
    adopter_id = add_user(app, adopter_name, "Adopter")
    veterinarian_id = add_user(app, "Pet Health Share Vet", "Veterinarian")
    adopted_pet_id = add_pet(app, shelter_id, "Adopted Health Pet")
    unadopted_pet_id = add_pet(app, shelter_id, "Unadopted Health Pet")
    complete_adoption(app, adopter_id, adopted_pet_id)
    add_vaccination(app, adopted_pet_id, veterinarian_id, "Shared vaccine", "VETERINARIAN-ONLY-NOTE")
    add_vaccination(app, unadopted_pet_id, veterinarian_id, "Unshared vaccine")

    with app.test_client() as client:
        login_as(client, adopter_name, "Adopter")
        response = client.get("/pet-health")
        html = response.get_data(as_text=True)
        assert response.status_code == 200
        assert "Adopted Health Pet" in html
        assert "Shared vaccine" in html
        assert "Unadopted Health Pet" not in html
        assert "Unshared vaccine" not in html
        assert "VETERINARIAN-ONLY-NOTE" not in html
        assert "BATCH-PRIVATE" not in html
        assert "Dosage-private" not in html
        assert "automated reminder" not in html.lower()
