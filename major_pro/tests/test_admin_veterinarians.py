import json
import re

from main import create_app
from routes.auth import get_db_connection, initialize_database


def test_admin_veterinarians_page_renders(tmp_path):
    app = create_app()
    app.config.update(TESTING=True)
    app.instance_path = str(tmp_path / "instance")
    with app.app_context():
        initialize_database()
    with app.test_client() as client:
        login_as_admin(client)

        response = client.get('/admin/veterinarians')

        assert response.status_code == 200
        assert b'List of Veterinarians' in response.data


def test_admin_veterinarians_lists_all_legacy_and_empty_profile_accounts(tmp_path):
    app = create_app()
    app.config.update(TESTING=True)
    app.instance_path = str(tmp_path / "instance")
    with app.app_context():
        initialize_database()
    with app.app_context():
        conn = get_db_connection()
        conn.execute(
            "INSERT INTO users (name, normalized_name, selected_role, profile) VALUES (?, ?, ?, ?)",
            ("Dr Empty Profile", "dr empty profile", "Veterinarian", None),
        )
        conn.execute(
            "INSERT INTO users (name, normalized_name, selected_role, profile) VALUES (?, ?, ?, ?)",
            ("Dr Legacy Profile", "dr legacy profile", "Veterinarian", json.dumps({"specialization": "Surgery"})),
        )
        conn.commit()
        conn.close()

    with app.test_client() as client:
        with client.session_transaction() as session:
            session["user"] = {"name": "Admin"}
            session["is_admin"] = True
        response = client.get("/admin/veterinarians")
        html = response.get_data(as_text=True)
        assert response.status_code == 200
        assert "Dr Empty Profile" in html
        assert "Dr Legacy Profile" in html


def test_admin_veterinarians_hides_deactivated_accounts(tmp_path):
    app = create_app()
    app.config.update(TESTING=True)
    app.instance_path = str(tmp_path / "instance")
    with app.app_context():
        initialize_database()
    with app.app_context():
        conn = get_db_connection()
        conn.execute(
            "INSERT INTO users (name, normalized_name, selected_role, profile) VALUES (?, ?, ?, ?)",
            ("Dr Archived Vet", "dr archived vet", "Veterinarian", json.dumps({"account_status": "deactivated"})),
        )
        conn.commit()
        conn.close()

    with app.test_client() as client:
        with client.session_transaction() as session:
            session["user"] = {"name": "Admin"}
            session["is_admin"] = True
        response = client.get("/admin/veterinarians")
        assert response.status_code == 200
        assert b"Dr Archived Vet" not in response.data


def add_veterinarian(app, name, registration=None, profile_fields=None):
    profile = dict(profile_fields or {})
    if registration is not None:
        profile["veterinarian_registration"] = registration
    with app.app_context():
        initialize_database()
        conn = get_db_connection()
        cursor = conn.execute(
            "INSERT INTO users (name, normalized_name, email, phone, selected_role, profile) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                name,
                name.strip().lower(),
                f"{name.lower().replace(' ', '.')}@example.test",
                "555-0199",
                "Veterinarian",
                json.dumps(profile),
            ),
        )
        conn.commit()
        veterinarian_id = cursor.lastrowid
        conn.close()
    return veterinarian_id


def pending_registration():
    return {
        "full_name": "Dr Pending Review",
        "qualification": "BVSc",
        "specialization": "Surgery",
        "years_experience": "8",
        "email": "doctor@example.test",
        "clinic_name": "Paw Clinic",
        "clinic_phone": "555-0144",
        "clinic_address": "12 Vet Lane",
        "practice_type": "Own Clinic",
        "council_registration_number": "VET-123",
        "services": ["General Consultation", "Vaccination"],
        "submitted_at": "2026-10-25T12:00:00",
        "verification_status": "Pending",
        "files": {
            "registration_certificate": {
                "filename": "registration.pdf",
                "storage_key": "vet_registration_certificate_" + "a" * 32 + ".pdf",
            },
        },
    }


def veterinarian_admin_page(client):
    response = client.get("/admin/veterinarians")
    html = response.get_data(as_text=True)
    csrf = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert csrf
    return response, html, csrf.group(1)


def login_as_admin(client):
    with client.session_transaction() as session:
        session["user"] = {"name": "Review Admin"}
        session["is_admin"] = True


def saved_profile(app, veterinarian_id):
    with app.app_context():
        conn = get_db_connection()
        row = conn.execute("SELECT profile FROM users WHERE id = ?", (veterinarian_id,)).fetchone()
        conn.close()
    return json.loads(row["profile"] or "{}")


def test_admin_veterinarian_review_shows_completed_registration_details_and_status(tmp_path):
    app = create_app()
    app.config.update(TESTING=True)
    app.instance_path = str(tmp_path / "instance")
    veterinarian_id = add_veterinarian(
        app,
        "Dr Pending Review",
        pending_registration(),
        {"name": "Dr Pending Review", "gender": "Female", "mobile": "555-0199"},
    )

    with app.test_client() as client:
        login_as_admin(client)
        response, html, _ = veterinarian_admin_page(client)

    assert response.status_code == 200
    assert "Pending" in html
    assert "BVSc" in html
    assert "Surgery" in html
    assert "Paw Clinic" in html
    assert "Own Clinic" in html
    assert "doctor@example.test" in html
    assert "Review registration certificate" in html
    assert f'name="veterinarian_id" value="{veterinarian_id}"' in html
    assert "Approve / Verify" in html
    assert "Required reason for rejection" in html


def test_admin_veterinarian_list_distinguishes_incomplete_and_legacy(tmp_path):
    app = create_app()
    app.config.update(TESTING=True)
    app.instance_path = str(tmp_path / "instance")
    add_veterinarian(app, "Dr Incomplete", {"last_completed_step": 2})
    add_veterinarian(app, "Dr Legacy")

    with app.test_client() as client:
        login_as_admin(client)
        response = client.get("/admin/veterinarians")
        html = response.get_data(as_text=True)

    assert response.status_code == 200
    assert "Dr Incomplete" in html
    assert "Incomplete" in html
    assert "Dr Legacy" in html
    assert "Legacy" in html


def test_admin_veterinarian_list_labels_all_review_states_and_only_pending_has_actions(tmp_path):
    app = create_app()
    app.config.update(TESTING=True)
    app.instance_path = str(tmp_path / "instance")
    pending = pending_registration()
    verified = {**pending_registration(), "verification_status": "Verified"}
    rejected = {
        **pending_registration(),
        "verification_status": "Rejected",
        "rejection_reason": "Certificate needs clarification.",
    }
    pending["full_name"] = "Dr Pending State"
    verified["full_name"] = "Dr Verified State"
    rejected["full_name"] = "Dr Rejected State"
    add_veterinarian(app, "Dr Pending State", pending)
    add_veterinarian(app, "Dr Verified State", verified)
    add_veterinarian(app, "Dr Rejected State", rejected)
    add_veterinarian(app, "Dr Incomplete State", {"last_completed_step": 2})
    add_veterinarian(app, "Dr Legacy State")

    with app.test_client() as client:
        login_as_admin(client)
        response, html, _ = veterinarian_admin_page(client)

    assert response.status_code == 200
    for name in (
        "Dr Pending State",
        "Dr Verified State",
        "Dr Rejected State",
        "Dr Incomplete State",
        "Dr Legacy State",
    ):
        assert name in html
    assert "Pending" in html
    assert "Verified" in html
    assert "Rejected" in html
    assert "Incomplete" in html
    assert "Legacy" in html
    assert "Certificate needs clarification." in html
    assert html.count('name="verification_status" value="Verified"') == 1
    assert html.count('name="verification_status" value="Rejected"') == 1


def test_admin_can_approve_pending_veterinarian_and_preserves_registration_data(tmp_path):
    app = create_app()
    app.config.update(TESTING=True)
    app.instance_path = str(tmp_path / "instance")
    registration = pending_registration()
    veterinarian_id = add_veterinarian(
        app,
        "Dr Pending Review",
        registration,
        {"existing_profile_field": "preserve-me"},
    )

    with app.test_client() as client:
        login_as_admin(client)
        with client.session_transaction() as session:
            session["_csrf_token"] = "test-csrf-token"
        response = client.post("/admin/veterinarians", data={
            "csrf_token": "test-csrf-token",
            "veterinarian_id": str(veterinarian_id),
            "verification_status": "Verified",
        })

    assert response.status_code == 302
    saved = saved_profile(app, veterinarian_id)
    reviewed = saved["veterinarian_registration"]
    assert reviewed["verification_status"] == "Verified"
    assert reviewed["reviewed_at"]
    assert reviewed["reviewed_by"] == "Review Admin"
    assert "rejection_reason" not in reviewed
    assert reviewed["files"] == registration["files"]
    assert reviewed["council_registration_number"] == "VET-123"
    assert saved["existing_profile_field"] == "preserve-me"


def test_admin_can_reject_pending_veterinarian_with_reason_and_persists_it(tmp_path):
    app = create_app()
    app.config.update(TESTING=True)
    app.instance_path = str(tmp_path / "instance")
    veterinarian_id = add_veterinarian(app, "Dr Pending Review", pending_registration())

    with app.test_client() as client:
        login_as_admin(client)
        _, _, token = veterinarian_admin_page(client)
        response = client.post("/admin/veterinarians", data={
            "csrf_token": token,
            "veterinarian_id": str(veterinarian_id),
            "verification_status": "Rejected",
            "rejection_reason": "Please provide a clearer registration certificate.",
        })

    assert response.status_code == 302
    reviewed = saved_profile(app, veterinarian_id)["veterinarian_registration"]
    assert reviewed["verification_status"] == "Rejected"
    assert reviewed["rejection_reason"] == "Please provide a clearer registration certificate."
    assert reviewed["reviewed_at"]
    assert reviewed["reviewed_by"] == "Review Admin"


def test_admin_rejection_without_reason_or_csrf_does_not_change_status(tmp_path):
    app = create_app()
    app.config.update(TESTING=True)
    app.instance_path = str(tmp_path / "instance")
    veterinarian_id = add_veterinarian(app, "Dr Pending Review", pending_registration())

    with app.test_client() as client:
        login_as_admin(client)
        _, _, token = veterinarian_admin_page(client)
        missing_reason = client.post("/admin/veterinarians", data={
            "csrf_token": token,
            "veterinarian_id": str(veterinarian_id),
            "verification_status": "Rejected",
            "rejection_reason": "  ",
        })
        missing_csrf = client.post("/admin/veterinarians", data={
            "veterinarian_id": str(veterinarian_id),
            "verification_status": "Verified",
        })

    assert missing_reason.status_code == 302
    assert missing_csrf.status_code == 400
    assert saved_profile(app, veterinarian_id)["veterinarian_registration"]["verification_status"] == "Pending"


def test_non_admin_cannot_review_veterinarian_and_repeat_does_not_overwrite(tmp_path):
    app = create_app()
    app.config.update(TESTING=True)
    app.instance_path = str(tmp_path / "instance")
    veterinarian_id = add_veterinarian(app, "Dr Pending Review", pending_registration())

    with app.test_client() as client:
        with client.session_transaction() as session:
            session["user"] = {"name": "Regular User"}
        unauthorized = client.post("/admin/veterinarians", data={
            "veterinarian_id": str(veterinarian_id),
            "verification_status": "Verified",
        })
        assert unauthorized.status_code == 302
        assert unauthorized.headers["Location"].endswith("/admin-login")

        login_as_admin(client)
        _, _, token = veterinarian_admin_page(client)
        approved = client.post("/admin/veterinarians", data={
            "csrf_token": token,
            "veterinarian_id": str(veterinarian_id),
            "verification_status": "Verified",
        })
        repeated = client.post("/admin/veterinarians", data={
            "csrf_token": token,
            "veterinarian_id": str(veterinarian_id),
            "verification_status": "Rejected",
            "rejection_reason": "This repeated decision must not apply.",
        })

    assert approved.status_code == 302
    assert repeated.status_code == 302
    reviewed = saved_profile(app, veterinarian_id)["veterinarian_registration"]
    assert reviewed["verification_status"] == "Verified"
    assert "rejection_reason" not in reviewed


def test_admin_cannot_review_incomplete_veterinarian(tmp_path):
    app = create_app()
    app.config.update(TESTING=True)
    app.instance_path = str(tmp_path / "instance")
    veterinarian_id = add_veterinarian(app, "Dr Incomplete", {"last_completed_step": 2})

    with app.test_client() as client:
        login_as_admin(client)
        with client.session_transaction() as session:
            session["_csrf_token"] = "test-csrf-token"
        response = client.post("/admin/veterinarians", data={
            "csrf_token": "test-csrf-token",
            "veterinarian_id": str(veterinarian_id),
            "verification_status": "Verified",
        })

    assert response.status_code == 404
    assert "verification_status" not in saved_profile(app, veterinarian_id)["veterinarian_registration"]
