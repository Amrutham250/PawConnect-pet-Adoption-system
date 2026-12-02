import json

from main import create_app
from routes.auth import ADMIN_PASSWORD, ADMIN_USER_NAME, get_db_connection, initialize_database
from werkzeug.security import generate_password_hash
import pytest


def make_app(tmp_path):
    app = create_app()
    app.config.update(TESTING=True)
    app.instance_path = str(tmp_path / "instance")
    with app.app_context():
        initialize_database()
    return app


def add_shelter(app, name, email, password, shelter_name="little tail", contact_person="pinky"):
    profile = {
        "name": name,
        "email": email,
        "selected_role": "Pet Shelter",
        "shelter_name": shelter_name,
        "contact_person": contact_person,
        "shelter_registration": {
            "registration_complete": True,
            "submitted_at": "2026-10-25T12:00:00",
            "verification_status": "Pending",
        },
    }
    with app.app_context():
        conn = get_db_connection()
        conn.execute(
            """
            INSERT INTO users
                (name, normalized_name, email, password_hash, selected_role, profile)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                name,
                name.strip().lower(),
                email,
                generate_password_hash(password),
                "Pet Shelter",
                json.dumps(profile),
            ),
        )
        conn.commit()
        conn.close()


def test_password_login_accepts_registered_email_without_bypassing_pending_status(tmp_path):
    app = make_app(tmp_path)
    add_shelter(app, "little paw", "pinky@gmail.com", "correct-horse-battery")

    with app.test_client() as client:
        response = client.post("/password-login", data={
            "name": "PINKY@gmail.com",
            "password": "correct-horse-battery",
        })

        assert response.status_code == 302
        assert response.headers["Location"].endswith("/shelter-dashboard")
        with client.session_transaction() as session:
            assert session["user"]["name"] == "little paw"
            assert session["selected_role"] == "Pet Shelter"
        status_response = client.get(response.headers["Location"])
        assert status_response.status_code == 302
        assert status_response.headers["Location"].endswith("/registration-status")


def test_password_login_still_accepts_normalized_account_name(tmp_path):
    app = make_app(tmp_path)
    add_shelter(app, "little paw", "pinky@gmail.com", "correct-horse-battery")

    with app.test_client() as client:
        response = client.post("/password-login", data={
            "name": " LITTLE PAW ",
            "password": "correct-horse-battery",
        })

    assert response.status_code == 302
    assert response.headers["Location"].endswith("/shelter-dashboard")


def test_password_login_rejects_wrong_password_for_email_identifier(tmp_path):
    app = make_app(tmp_path)
    add_shelter(app, "little paw", "pinky@gmail.com", "correct-horse-battery")

    with app.test_client() as client:
        response = client.post("/password-login", data={
            "name": "pinky@gmail.com",
            "password": "wrong-password",
        })

    assert response.status_code == 200
    assert b"Invalid name or password." in response.data
    with client.session_transaction() as session:
        assert "user" not in session


def test_password_login_fails_closed_for_duplicate_email_identifiers(tmp_path):
    app = make_app(tmp_path)
    add_shelter(app, "Shelter One", "shared@example.test", "first-password")
    add_shelter(app, "Shelter Two", "shared@example.test", "second-password")

    with app.test_client() as client:
        response = client.post("/password-login", data={
            "name": "shared@example.test",
            "password": "first-password",
        })

    assert response.status_code == 200
    assert b"This name matches multiple accounts." in response.data
    with client.session_transaction() as session:
        assert "user" not in session


def test_password_login_trims_email_whitespace_and_ignores_case(tmp_path):
    app = make_app(tmp_path)
    add_shelter(app, "little paw", "  pinky@gmail.com  ", "correct-horse-battery")

    with app.test_client() as client:
        response = client.post("/password-login", data={
            "name": "  PINKY@GMAIL.COM  ",
            "password": "correct-horse-battery",
        })

    assert response.status_code == 302
    assert response.headers["Location"].endswith("/shelter-dashboard")


def test_password_login_supports_email_stored_only_in_profile_json(tmp_path):
    app = make_app(tmp_path)
    add_shelter(app, "little paw", "pinky@gmail.com", "correct-horse-battery")
    with app.app_context():
        conn = get_db_connection()
        conn.execute("UPDATE users SET email = '' WHERE normalized_name = ?", ("little paw",))
        conn.commit()
        conn.close()

    with app.test_client() as client:
        response = client.post("/password-login", data={
            "name": "PINKY@gmail.com",
            "password": "correct-horse-battery",
        })

    assert response.status_code == 302
    assert response.headers["Location"].endswith("/shelter-dashboard")


def test_password_login_rejects_identifier_ambiguous_between_name_and_email(tmp_path):
    app = make_app(tmp_path)
    add_shelter(app, "shared@example.test", "first@example.test", "first-password")
    add_shelter(app, "Shelter Two", "shared@example.test", "second-password")

    with app.test_client() as client:
        response = client.post("/password-login", data={
            "name": "shared@example.test",
            "password": "first-password",
        })

    assert response.status_code == 200
    assert b"This name matches multiple accounts." in response.data
    with client.session_transaction() as session:
        assert "user" not in session


def test_password_login_accepts_shelter_name(tmp_path):
    app = make_app(tmp_path)
    add_shelter(app, "little paw", "pinky@gmail.com", "correct-horse-battery")

    with app.test_client() as client:
        response = client.post("/password-login", data={
            "name": "little tail",
            "password": "correct-horse-battery",
        })

    assert response.status_code == 302
    assert response.headers["Location"].endswith("/shelter-dashboard")


@pytest.mark.parametrize("identifier", ["pinky", "PINKY"])
def test_password_login_accepts_contact_person_name_case_insensitively(tmp_path, identifier):
    app = make_app(tmp_path)
    add_shelter(app, "little paw", "pinky@gmail.com", "correct-horse-battery")

    with app.test_client() as client:
        response = client.post("/password-login", data={
            "name": f"  {identifier}  ",
            "password": "correct-horse-battery",
        })
        assert response.status_code == 302
        assert response.headers["Location"].endswith("/shelter-dashboard")
        with client.session_transaction() as session:
            assert session["user"]["name"] == "little paw"

    with app.test_client() as client:
        response = client.post("/password-login", data={
            "name": identifier,
            "password": "incorrect-password",
        })

    assert response.status_code == 200
    assert b"Invalid name or password." in response.data
    assert b"No account found." not in response.data
    with client.session_transaction() as session:
        assert "user" not in session


def test_password_login_matches_users_name_even_if_normalized_name_differs(tmp_path):
    app = make_app(tmp_path)
    add_shelter(app, "little paw", "pinky@gmail.com", "correct-horse-battery")
    with app.app_context():
        conn = get_db_connection()
        conn.execute(
            "UPDATE users SET normalized_name = ? WHERE normalized_name = ?",
            ("legacy-account-name", "little paw"),
        )
        conn.commit()
        conn.close()

    with app.test_client() as client:
        response = client.post("/password-login", data={
            "name": " LITTLE PAW ",
            "password": "correct-horse-battery",
        })

    assert response.status_code == 302
    assert response.headers["Location"].endswith("/shelter-dashboard")


def test_password_login_rejects_ambiguous_shelter_or_contact_name(tmp_path):
    app = make_app(tmp_path)
    add_shelter(
        app,
        "Shelter One Account",
        "one@example.test",
        "first-password",
        shelter_name="Shared Shelter Name",
        contact_person="Contact One",
    )
    add_shelter(
        app,
        "Shelter Two Account",
        "two@example.test",
        "second-password",
        shelter_name="Another Shelter",
        contact_person="Shared Shelter Name",
    )

    with app.test_client() as client:
        response = client.post("/password-login", data={
            "name": "shared shelter name",
            "password": "first-password",
        })

    assert response.status_code == 200
    assert b"This name matches multiple accounts. Use your registered email or unique account name." in response.data
    with client.session_transaction() as session:
        assert "user" not in session


def test_password_login_rejects_ambiguous_contact_person_name(tmp_path):
    app = make_app(tmp_path)
    add_shelter(
        app,
        "Shelter One Account",
        "one@example.test",
        "first-password",
        shelter_name="Northside Shelter",
        contact_person="Pinky",
    )
    add_shelter(
        app,
        "Shelter Two Account",
        "two@example.test",
        "second-password",
        shelter_name="Southside Shelter",
        contact_person=" pinky ",
    )

    with app.test_client() as client:
        response = client.post("/password-login", data={
            "name": "PINKY",
            "password": "first-password",
        })

    assert response.status_code == 200
    assert b"This name matches multiple accounts. Use your registered email or unique account name." in response.data
    with client.session_transaction() as session:
        assert "user" not in session


def test_shelter_alias_login_does_not_bypass_rejected_status(tmp_path):
    app = make_app(tmp_path)
    add_shelter(app, "little paw", "pinky@gmail.com", "correct-horse-battery")
    with app.app_context():
        conn = get_db_connection()
        row = conn.execute(
            "SELECT profile FROM users WHERE normalized_name = ?",
            ("little paw",),
        ).fetchone()
        profile = json.loads(row["profile"])
        profile["shelter_registration"]["verification_status"] = "Rejected"
        conn.execute(
            "UPDATE users SET profile = ? WHERE normalized_name = ?",
            (json.dumps(profile), "little paw"),
        )
        conn.commit()
        conn.close()

    with app.test_client() as client:
        response = client.post("/password-login", data={
            "name": "pinky",
            "password": "correct-horse-battery",
        })
        assert response.status_code == 302
        assert response.headers["Location"].endswith("/shelter-dashboard")
        protected_response = client.get(response.headers["Location"])

    assert protected_response.status_code == 302
    assert protected_response.headers["Location"].endswith("/registration-status")


def test_password_login_preserves_leading_and_trailing_password_spaces(tmp_path):
    app = make_app(tmp_path)
    add_shelter(app, "little paw", "pinky@gmail.com", "  exact password  ")

    with app.test_client() as client:
        response = client.post("/password-login", data={
            "name": "little paw",
            "password": "  exact password  ",
        })

    assert response.status_code == 302
    assert response.headers["Location"].endswith("/shelter-dashboard")


def test_password_login_preserves_adopter_workflow(tmp_path):
    app = make_app(tmp_path)
    profile = {
        "name": "Adopter Account",
        "email": "adopter@example.test",
        "selected_role": "Adopter",
    }
    with app.app_context():
        conn = get_db_connection()
        conn.execute(
            """
            INSERT INTO users
                (name, normalized_name, email, password_hash, selected_role, profile)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                "Adopter Account",
                "adopter account",
                "adopter@example.test",
                generate_password_hash("adopter-password"),
                "Adopter",
                json.dumps(profile),
            ),
        )
        conn.commit()
        conn.close()

    with app.test_client() as client:
        response = client.post("/password-login", data={
            "name": "adopter@example.test",
            "password": "adopter-password",
        })

    assert response.status_code == 302
    assert response.headers["Location"].endswith("/adopter-dashboard")


def test_admin_login_route_remains_unchanged(tmp_path):
    app = make_app(tmp_path)

    with app.test_client() as client:
        response = client.post("/admin-login", data={
            "name": ADMIN_USER_NAME,
            "password": ADMIN_PASSWORD,
        })

    assert response.status_code == 302
    assert response.headers["Location"].endswith("/admin-dashboard")
