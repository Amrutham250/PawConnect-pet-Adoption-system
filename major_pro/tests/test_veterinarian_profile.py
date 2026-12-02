import json
import re

from main import create_app
from routes.auth import get_db_connection, initialize_database


def make_app(tmp_path):
    app = create_app()
    app.config.update(TESTING=True)
    app.instance_path = str(tmp_path / "instance")
    with app.app_context():
        initialize_database()
    return app


def add_user(app, name, role="Veterinarian", profile=None, email="vet@example.test", phone="555-0101"):
    with app.app_context():
        conn = get_db_connection()
        cursor = conn.execute(
            "INSERT INTO users (name, normalized_name, email, phone, password_hash, selected_role, profile) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (name, name.strip().lower(), email, phone, "top-level-auth-secret", role, json.dumps(profile) if profile is not None else None),
        )
        user_id = cursor.lastrowid
        conn.commit()
        conn.close()
    return user_id


def login_as(client, name, role="Veterinarian"):
    with client.session_transaction() as session:
        session["user"] = {"name": name}
        session["selected_role"] = role
        session["profile"] = {"selected_role": role}


def csrf_token(html):
    match = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert match
    return match.group(1)


def get_user(app, user_id):
    with app.app_context():
        conn = get_db_connection()
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        conn.close()
    return dict(row)


def profile_form(token, **overrides):
    data = {
        "csrf_token": token,
        "name": "Dr Updated Vet",
        "gender": "Female",
        "dob": "1986-04-11",
        "address": "12 Clinic Road",
        "city": "New City",
        "state": "New State",
        "pin_code": "56789",
        "specialization": "Small animal medicine",
        "experience": "12 years",
    }
    data.update(overrides)
    return data


def test_veterinarian_profile_requires_veterinarian_auth_and_loads_database_values(tmp_path):
    app = make_app(tmp_path)
    vet_profile = {
        "gender": "Male",
        "dob": "1980-02-10",
        "age": 46,
        "address": "4 Existing Clinic Road",
        "city": "Existing City",
        "state": "Existing State",
        "pin_code": "12345",
        "qualification": "BVSc",
        "specialization": "Surgery",
        "years_of_experience": "18 years",
        "license_number": "VET-LICENSE-SECRET",
        "clinic_name": "North Paw Practice",
        "clinic_location": "Central District",
        "verification": {"agreed": True, "files": {"id_proof": "/static/uploads/private-id.pdf"}},
        "password_hash": "profile-auth-secret",
    }
    vet_name = "Dr Existing Profile"
    add_user(app, vet_name, profile=vet_profile, email="doctor@example.test", phone="555-1212")

    with app.test_client() as client:
        assert client.get("/veterinarian-hub/my-profile").status_code == 302
        login_as(client, vet_name)
        response = client.get("/veterinarian-hub/my-profile")
        html = response.get_data(as_text=True)
        assert response.status_code == 200
        assert "My Profile" in html
        assert "View and update your professional information." in html
        assert vet_name in html
        assert "doctor@example.test" in html and "555-1212" in html
        assert "Existing Clinic Road" in html and "Existing City" in html
        assert "BVSc" in html and "Surgery" in html and "18 years" in html
        assert "VET-LICENSE-SECRET" in html
        assert "North Paw Practice" in html and "Central District" in html
        assert "Edit Profile" in html
        assert "top-level-auth-secret" not in html
        assert "profile-auth-secret" not in html
        assert "private-id.pdf" not in html
        assert 'class="veterinarian-hub-nav__link is-active"' in html


def test_profile_updates_allowlisted_values_and_preserve_protected_data(tmp_path):
    app = make_app(tmp_path)
    vet_name = "Dr Editable Vet"
    original_profile = {
        "gender": "Male",
        "dob": "1982-05-18",
        "address": "Old Clinic Road",
        "city": "Old City",
        "state": "Old State",
        "pin_code": "11111",
        "specialization": "General care",
        "years_of_experience": "9 years",
        "license_number": "LICENSE-LOCKED",
        "clinic_name": "Keep Practice",
        "verification": {"agreed": True, "id_proof": "private-proof"},
        "password_hash": "private-profile-hash",
        "custom_registration_field": "keep this too",
    }
    vet_id = add_user(app, vet_name, profile=original_profile)

    with app.test_client() as client:
        login_as(client, vet_name)
        edit_page = client.get("/veterinarian-hub/my-profile?edit=1")
        html = edit_page.get_data(as_text=True)
        assert edit_page.status_code == 200
        assert 'value="vet@example.test" readonly' in html
        assert 'value="555-0101" readonly' in html
        response = client.post(
            "/veterinarian-hub/my-profile",
            data=profile_form(
                csrf_token(html),
                email="attacker@example.test",
                phone="555-ATTACKER",
                veterinarian_id="99999",
                selected_role="Admin",
                license_number="CHANGED-LICENSE",
                password_hash="attacker-hash",
                verification='{"agreed": false}',
            ),
        )
        assert response.status_code == 302
        assert "Dr Updated Vet" in client.get(response.location).get_data(as_text=True)

    stored = get_user(app, vet_id)
    saved = json.loads(stored["profile"])
    assert stored["id"] == vet_id
    assert stored["name"] == "Dr Updated Vet"
    assert stored["normalized_name"] == "dr updated vet"
    assert stored["email"] == "vet@example.test"
    assert stored["phone"] == "555-0101"
    assert stored["selected_role"] == "Veterinarian"
    assert stored["password_hash"] == "top-level-auth-secret"
    assert saved["address"] == "12 Clinic Road"
    assert saved["specialization"] == "Small animal medicine"
    assert saved["years_of_experience"] == "12 years"
    assert saved["license_number"] == "LICENSE-LOCKED"
    assert saved["verification"] == original_profile["verification"]
    assert saved["password_hash"] == "private-profile-hash"
    assert saved["custom_registration_field"] == "keep this too"

    restarted_app = make_app(tmp_path)
    with restarted_app.test_client() as client:
        login_as(client, "Dr Updated Vet")
        html = client.get("/veterinarian-hub/my-profile").get_data(as_text=True)
        assert "12 Clinic Road" in html
        assert "Small animal medicine" in html
    with app.app_context():
        conn = get_db_connection()
        assert conn.execute("SELECT COUNT(*) FROM users WHERE id = ?", (vet_id,)).fetchone()[0] == 1
        conn.close()


def test_verified_veterinarian_can_edit_personal_fields_but_not_credentials(tmp_path):
    app = make_app(tmp_path)
    veterinarian_name = "Dr Verified Editable"
    registration = {
        "submitted_at": "2026-01-01T12:00:00",
        "verification_status": "Verified",
        "qualification": "BVSc",
        "specialization": "General Practice",
        "years_experience": "8",
        "years_experience": "8",
        "graduation_year": "2018",
        "professional_designation": "Veterinarian",
        "council_registration_number": "VET-2018-88",
        "issuing_council": "State Veterinary Council",
        "declaration_accuracy": True,
        "practice_type": "Visiting Veterinarian",
        "clinic_name": "",
        "clinic_address": "",
        "clinic_city": "",
        "clinic_state": "",
        "clinic_postal_code": "",
        "services": ["General Consultation"],
        "animals_treated": ["dog"],
        "working_days": ["Monday"],
        "availability_start": "09:00",
        "availability_end": "17:00",
        "consultation_modes": ["Online Consultation"],
        "consultation_fee": "50",
        "files": {
            "registration_certificate": {
                "storage_key": "vet_registration_certificate_0123456789abcdef0123456789abcdef.pdf",
                "filename": "certificate.pdf",
            },
        },
    }
    profile = {
        "gender": "Female",
        "dob": "1988-04-11",
        "address": "Old Address",
        "veterinarian_registration": registration,
    }
    veterinarian_id = add_user(app, veterinarian_name, profile=profile)

    with app.test_client() as client:
        login_as(client, veterinarian_name)
        page = client.get("/veterinarian-hub/my-profile?edit=1")
        html = page.get_data(as_text=True)
        assert page.status_code == 200
        assert "Save Changes" in html
        assert 'name="qualification"' in html and "disabled" in html
        response = client.post("/veterinarian-hub/my-profile", data=profile_form(
            csrf_token(html),
            name=veterinarian_name,
            gender="Female",
            dob="1988-04-11",
            address="New Address",
            qualification="BVSc",
            specialization="General Practice",
            years_experience="8",
            graduation_year="2018",
            professional_designation="Veterinarian",
            practice_type="Visiting Veterinarian",
            clinic_name="",
            clinic_address="",
            clinic_city="",
            clinic_state="",
            clinic_postal_code="",
            services=["General Consultation"],
            animals_treated=["dog"],
            working_days=["Monday"],
            availability_start="09:00",
            availability_end="17:00",
            consultation_modes=["Online Consultation"],
            consultation_fee="50",
            availability_note="",
        ))
        assert response.status_code == 302, response.get_data(as_text=True).split('role="alert"', 1)[-1][:1200]

    saved = json.loads(get_user(app, veterinarian_id)["profile"])
    assert saved["address"] == "New Address"
    assert saved["veterinarian_registration"]["verification_status"] == "Verified"
    assert saved["veterinarian_registration"]["council_registration_number"] == "VET-2018-88"
    assert saved["veterinarian_registration"]["qualification"] == "BVSc"


def test_invalid_profile_fields_and_name_collision_are_rejected(tmp_path):
    app = make_app(tmp_path)
    vet_name = "Dr Validation Vet"
    vet_id = add_user(app, vet_name, profile={"gender": "Male", "dob": "1980-01-01"})
    add_user(app, "Dr Existing Vet")
    with app.test_client() as client:
        login_as(client, vet_name)
        edit = client.get("/veterinarian-hub/my-profile?edit=1")
        token = csrf_token(edit.get_data(as_text=True))
        empty_name = client.post("/veterinarian-hub/my-profile", data=profile_form(token, name=""))
        assert empty_name.status_code == 200
        assert "full name" in empty_name.get_data(as_text=True)
        bad_gender = client.post("/veterinarian-hub/my-profile", data=profile_form(token, gender="Invalid"))
        assert "valid gender" in bad_gender.get_data(as_text=True)
        future_dob = client.post("/veterinarian-hub/my-profile", data=profile_form(token, dob="2099-01-01"))
        assert "valid date of birth" in future_dob.get_data(as_text=True)
        collision = client.post("/veterinarian-hub/my-profile", data=profile_form(token, name="Dr Existing Vet"))
        assert "already used by another account" in collision.get_data(as_text=True)
        assert client.post("/veterinarian-hub/my-profile", data=profile_form("", name="Bad CSRF")).status_code == 400
    assert get_user(app, vet_id)["name"] == vet_name


def test_other_roles_cannot_access_veterinarian_profile_and_cancel_does_not_save(tmp_path):
    app = make_app(tmp_path)
    vet_id = add_user(app, "Dr Own Profile", profile={"gender": "Other", "dob": "1987-07-01", "address": "Original Road"})
    other_vet_id = add_user(app, "Dr Other Profile", profile={"gender": "Female", "dob": "1988-08-02", "address": "Other Road"})
    add_user(app, "Profile Adopter", "Adopter")
    add_user(app, "Profile Shelter", "Pet Shelter", {"shelter_name": "Profile Shelter"})

    with app.test_client() as client:
        assert client.get("/veterinarian-hub/my-profile").status_code == 302
        login_as(client, "Profile Adopter", "Adopter")
        assert client.get("/veterinarian-hub/my-profile").status_code == 403
        login_as(client, "Profile Shelter", "Pet Shelter")
        assert client.get("/veterinarian-hub/my-profile").status_code == 403
        login_as(client, "Dr Own Profile")
        html = client.get("/veterinarian-hub/my-profile?veterinarian_id={}".format(other_vet_id)).get_data(as_text=True)
        assert "Original Road" in html
        assert "Other Road" not in html
        edit = client.get("/veterinarian-hub/my-profile?edit=1")
        assert "Cancel" in edit.get_data(as_text=True)
        cancelled = client.get("/veterinarian-hub/my-profile")
        assert "Original Road" in cancelled.get_data(as_text=True)

    assert get_user(app, vet_id)["name"] == "Dr Own Profile"
    assert json.loads(get_user(app, vet_id)["profile"])["address"] == "Original Road"


def test_missing_optional_professional_fields_are_not_rendered(tmp_path):
    app = make_app(tmp_path)
    vet_name = "Dr Sparse Profile"
    add_user(app, vet_name, profile={"gender": "Other", "dob": "1990-10-10"}, email="", phone="")
    with app.test_client() as client:
        login_as(client, vet_name)
        response = client.get("/veterinarian-hub/my-profile")
        html = response.get_data(as_text=True)
        assert response.status_code == 200
        assert "Professional Information" not in html
        assert "Clinic or Practice Information" not in html
        assert "Veterinary registration/license number" not in html
        assert "Not provided" in html
        assert "secret" not in html.lower()
