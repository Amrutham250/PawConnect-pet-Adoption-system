import json
from io import BytesIO

from main import create_app
from routes.auth import get_db_connection, initialize_database


def make_app(tmp_path):
    app = create_app()
    app.config.update(TESTING=True)
    app.instance_path = str(tmp_path / "instance")
    with app.app_context():
        initialize_database()
    return app


def add_shelter(app, name):
    with app.app_context():
        conn = get_db_connection()
        conn.execute(
            "INSERT INTO users (name, normalized_name, selected_role, profile) VALUES (?, ?, ?, ?)",
            (name, name.lower(), "Pet Shelter", json.dumps({"selected_role": "Pet Shelter"})),
        )
        conn.commit()
        conn.close()


def login_as_shelter(client, name):
    with client.session_transaction() as session:
        session["user"] = {"name": name}
        session["selected_role"] = "Pet Shelter"
        session["profile"] = {"name": name, "selected_role": "Pet Shelter"}


def stored_profile(app, name):
    with app.app_context():
        conn = get_db_connection()
        row = conn.execute(
            "SELECT profile FROM users WHERE normalized_name = ?",
            (name.lower(),),
        ).fetchone()
        conn.close()
    return json.loads(row["profile"] or "{}")


def post_step(client, step, values, direction="next"):
    return client.post(
        "/shelter-registration",
        data={"current_step": str(step), "direction": direction, **values},
    )


def test_shelter_registration_persists_completed_pending_profile_and_preserves_steps(tmp_path, monkeypatch):
    app = make_app(tmp_path)
    name = "Shelter Registration Success"
    add_shelter(app, name)

    with app.test_client() as client:
        login_as_shelter(client, name)
        post_step(client, 1, {
            "shelter_name": "Northside Animal Home",
            "shelter_type": "Animal Shelter",
            "organization_id": "ORG-17",
            "pets_housed": "12",
            "pet_types": ["Dog", "Cat"],
        })
        post_step(client, 2, {
            "contact_person": "Jordan Lee",
            "email": "jordan@example.test",
            "mobile": "555-0101",
            "alternate_contact": "555-0102",
        })

        revisited_step = client.get("/shelter-registration?step=1")
        assert revisited_step.status_code == 200
        assert b'value="Northside Animal Home"' in revisited_step.data
        assert b'value="ORG-17"' in revisited_step.data

        response = post_step(client, 1, {
            "shelter_name": "Northside Animal Home",
            "shelter_type": "Animal Shelter",
            "organization_id": "ORG-17",
            "pets_housed": "12",
            "pet_types": ["Dog", "Cat"],
        })
        assert response.headers["Location"].endswith("step=2")
        post_step(client, 2, {
            "contact_person": "Jordan Lee",
            "email": "jordan@example.test",
            "mobile": "555-0101",
            "alternate_contact": "555-0102",
        })
        post_step(client, 3, {
            "address": "10 Paw Lane",
            "city": "Springfield",
            "state": "CA",
            "pin_code": "90210",
            "location_link": "https://maps.example.test/shelter",
        })
        post_step(client, 4, {"dogs": "5", "cats": "7", "fish": "0", "turtle": "0"})
        monkeypatch.setattr("werkzeug.datastructures.FileStorage.save", lambda self, destination: None)
        post_step(client, 5, {
            "representative_id": (BytesIO(b"id proof"), "representative.jpg"),
            "address_proof": (BytesIO(b"address proof"), "address.jpg"),
            "registration_certificate": (BytesIO(b"certificate"), "certificate.pdf"),
            "shelter_photograph": (BytesIO(b"photo"), "shelter.jpg"),
        })
        response = post_step(client, 6, {
            "account_email_mobile": "jordan@example.test",
            "password": "shelter-password",
            "confirm_password": "shelter-password",
            "agreement_accuracy": "on",
            "agreement_guidelines": "on",
        })

        assert response.status_code == 302
        assert response.headers["Location"].endswith("step=6&registered=1")
        completion_page = client.get(response.headers["Location"])
        assert completion_page.status_code == 200
        assert b"registration-progress" not in completion_page.data
        profile = stored_profile(app, name)
        assert profile["shelter_name"] == "Northside Animal Home"
        assert profile["pet_counts"] == {"dogs": "5", "cats": "7", "fish": "0", "turtle": "0"}
        assert profile["registration_certificate"].endswith("certificate.pdf")
        assert profile["verification"]["representative_id"].endswith("representative.jpg")
        assert profile["verification"]["address_proof"].endswith("address.jpg")
        assert profile["verification"]["shelter_photograph"].endswith("shelter.jpg")
        assert profile["verification"]["agreed"] is True
        assert profile["verification"]["agreement_accuracy"] is True
        assert profile["verification"]["agreement_guidelines"] is True
        assert profile["shelter_registration"]["registration_complete"] is True
        assert profile["shelter_registration"]["submitted_at"]
        assert profile["shelter_registration"]["verification_status"] == "Pending"


def test_shelter_final_submission_revalidates_required_earlier_fields(tmp_path):
    app = make_app(tmp_path)
    name = "Shelter Missing Earlier Data"
    add_shelter(app, name)

    with app.test_client() as client:
        login_as_shelter(client, name)
        with client.session_transaction() as session:
            session["shelter_registration"] = {
                "last_completed_step": 5,
                "shelter_name": "Incomplete Shelter",
                "shelter_type": "Animal Shelter",
                "pets_housed": "2",
                "pet_types": ["Dog"],
                "contact_person": "Casey",
                "email": "casey@example.test",
                "mobile": "555-0100",
                "address": "1 Main Street",
                "city": "",
                "state": "CA",
                "pin_code": "90210",
                "pet_counts": {"dogs": "2", "cats": "0", "fish": "0", "turtle": "0"},
                "representative_id": "representative.jpg",
                "address_proof": "address.jpg",
            }

        response = post_step(client, 6, {
            "account_email_mobile": "casey@example.test",
            "password": "shelter-password",
            "confirm_password": "shelter-password",
            "agreement_accuracy": "on",
            "agreement_guidelines": "on",
        })

        assert response.status_code == 200
        assert b"City is required." in response.data
        profile = stored_profile(app, name)
        assert "shelter_registration" not in profile
        assert profile.get("verification_status") != "Approved"


def test_shelter_registration_blocks_later_steps_without_prior_completion(tmp_path):
    app = make_app(tmp_path)
    name = "Shelter Step Order"
    add_shelter(app, name)

    with app.test_client() as client:
        login_as_shelter(client, name)
        response = client.get("/shelter-registration?step=6")
        assert response.status_code == 302
        assert response.headers["Location"].endswith("step=1")

        response = post_step(client, 6, {
            "account_email_mobile": "shelter@example.test",
            "password": "shelter-password",
            "confirm_password": "shelter-password",
            "agreement_accuracy": "on",
            "agreement_guidelines": "on",
        })
        assert response.status_code == 302
        assert response.headers["Location"].endswith("step=1")
        profile = stored_profile(app, name)
        assert "shelter_registration" not in profile
        assert profile.get("verification_status") != "Pending"


def test_incomplete_shelter_is_not_marked_pending_or_registered_by_agreement(tmp_path):
    app = make_app(tmp_path)
    name = "Shelter Incomplete"
    add_shelter(app, name)

    with app.test_client() as client:
        login_as_shelter(client, name)
        response = post_step(client, 1, {
            "shelter_name": "Partial Shelter",
            "shelter_type": "Animal Shelter",
            "pets_housed": "1",
            "pet_types": ["Dog"],
        })
        assert response.status_code == 302
        profile = stored_profile(app, name)
        assert "shelter_registration" not in profile
        assert profile.get("verification_status") != "Pending"
        assert not profile.get("shelter_registration", {}).get("registration_complete", False)

        spoofed_completion = client.get("/shelter-registration?step=2&registered=1")
        assert spoofed_completion.status_code == 200
        assert b"registration-progress" in spoofed_completion.data
        assert b"Confirm &amp; Register" not in spoofed_completion.data
