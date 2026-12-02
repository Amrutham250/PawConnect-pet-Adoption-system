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


def add_user(app, name, role, profile=None, email="", phone="", password_hash="stored-hash"):
    with app.app_context():
        conn = get_db_connection()
        cursor = conn.execute(
            "INSERT INTO users (name, normalized_name, email, phone, password_hash, selected_role, profile) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (name, name.lower(), email, phone, password_hash, role, json.dumps(profile) if profile is not None else None),
        )
        user_id = cursor.lastrowid
        conn.commit()
        conn.close()
    return user_id


def login_as(client, name, profile=None):
    with client.session_transaction() as session:
        session["user"] = {"name": name}
        if profile is not None:
            session["profile"] = profile


def csrf_token(html):
    match = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert match
    return match.group(1)


def fetch_user(app, user_id):
    with app.app_context():
        conn = get_db_connection()
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        conn.close()
    return dict(row)


def profile_form(token, **overrides):
    data = {
        "csrf_token": token,
        "shelter_name": "Updated Paw Shelter",
        "shelter_type": "Animal Shelter",
        "contact_person": "Updated Contact",
        "alternate_contact": "555-0200",
        "address": "20 New Street",
        "city": "New City",
        "state": "New State",
        "pin_code": "54321",
        "location_link": "https://maps.example.test/new",
        "pets_housed": "11",
        "pet_types": ["Dog", "Fish"],
        "dogs": "6",
        "cats": "2",
        "fish": "2",
        "turtle": "1",
    }
    data.update(overrides)
    return data


def test_authenticated_shelter_sees_database_profile_and_readonly_account_details(tmp_path):
    app = make_app(tmp_path)
    shelter_profile = {
        "shelter_name": "Harbor Animal Home",
        "shelter_type": "Pet Rescue / NGO",
        "organization_id": "REG-9921",
        "contact_person": "Rina Contact",
        "email": "contact@harbor.example.test",
        "mobile": "555-0111",
        "alternate_contact": "555-0112",
        "address": "10 Harbor Road",
        "city": "Harbor City",
        "state": "North State",
        "pin_code": "11223",
        "location_link": "https://maps.example.test/harbor",
        "pets_housed": "8",
        "pet_types": ["Dog", "Cat"],
        "pet_counts": {"dogs": "5", "cats": "2", "fish": "0", "turtle": "1"},
        "verification": {"agreed": True, "representative_id": "private-document-path"},
        "password_hash": "private-password-hash",
    }
    add_user(
        app,
        "Harbor Account",
        "Pet Shelter",
        shelter_profile,
        email="account@harbor.example.test",
        phone="555-ACCOUNT",
    )

    with app.test_client() as client:
        login_as(client, "Harbor Account", {"shelter_name": "Stale session name"})
        response = client.get("/shelter/my-profile")
        html = response.get_data(as_text=True)

        assert response.status_code == 200
        assert "My Profile" in html
        assert "View and update your shelter information." in html
        assert "Harbor Animal Home" in html
        assert "Stale session name" not in html
        assert "Rina Contact" in html
        assert "contact@harbor.example.test" in html
        assert "555-0111" in html
        assert "Harbor Road" in html and "Harbor City" in html and "11223" in html
        assert "REG-9921" in html
        assert "Edit Profile" in html
        assert "private-password-hash" not in html
        assert "private-document-path" not in html
        assert 'href="/my-profile#password"' in html


def test_profile_requires_shelter_auth_and_ignores_other_shelter_id(tmp_path):
    app = make_app(tmp_path)
    own_profile = {"shelter_name": "Own Shelter", "address": "Own Street"}
    add_user(app, "Own Account", "Pet Shelter", own_profile)
    add_user(app, "Other Account", "Pet Shelter", {"shelter_name": "Other Shelter", "address": "Other Street"})
    add_user(app, "Adopter Account", "Adopter", {"shelter_name": "Not a Shelter"})

    with app.test_client() as client:
        assert client.get("/shelter/my-profile").status_code == 302
        login_as(client, "Adopter Account")
        assert client.get("/shelter/my-profile").status_code == 403

        login_as(client, "Own Account")
        response = client.get("/shelter/my-profile?shelter_id=2")
        html = response.get_data(as_text=True)
        assert response.status_code == 200
        assert "Own Shelter" in html
        assert "Other Shelter" not in html and "Other Street" not in html


def test_profile_edits_only_allowlisted_fields_and_persist_without_duplicate_user(tmp_path):
    app = make_app(tmp_path)
    original_profile = {
        "shelter_name": "Original Shelter",
        "shelter_type": "Animal Shelter",
        "organization_id": "LOCKED-1",
        "contact_person": "Original Contact",
        "email": "locked@example.test",
        "mobile": "555-LOCKED",
        "alternate_contact": "555-ALT",
        "address": "1 Original Street",
        "city": "Old City",
        "state": "Old State",
        "pin_code": "12345",
        "location_link": "https://maps.example.test/old",
        "pets_housed": "3",
        "pet_types": ["Dog"],
        "pet_counts": {"dogs": "3", "cats": "0", "fish": "0", "turtle": "0"},
        "verification": {"agreed": True, "representative_id": "locked-document"},
        "password_hash": "stored-password-hash",
        "selected_role": "Pet Shelter",
    }
    shelter_id = add_user(
        app,
        "Original Account",
        "Pet Shelter",
        original_profile,
        email="locked-account@example.test",
        phone="555-ACCOUNT-LOCKED",
    )

    with app.test_client() as client:
        login_as(client, "Original Account")
        edit_page = client.get("/shelter/my-profile?edit=1")
        html = edit_page.get_data(as_text=True)
        assert edit_page.status_code == 200
        assert 'value="Original Shelter"' in html
        assert 'value="locked@example.test" readonly' in html
        data = profile_form(
            csrf_token(html),
            email="attacker@example.test",
            mobile="555-ATTACKER",
            phone="555-CHANGED",
            organization_id="CHANGED-ID",
            verification={"agreed": False},
            selected_role="Admin",
            password_hash="attacker-hash",
        )
        response = client.post("/shelter/my-profile", data=data)
        assert response.status_code == 302
        assert response.headers["Location"].endswith("/shelter/my-profile")
        updated_html = client.get(response.headers["Location"]).get_data(as_text=True)
        assert "Updated Paw Shelter" in updated_html
        assert "New City" in updated_html

    stored = fetch_user(app, shelter_id)
    saved_profile = json.loads(stored["profile"])
    assert stored["name"] == "Original Account"
    assert stored["email"] == "locked-account@example.test"
    assert stored["phone"] == "555-ACCOUNT-LOCKED"
    assert stored["selected_role"] == "Pet Shelter"
    assert stored["password_hash"] == "stored-hash"
    assert saved_profile["shelter_name"] == "Updated Paw Shelter"
    assert saved_profile["organization_id"] == "LOCKED-1"
    assert saved_profile["email"] == "locked@example.test"
    assert saved_profile["mobile"] == "555-LOCKED"
    assert saved_profile["verification"] == {"agreed": True, "representative_id": "locked-document"}
    assert saved_profile["password_hash"] == "stored-password-hash"
    assert saved_profile["selected_role"] == "Pet Shelter"

    restarted_app = make_app(tmp_path)
    with restarted_app.test_client() as client:
        login_as(client, "Original Account")
        html = client.get("/shelter/my-profile").get_data(as_text=True)
        assert "Updated Paw Shelter" in html
        assert "New City" in html
        assert "555-0200" in html
    with app.app_context():
        conn = get_db_connection()
        assert conn.execute("SELECT COUNT(*) FROM users WHERE id = ?", (shelter_id,)).fetchone()[0] == 1
        conn.close()


def test_invalid_profile_values_are_rejected_without_saving(tmp_path):
    app = make_app(tmp_path)
    original_profile = {
        "shelter_name": "Validated Shelter",
        "shelter_type": "Animal Shelter",
        "contact_person": "Valid Contact",
        "address": "1 Valid Street",
        "city": "Valid City",
        "state": "Valid State",
        "pin_code": "12345",
        "pets_housed": "2",
        "pet_types": ["Dog"],
        "pet_counts": {"dogs": "2", "cats": "0", "fish": "0", "turtle": "0"},
    }
    shelter_id = add_user(app, "Validated Account", "Pet Shelter", original_profile)

    with app.test_client() as client:
        login_as(client, "Validated Account")
        page = client.get("/shelter/my-profile?edit=1")
        response = client.post(
            "/shelter/my-profile",
            data=profile_form(
                csrf_token(page.get_data(as_text=True)),
                shelter_name="",
                shelter_type="Unknown Organization",
                pets_housed="many",
                dogs="-1",
                location_link="javascript:alert(1)",
            ),
        )
        assert response.status_code == 200
        html = response.get_data(as_text=True)
        assert "Shelter name is required." in html
        assert "Select a valid shelter type." in html
        assert "Pets housed must be a whole number." in html
        assert "Dogs count must be a whole number." in html
        assert "Enter a valid HTTP or HTTPS location link." in html

    saved = json.loads(fetch_user(app, shelter_id)["profile"])
    assert saved == original_profile


def test_profile_handles_missing_profile_using_database_account_name(tmp_path):
    app = make_app(tmp_path)
    add_user(app, "Legacy Shelter Account", "Pet Shelter", profile=None, email="legacy@example.test", phone="555-LEGACY")

    with app.test_client() as client:
        login_as(client, "Legacy Shelter Account")
        response = client.get("/shelter/my-profile")
        html = response.get_data(as_text=True)
        assert response.status_code == 200
        assert "Legacy Shelter Account" in html
        assert "legacy@example.test" in html
        assert "555-LEGACY" in html
        assert "No profile data is available" not in html