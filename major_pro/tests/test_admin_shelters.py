import json

import pytest

from main import create_app
from routes.auth import get_db_connection, initialize_database


def make_app(tmp_path):
    app = create_app()
    app.config.update(TESTING=True)
    app.instance_path = str(tmp_path / "instance")
    with app.app_context():
        initialize_database()
    return app


def add_account(app, name, role, profile):
    with app.app_context():
        conn = get_db_connection()
        cursor = conn.execute(
            "INSERT INTO users (name, normalized_name, selected_role, profile) VALUES (?, ?, ?, ?)",
            (name, name.lower(), role, json.dumps(profile) if profile is not None else None),
        )
        conn.commit()
        account_id = cursor.lastrowid
        conn.close()
    return account_id


def login_as_admin(client):
    with client.session_transaction() as session:
        session["user"] = {"name": "Admin"}
        session["is_admin"] = True
        session["_csrf_token"] = "test-csrf-token"


def pending_shelter_profile():
    return {
        "selected_role": "Pet Shelter",
        "shelter_name": "Northside Animal Home",
        "shelter_type": "Animal Shelter",
        "organization_id": "ORG-17",
        "pets_housed": "12",
        "pet_types": ["Dog", "Cat"],
        "pet_counts": {"dogs": "5", "cats": "7", "fish": "0", "turtle": "0"},
        "contact_person": "Jordan Lee",
        "email": "jordan@example.test",
        "mobile": "555-0101",
        "address": "10 Paw Lane",
        "city": "Springfield",
        "state": "CA",
        "pin_code": "90210",
        "account_email_mobile": "jordan@example.test",
        "verification": {
            "registration_certificate": "/static/uploads/certificate.pdf",
            "representative_id": "/static/uploads/representative.jpg",
            "address_proof": "/static/uploads/address.jpg",
            "shelter_photograph": "/static/uploads/shelter.jpg",
            "agreed": True,
            "agreement_accuracy": True,
            "agreement_guidelines": True,
        },
        "shelter_registration": {
            "registration_complete": True,
            "submitted_at": "2026-10-25T12:00:00",
            "verification_status": "Pending",
        },
    }


def stored_profile(app, account_id):
    with app.app_context():
        conn = get_db_connection()
        row = conn.execute("SELECT profile FROM users WHERE id = ?", (account_id,)).fetchone()
        conn.close()
    return json.loads(row["profile"] or "{}")


def review(client, shelter_id, status, reason=None):
    data = {
        "csrf_token": "test-csrf-token",
        "shelter_id": str(shelter_id),
        "verification_status": status,
    }
    if reason is not None:
        data["rejection_reason"] = reason
    return client.post("/admin/shelters", data=data)


def test_admin_shelters_lists_pending_completed_and_distinguishes_legacy_and_incomplete(tmp_path):
    app = make_app(tmp_path)
    add_account(app, "Pending Shelter", "Pet Shelter", pending_shelter_profile())
    add_account(app, "Incomplete Shelter", "Pet Shelter", {
        "shelter_name": "Partial Shelter",
        "verification": {"agreed": True},
        "shelter_registration": {"registration_complete": False},
    })
    add_account(app, "Legacy Shelter", "Pet Shelter", {
        "shelter_name": "Old Shelter",
        "verification": {"agreed": True},
    })
    add_account(app, "Broken Profile Shelter", "Pet Shelter", None)

    with app.test_client() as client:
        login_as_admin(client)
        response = client.get("/admin/shelters")
        html = response.get_data(as_text=True)

    assert response.status_code == 200
    assert "Northside Animal Home" in html
    assert "Pending" in html
    assert "Partial Shelter" in html
    assert "Incomplete" in html
    assert "Old Shelter" in html
    assert "Broken Profile Shelter" in html
    assert "Legacy" in html
    assert "Northside Animal Home" in html
    assert "10 Paw Lane" in html
    assert html.count('name="verification_status" value="Approved"') == 1
    assert html.count('name="verification_status" value="Rejected"') == 1


def test_admin_can_approve_pending_completed_shelter_and_decision_persists(tmp_path):
    app = make_app(tmp_path)
    shelter_id = add_account(app, "Approve Shelter", "Pet Shelter", pending_shelter_profile())

    with app.test_client() as client:
        login_as_admin(client)
        response = review(client, shelter_id, "Approved")

    assert response.status_code == 302
    profile = stored_profile(app, shelter_id)
    registration = profile["shelter_registration"]
    assert registration["verification_status"] == "Approved"
    assert registration["reviewed_at"]
    assert registration["reviewed_by"] == "Admin"
    assert "rejection_reason" not in registration
    assert profile["verification"]["representative_id"] == "/static/uploads/representative.jpg"
    assert profile["shelter_name"] == "Northside Animal Home"


def test_admin_can_reject_pending_shelter_with_reason_and_reason_persists(tmp_path):
    app = make_app(tmp_path)
    shelter_id = add_account(app, "Reject Shelter", "Pet Shelter", pending_shelter_profile())

    with app.test_client() as client:
        login_as_admin(client)
        response = review(client, shelter_id, "Rejected", "Address proof is unclear.")

    assert response.status_code == 302
    registration = stored_profile(app, shelter_id)["shelter_registration"]
    assert registration["verification_status"] == "Rejected"
    assert registration["rejection_reason"] == "Address proof is unclear."
    assert registration["reviewed_at"]
    assert registration["reviewed_by"] == "Admin"


def test_rejecting_without_reason_is_refused(tmp_path):
    app = make_app(tmp_path)
    shelter_id = add_account(app, "No Reason Shelter", "Pet Shelter", pending_shelter_profile())

    with app.test_client() as client:
        login_as_admin(client)
        response = review(client, shelter_id, "Rejected", "   ")

    assert response.status_code == 302
    registration = stored_profile(app, shelter_id)["shelter_registration"]
    assert registration["verification_status"] == "Pending"
    assert "rejection_reason" not in registration


def test_non_admin_cannot_submit_shelter_decision(tmp_path):
    app = make_app(tmp_path)
    shelter_id = add_account(app, "Protected Shelter", "Pet Shelter", pending_shelter_profile())

    with app.test_client() as client:
        with client.session_transaction() as session:
            session["user"] = {"name": "Regular User"}
            session["_csrf_token"] = "test-csrf-token"
        response = review(client, shelter_id, "Approved")

    assert response.status_code == 302
    assert response.headers["Location"].endswith("/admin-login")
    assert stored_profile(app, shelter_id)["shelter_registration"]["verification_status"] == "Pending"


@pytest.mark.parametrize(
    ("name", "role", "profile"),
    [
        ("Other Vet", "Veterinarian", pending_shelter_profile()),
        ("Other Adopter", "Adopter", pending_shelter_profile()),
    ],
)
def test_shelter_decision_cannot_modify_non_shelter_account(tmp_path, name, role, profile):
    app = make_app(tmp_path)
    account_id = add_account(app, name, role, profile)

    with app.test_client() as client:
        login_as_admin(client)
        response = review(client, account_id, "Approved")

    assert response.status_code == 404
    saved_profile = stored_profile(app, account_id)
    assert saved_profile["shelter_registration"]["verification_status"] == "Pending"


def test_invalid_and_repeated_shelter_decisions_do_not_overwrite_review(tmp_path):
    app = make_app(tmp_path)
    shelter_id = add_account(app, "Reviewed Shelter", "Pet Shelter", pending_shelter_profile())

    with app.test_client() as client:
        login_as_admin(client)
        invalid = review(client, shelter_id, "Verified")
        assert invalid.status_code == 400
        approved = review(client, shelter_id, "Approved")
        assert approved.status_code == 302
        repeated = review(client, shelter_id, "Rejected", "Changed my mind.")

    assert repeated.status_code == 302
    registration = stored_profile(app, shelter_id)["shelter_registration"]
    assert registration["verification_status"] == "Approved"
    assert "rejection_reason" not in registration


def test_incomplete_shelter_cannot_be_reviewed(tmp_path):
    app = make_app(tmp_path)
    shelter_id = add_account(app, "Incomplete Review Shelter", "Pet Shelter", {
        "shelter_registration": {
            "registration_complete": False,
            "verification_status": "Pending",
            "submitted_at": "2026-10-25T12:00:00",
        },
    })

    with app.test_client() as client:
        login_as_admin(client)
        response = review(client, shelter_id, "Approved")

    assert response.status_code == 404
    assert stored_profile(app, shelter_id)["shelter_registration"]["verification_status"] == "Pending"
