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


def add_user(app, name, role, profile):
    with app.app_context():
        conn = get_db_connection()
        conn.execute(
            "INSERT INTO users (name, normalized_name, selected_role, profile) VALUES (?, ?, ?, ?)",
            (name, name.lower(), role, json.dumps(profile) if profile is not None else None),
        )
        conn.commit()
        conn.close()


def shelter_profile(status=None, complete=True):
    profile = {
        "selected_role": "Pet Shelter",
        "shelter_name": "Northside Animal Home",
        "shelter_registration": {
            "registration_complete": complete,
            "submitted_at": "2026-10-25T12:00:00" if complete else "",
        },
    }
    if status:
        profile["shelter_registration"]["verification_status"] = status
    if status == "Rejected":
        profile["shelter_registration"]["rejection_reason"] = "Please provide a legible address proof."
    return profile


def veterinarian_profile(status=None, complete=True):
    profile = {
        "selected_role": "Veterinarian",
        "veterinarian_registration": {
            "last_completed_step": 5 if complete else 2,
            "submitted_at": "2026-10-25T12:00:00" if complete else "",
        },
    }
    if status:
        profile["veterinarian_registration"]["verification_status"] = status
    return profile


def login_as(client, name, role, **values):
    with client.session_transaction() as session:
        session.pop("account_id", None)
        session["user"] = {"name": name}
        session["selected_role"] = role
        session.update(values)


def update_profile(app, name, profile):
    with app.app_context():
        conn = get_db_connection()
        conn.execute(
            "UPDATE users SET profile = ? WHERE normalized_name = ?",
            (json.dumps(profile), name.lower()),
        )
        conn.commit()
        conn.close()


@pytest.mark.parametrize(
    "status",
    ["Pending", "Rejected"],
)
def test_unapproved_shelter_cannot_access_dashboard_or_modules(tmp_path, status):
    app = make_app(tmp_path)
    name = f"{status} Shelter"
    add_user(app, name, "Pet Shelter", shelter_profile(status))

    with app.test_client() as client:
        login_as(client, name, "Pet Shelter")
        for path in (
            "/shelter-dashboard",
            "/shelter/pets",
            "/shelter/adoption-requests",
            "/shelter/adoption-management",
            "/shelter/notifications",
            "/shelter/my-profile",
        ):
            response = client.get(path)
            assert response.status_code == 302, path
            assert response.headers["Location"].endswith("/registration-status"), path

        if status == "Rejected":
            page = client.get("/registration-status")
            assert page.status_code == 200
            assert b"Please provide a legible address proof." in page.data


def test_approved_shelter_can_access_role_modules_and_post_actions(tmp_path):
    app = make_app(tmp_path)
    name = "Approved Shelter"
    add_user(app, name, "Pet Shelter", shelter_profile("Approved"))

    with app.test_client() as client:
        login_as(client, name, "Pet Shelter")
        for path in (
            "/shelter-dashboard",
            "/shelter/pets",
            "/shelter/adoption-requests",
            "/shelter/adoption-management",
            "/shelter/notifications",
            "/shelter/my-profile",
        ):
            response = client.get(path)
            assert response.status_code in {200, 302}, path
            if response.status_code == 302:
                assert "/registration-status" not in response.headers["Location"]


def test_incomplete_shelter_is_sent_to_registration_and_post_is_denied(tmp_path):
    app = make_app(tmp_path)
    name = "Incomplete Shelter"
    add_user(app, name, "Pet Shelter", shelter_profile(complete=False))

    with app.test_client() as client:
        login_as(client, name, "Pet Shelter")
        response = client.get("/shelter-dashboard")
        assert response.status_code == 302
        assert response.headers["Location"].endswith("/shelter-registration?step=1")

        response = client.post("/shelter/pets", data={"name": "Unauthorized Pet"})
        assert response.status_code == 302
        assert response.headers["Location"].endswith("/shelter-registration?step=1")


@pytest.mark.parametrize(
    "status",
    ["Pending", "Rejected"],
)
def test_unapproved_veterinarian_cannot_access_dashboard_or_modules(tmp_path, status):
    app = make_app(tmp_path)
    name = f"Dr {status} Vet"
    add_user(app, name, "Veterinarian", veterinarian_profile(status))

    with app.test_client() as client:
        login_as(client, name, "Veterinarian")
        for path in (
            "/veterinarian-dashboard",
            "/veterinarian/appointments",
            "/veterinarian-hub/medical-records",
            "/veterinarian-hub/vaccination-records",
            "/veterinarian/notifications",
            "/veterinarian-hub/my-profile",
        ):
            response = client.get(path)
            assert response.status_code == 302, path
            assert response.headers["Location"].endswith("/registration-status"), path
        response = client.post("/veterinarian-hub/medical-records", data={
            "pet_id": "1",
            "record_date": "2026-10-25",
            "diagnosis": "Unauthorized write",
        })
        assert response.status_code == 302
        assert response.headers["Location"].endswith("/registration-status")


def test_approved_veterinarian_can_access_role_modules(tmp_path):
    app = make_app(tmp_path)
    name = "Dr Approved Vet"
    add_user(app, name, "Veterinarian", veterinarian_profile("Verified"))

    with app.test_client() as client:
        login_as(client, name, "Veterinarian")
        for path in (
            "/veterinarian-dashboard",
            "/veterinarian/appointments",
            "/veterinarian-hub/medical-records",
            "/veterinarian-hub/vaccination-records",
            "/veterinarian/notifications",
            "/veterinarian-hub/my-profile",
        ):
            response = client.get(path)
            assert response.status_code in {200, 302}, path
            if response.status_code == 302:
                assert "/registration-status" not in response.headers["Location"]


def test_incomplete_veterinarian_is_sent_to_registration_and_post_is_denied(tmp_path):
    app = make_app(tmp_path)
    name = "Dr Incomplete Vet"
    add_user(app, name, "Veterinarian", veterinarian_profile(complete=False))

    with app.test_client() as client:
        login_as(client, name, "Veterinarian")
        response = client.get("/veterinarian-dashboard")
        assert response.status_code == 302
        assert response.headers["Location"].endswith("/veterinarian-registration?step=3")

        response = client.post("/veterinarian-hub/vaccination-records", data={})
        assert response.status_code == 302
        assert response.headers["Location"].endswith("/veterinarian-registration?step=3")


def test_legacy_accounts_are_explicitly_grandfathered_without_status_mutation(tmp_path):
    app = make_app(tmp_path)
    shelter_name = "Legacy Profile Shelter"
    vet_name = "Dr Legacy Profile"
    add_user(app, shelter_name, "Pet Shelter", {"shelter_name": "Legacy Shelter Home"})
    add_user(app, vet_name, "Veterinarian", {"qualification": "BVSc", "specialization": "General Practice"})

    with app.test_client() as client:
        login_as(client, shelter_name, "Pet Shelter")
        assert client.get("/shelter-dashboard").status_code == 200
        login_as(client, vet_name, "Veterinarian")
        assert client.get("/veterinarian-dashboard").status_code == 200

    with app.app_context():
        conn = get_db_connection()
        for name in (shelter_name, vet_name):
            row = conn.execute("SELECT profile FROM users WHERE normalized_name = ?", (name.lower(),)).fetchone()
            profile = json.loads(row["profile"])
            assert "verification_status" not in profile
            assert "shelter_registration" not in profile if name == shelter_name else True
            assert "veterinarian_registration" not in profile if name == vet_name else True
        conn.close()


def test_role_selection_marks_new_accounts_incomplete_and_stale_session_status_is_ignored(tmp_path):
    app = make_app(tmp_path)
    shelter_name = "Status Refresh Shelter"
    add_user(app, shelter_name, "Pet Shelter", shelter_profile("Pending"))

    with app.test_client() as client:
        login_as(client, shelter_name, "Pet Shelter", profile=shelter_profile("Approved"))
        response = client.get("/shelter-dashboard")
        assert response.status_code == 302
        assert response.headers["Location"].endswith("/registration-status")

        update_profile(app, shelter_name, shelter_profile("Approved"))
        response = client.get("/shelter-dashboard")
        assert response.status_code == 200

        new_name = "New Role Selection"
        with app.app_context():
            conn = get_db_connection()
            conn.execute(
                "INSERT INTO users (name, normalized_name, profile) VALUES (?, ?, ?)",
                (new_name, new_name.lower(), json.dumps({"name": new_name})),
            )
            conn.commit()
            conn.close()
        with client.session_transaction() as session:
            session.pop("account_id", None)
            session["user"] = {"name": new_name}
            session["profile"] = {"name": new_name}
        response = client.get("/select-role/shelter")
        assert response.status_code == 302
        with app.app_context():
            conn = get_db_connection()
            row = conn.execute(
                "SELECT profile FROM users WHERE normalized_name = ?",
                (new_name.lower(),),
            ).fetchone()
            conn.close()
        assert json.loads(row["profile"])["shelter_registration"]["registration_complete"] is False

        vet_name = "New Veterinarian Role"
        with app.app_context():
            conn = get_db_connection()
            conn.execute(
                "INSERT INTO users (name, normalized_name, profile) VALUES (?, ?, ?)",
                (vet_name, vet_name.lower(), json.dumps({"name": vet_name})),
            )
            conn.commit()
            conn.close()
        with client.session_transaction() as session:
            session.pop("account_id", None)
            session["user"] = {"name": vet_name}
            session["profile"] = {"name": vet_name}
        response = client.get("/select-role/veterinarian")
        assert response.status_code == 302
        with app.app_context():
            conn = get_db_connection()
            row = conn.execute(
                "SELECT profile FROM users WHERE normalized_name = ?",
                (vet_name.lower(),),
            ).fetchone()
            conn.close()
        veterinarian_registration = json.loads(row["profile"])["veterinarian_registration"]
        assert veterinarian_registration["last_completed_step"] == 0
        assert not veterinarian_registration.get("submitted_at")


def test_admin_and_adopter_access_are_unchanged(tmp_path):
    app = make_app(tmp_path)
    add_user(app, "Admin-target Shelter", "Pet Shelter", shelter_profile("Pending"))
    add_user(app, "Adopter Account", "Adopter", {"selected_role": "Adopter"})

    with app.test_client() as client:
        login_as(client, "Admin User", "Admin", is_admin=True)
        assert client.get("/admin/shelters").status_code == 200

        login_as(client, "Adopter Account", "Adopter")
        assert client.get("/my-pet-hub").status_code == 200
        assert client.get("/find-pet").status_code == 200
