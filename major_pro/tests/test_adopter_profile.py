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


def add_adopter(app, name, profile=None, email="adopter@example.test", phone="555-0100"):
    with app.app_context():
        conn = get_db_connection()
        cursor = conn.execute(
            "INSERT INTO users (name, normalized_name, email, phone, password_hash, selected_role, profile) VALUES (?, ?, ?, ?, ?, 'Adopter', ?)",
            (name, name.strip().lower(), email, phone, "top-level-password-hash", json.dumps(profile) if profile is not None else None),
        )
        adopter_id = cursor.lastrowid
        conn.commit()
        conn.close()
    return adopter_id


def login_as(client, name, role="Adopter"):
    with client.session_transaction() as session:
        session["user"] = {"name": name}
        session["selected_role"] = role
        session["profile"] = {"selected_role": role}


def csrf_token(html):
    match = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert match
    return match.group(1)


def get_user(app, adopter_id):
    with app.app_context():
        conn = get_db_connection()
        row = conn.execute("SELECT * FROM users WHERE id = ?", (adopter_id,)).fetchone()
        conn.close()
    return dict(row)


def valid_profile_form(token, **overrides):
    data = {
        "csrf_token": token,
        "name": "Updated Adopter",
        "gender": "Female",
        "dob": "1994-05-12",
        "address": "22 New Road",
        "city": "New City",
        "state": "New State",
        "pin_code": "45678",
        "pet_type": "cat",
        "preferred_breed": "Tabby",
        "preferred_age": "young",
        "preferred_gender": "female",
        "residence_type": "house",
        "ownership": "own",
        "has_yard": "yes",
        "family_members": "3",
        "has_children": "no",
        "other_pets": "yes",
        "time_available": "3 hours daily",
        "activity_level": "moderate",
        "experience": "experienced",
    }
    data.update(overrides)
    return data


def test_adopter_profile_requires_authentication_and_loads_database_data(tmp_path):
    app = make_app(tmp_path)
    name = "Profile Adopter"
    profile = {
        "gender": "Male",
        "dob": "1990-04-10",
        "age": "36",
        "address": "1 Existing Street",
        "city": "Existing City",
        "state": "Existing State",
        "pin_code": "12345",
        "adoption_preferences": {
            "pet_type": "dog",
            "preferred_breed": "Collie",
            "preferred_age": "adult",
            "preferred_gender": "female",
        },
        "lifestyle": {
            "residence_type": "house",
            "ownership": "own",
            "has_yard": "yes",
            "other_pets": "no",
            "time_available": "2 hours daily",
            "activity_level": "high",
            "experience": "experienced",
        },
        "verification": {
            "agreed": True,
            "files": {
                "profile_photo": "/static/uploads/profile.png",
                "id_proof": "/static/uploads/private-id.pdf",
            },
        },
        "password_hash": "private-profile-password-hash",
    }
    add_adopter(app, name, profile, "profile@example.test", "555-1111")
    with app.test_client() as client:
        assert client.get("/my-profile").status_code == 302
        login_as(client, name)
        response = client.get("/my-profile")
        html = response.get_data(as_text=True)
        assert response.status_code == 200
        assert "View and update your personal information." in html
        assert "Personal Information" in html
        assert "Address Information" in html
        assert "Pet Adoption Preferences" in html
        assert "Lifestyle and Compatibility" in html
        assert "Account Information" in html
        assert "profile@example.test" in html and "555-1111" in html
        assert "Existing Street" in html and "Existing City" in html and "12345" in html
        assert "Collie" in html and "2 hours daily" in html
        assert "Guidelines acknowledged" in html
        assert "/static/uploads/profile.png" in html
        assert "private-id.pdf" not in html
        assert "private-profile-password-hash" not in html
        assert "top-level-password-hash" not in html
        assert 'class="adopter-hub-nav__link is-active"' in html
        assert "Edit Profile" in html


def test_profile_edit_persists_same_user_and_ignores_protected_fields(tmp_path):
    app = make_app(tmp_path)
    original_name = "Profile Edit Adopter"
    original_profile = {
        "gender": "Male",
        "dob": "1988-01-15",
        "age": "38",
        "adoption_preferences": {"pet_type": "dog", "preferred_breed": "Beagle"},
        "lifestyle": {"residence_type": "apartment", "activity_level": "low"},
        "verification": {"agreed": True, "files": {"id_proof": "/static/uploads/keep.pdf"}},
        "password_hash": "unchanged-profile-hash",
        "other_registration_value": "preserve me",
    }
    adopter_id = add_adopter(app, original_name, original_profile)
    with app.test_client() as client:
        login_as(client, original_name)
        edit_page = client.get("/my-profile?edit=1")
        html = edit_page.get_data(as_text=True)
        assert edit_page.status_code == 200
        assert 'value="adopter@example.test" readonly' in html
        assert 'value="555-0100" readonly' in html
        response = client.post(
            "/my-profile",
            data=valid_profile_form(
                csrf_token(html),
                email="attacker@example.test",
                mobile="555-9999",
                phone="555-8888",
                selected_role="Admin",
                role="Administrator",
                adopter_id="99999",
                password_hash="attacker-hash",
                verification='{"agreed": false}',
            ),
        )
        assert response.status_code == 302
        assert response.headers["Location"].endswith("/my-profile")
        assert "Updated Adopter" in client.get(response.headers["Location"]).get_data(as_text=True)

    stored = get_user(app, adopter_id)
    saved = json.loads(stored["profile"])
    assert stored["name"] == "Updated Adopter"
    assert stored["normalized_name"] == "updated adopter"
    assert stored["email"] == "adopter@example.test"
    assert stored["phone"] == "555-0100"
    assert stored["selected_role"] == "Adopter"
    assert stored["password_hash"] == "top-level-password-hash"
    assert saved["address"] == "22 New Road"
    assert saved["adoption_preferences"]["pet_type"] == "cat"
    assert saved["lifestyle"]["residence_type"] == "house"
    assert saved["verification"] == original_profile["verification"]
    assert saved["password_hash"] == "unchanged-profile-hash"
    assert saved["other_registration_value"] == "preserve me"

    restarted_app = make_app(tmp_path)
    with restarted_app.test_client() as client:
        login_as(client, "Updated Adopter")
        html = client.get("/my-profile").get_data(as_text=True)
        assert "22 New Road" in html
        assert "New City" in html
        assert "Tabby" in html
    with app.app_context():
        conn = get_db_connection()
        assert conn.execute("SELECT COUNT(*) FROM users WHERE id = ?", (adopter_id,)).fetchone()[0] == 1
        conn.close()


def test_invalid_profile_fields_and_missing_csrf_are_rejected(tmp_path):
    app = make_app(tmp_path)
    name = "Profile Validation Adopter"
    adopter_id = add_adopter(app, name, {"gender": "Male", "dob": "1990-01-01", "adoption_preferences": {"pet_type": "dog"}})
    with app.test_client() as client:
        login_as(client, name)
        page = client.get("/my-profile?edit=1")
        token = csrf_token(page.get_data(as_text=True))
        assert client.post("/my-profile", data=valid_profile_form(token, name="")).status_code == 200
        invalid = client.post("/my-profile", data=valid_profile_form(token, dob="2099-01-01", pet_type="dragon"))
        html = invalid.get_data(as_text=True)
        assert invalid.status_code == 200
        assert "valid date of birth" in html
        assert "valid preferred pet type" in html
        assert client.post("/my-profile", data=valid_profile_form("")).status_code == 400
    stored = get_user(app, adopter_id)
    assert stored["name"] == name
    saved = json.loads(stored["profile"])
    assert "address" not in saved


def test_profile_access_and_updates_are_scoped_to_authenticated_adopter(tmp_path):
    app = make_app(tmp_path)
    owner_id = add_adopter(app, "Profile Owner", {"address": "Owner Address", "adoption_preferences": {"pet_type": "dog"}})
    stranger_id = add_adopter(app, "Profile Stranger", {"address": "Stranger Address", "adoption_preferences": {"pet_type": "cat"}})
    with app.test_client() as client:
        login_as(client, "Profile Stranger")
        html = client.get(f"/my-profile?adopter_id={owner_id}").get_data(as_text=True)
        assert "Stranger Address" in html
        assert "Owner Address" not in html
        edit = client.get("/my-profile?edit=1")
        response = client.post(
            "/my-profile",
            data=valid_profile_form(csrf_token(edit.get_data(as_text=True)), adopter_id=str(owner_id)),
        )
        assert response.status_code == 302
    assert get_user(app, owner_id)["name"] == "Profile Owner"
    stranger_saved = json.loads(get_user(app, stranger_id)["profile"])
    assert stranger_saved["address"] == "22 New Road"


def test_missing_profile_data_renders_safely_and_name_collision_is_rejected(tmp_path):
    app = make_app(tmp_path)
    name = "Sparse Profile Adopter"
    adopter_id = add_adopter(app, name, profile=None, email="", phone="")
    add_adopter(app, "Existing Name")
    with app.test_client() as client:
        login_as(client, name)
        response = client.get("/my-profile")
        html = response.get_data(as_text=True)
        assert response.status_code == 200
        assert "Not provided" in html
        assert "Profile photo" not in html
        edit = client.get("/my-profile?edit=1")
        invalid = client.post(
            "/my-profile",
            data=valid_profile_form(csrf_token(edit.get_data(as_text=True)), name="Existing Name"),
        )
        assert invalid.status_code == 200
        assert "already used by another account" in invalid.get_data(as_text=True)
    assert get_user(app, adopter_id)["name"] == name
