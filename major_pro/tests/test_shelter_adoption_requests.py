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
    app.static_folder = str(tmp_path / "static")
    return app


def add_user(app, name, role, profile=None):
    with app.app_context():
        conn = get_db_connection()
        cursor = conn.execute(
            "INSERT INTO users (name, normalized_name, email, phone, selected_role, profile) VALUES (?, ?, ?, ?, ?, ?)",
            (
                name,
                name.strip().lower(),
                (profile or {}).get("email", ""),
                (profile or {}).get("phone", ""),
                role,
                json.dumps(profile or {}),
            ),
        )
        user_id = cursor.lastrowid
        conn.commit()
        conn.close()
    return user_id


def add_pet(app, shelter_id, name="Milo", status="Available"):
    with app.app_context():
        conn = get_db_connection()
        cursor = conn.execute(
            "INSERT INTO pets (shelter_id, name, pet_type, description, image_path, status) VALUES (?, ?, 'dog', ?, ?, ?)",
            (shelter_id, name, "A gentle dog seeking a home.", f"uploads/{name.lower()}.jpg", status),
        )
        pet_id = cursor.lastrowid
        conn.commit()
        conn.close()
    return pet_id


def add_request(app, adopter_id, pet_id, status="Pending"):
    with app.app_context():
        conn = get_db_connection()
        cursor = conn.execute(
            "INSERT INTO adoption_requests (adopter_id, pet_id, status) VALUES (?, ?, ?)",
            (adopter_id, pet_id, status),
        )
        request_id = cursor.lastrowid
        conn.commit()
        conn.close()
    return request_id


def login_as(client, name):
    with client.session_transaction() as session:
        session["user"] = {"name": name}


def csrf_token(html):
    match = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert match
    return match.group(1)


def session_csrf_token(client):
    with client.session_transaction() as session:
        return session["_csrf_token"]


def respond(client, request_id, status, token, return_to=None):
    data = {"csrf_token": token, "request_id": str(request_id), "status": status}
    if return_to:
        data["return_to"] = return_to
    return client.post(
        "/shelter/adoption-requests",
        data=data,
    )


def submit_adoption_request(client, pet_id):
    page = client.get("/find-pet?pet_type=dog")
    return client.post(
        f"/pets/{pet_id}/adoption-requests",
        data={"csrf_token": csrf_token(page.get_data(as_text=True))},
    )


def get_request(app, request_id):
    with app.app_context():
        conn = get_db_connection()
        row = conn.execute("SELECT * FROM adoption_requests WHERE id = ?", (request_id,)).fetchone()
        conn.close()
    return dict(row) if row else None


def get_pet(app, pet_id):
    with app.app_context():
        conn = get_db_connection()
        row = conn.execute("SELECT * FROM pets WHERE id = ?", (pet_id,)).fetchone()
        conn.close()
    return dict(row) if row else None


def test_shelter_request_list_uses_hub_shell_and_only_owned_pet_requests(tmp_path):
    app = make_app(tmp_path)
    shelter_one = add_user(app, "Shelter One", "Pet Shelter")
    shelter_two = add_user(app, "Shelter Two", "Pet Shelter")
    adopter = add_user(app, "Applicant", "Adopter")
    own_pet = add_pet(app, shelter_one, "One's Dog")
    other_pet = add_pet(app, shelter_two, "Two's Dog")
    add_request(app, adopter, own_pet)
    add_request(app, adopter, other_pet)

    with app.test_client() as client:
        login_as(client, "Shelter One")
        response = client.get("/shelter/adoption-requests")
        html = response.get_data(as_text=True)

        assert response.status_code == 200
        assert "Adoption Requests" in html
        assert "Review and respond to requests for pets listed by your shelter." in html
        assert 'class="shelter-hub-nav__link is-active"' in html
        assert html.count('class="shelter-hub-nav__link') == 6
        assert "One&#39;s Dog" in html or "One's Dog" in html
        assert "Two&#39;s Dog" not in html and "Two's Dog" not in html
        assert "No adoption requests yet." not in html


def test_request_detail_is_owned_and_discloses_only_relevant_adopter_data(tmp_path):
    app = make_app(tmp_path)
    shelter_one = add_user(app, "Shelter One", "Pet Shelter")
    shelter_two = add_user(app, "Shelter Two", "Pet Shelter")
    adopter_profile = {
        "email": "applicant@example.test",
        "phone": "555-0100",
        "dob": "private-birth-date",
        "address": "private-home-address",
        "verification": {"id_proof": "private-document-path"},
        "adoption_preferences": {"preferred_breed": "Collie", "preferred_age": "Adult"},
        "lifestyle": {"residence_type": "House", "other_pets": "One cat"},
    }
    adopter = add_user(app, "Applicant", "Adopter", adopter_profile)
    pet_id = add_pet(app, shelter_one, "Milo")
    owned_request = add_request(app, adopter, pet_id)
    other_request = add_request(app, adopter, add_pet(app, shelter_two, "Other Dog"))

    with app.test_client() as client:
        login_as(client, "Shelter One")
        page = client.get(f"/shelter/adoption-requests/{owned_request}")
        html = page.get_data(as_text=True)
        assert page.status_code == 200
        assert "Milo" in html and "Collie" in html and "House" in html
        assert "applicant@example.test" in html and "555-0100" in html
        assert "private-birth-date" not in html
        assert "private-home-address" not in html
        assert "private-document-path" not in html
        assert client.get(f"/shelter/adoption-requests/{other_request}").status_code == 404

    with app.test_client() as other_shelter:
        login_as(other_shelter, "Shelter Two")
        token = csrf_token(other_shelter.get("/shelter/adoption-requests").get_data(as_text=True))
        assert other_shelter.get(f"/shelter/adoption-requests/{owned_request}").status_code == 404
        assert respond(other_shelter, owned_request, "Approved", token).status_code == 404

    assert get_request(app, owned_request)["status"] == "Pending"


def test_request_list_and_detail_require_shelter_authentication(tmp_path):
    app = make_app(tmp_path)
    shelter_id = add_user(app, "Shelter", "Pet Shelter")
    adopter = add_user(app, "Applicant", "Adopter")
    request_id = add_request(app, adopter, add_pet(app, shelter_id))

    with app.test_client() as client:
        assert client.get("/shelter/adoption-requests").status_code == 302
        assert client.get(f"/shelter/adoption-requests/{request_id}").status_code == 302
        assert client.post("/shelter/adoption-requests").status_code == 302


def test_empty_request_list_shows_empty_state(tmp_path):
    app = make_app(tmp_path)
    add_user(app, "Shelter", "Pet Shelter")
    with app.test_client() as client:
        login_as(client, "Shelter")
        response = client.get("/shelter/adoption-requests")
        assert response.status_code == 200
        assert "No adoption requests yet." in response.get_data(as_text=True)


def test_pending_request_can_be_approved_and_competing_requests_are_rejected(tmp_path):
    app = make_app(tmp_path)
    shelter_id = add_user(app, "Shelter", "Pet Shelter")
    adopter_one = add_user(app, "Applicant One", "Adopter")
    adopter_two = add_user(app, "Applicant Two", "Adopter")
    pet_id = add_pet(app, shelter_id)
    approved_id = add_request(app, adopter_one, pet_id)
    competing_id = add_request(app, adopter_two, pet_id)

    with app.test_client() as client:
        login_as(client, "Shelter")
        client.get("/shelter/adoption-requests")
        token = session_csrf_token(client)
        response = respond(client, approved_id, "Approved", token)
        assert response.status_code == 302
        result_page = client.get("/shelter/adoption-requests").get_data(as_text=True)
        assert "marked approved" in result_page
        assert "Other pending requests for this pet were rejected" in result_page

    assert get_request(app, approved_id)["status"] == "Approved"
    assert get_request(app, competing_id)["status"] == "Rejected"
    with app.app_context():
        conn = get_db_connection()
        pet_status = conn.execute("SELECT status FROM pets WHERE id = ?", (pet_id,)).fetchone()["status"]
        conn.close()
    assert pet_status == "Unavailable"

    for adopter_name, expected_status in (("Applicant One", "Approved"), ("Applicant Two", "Rejected")):
        with app.test_client() as adopter_client:
            login_as(adopter_client, adopter_name)
            history = adopter_client.get("/adoption-requests").get_data(as_text=True)
            assert expected_status in history


def test_pending_request_can_be_rejected_without_changing_pet_availability(tmp_path):
    app = make_app(tmp_path)
    shelter_id = add_user(app, "Shelter", "Pet Shelter")
    adopter_id = add_user(app, "Applicant", "Adopter")
    pet_id = add_pet(app, shelter_id)

    with app.test_client() as adopter:
        login_as(adopter, "Applicant")
        assert submit_adoption_request(adopter, pet_id).status_code == 302

    with app.app_context():
        conn = get_db_connection()
        request_id = conn.execute("SELECT id FROM adoption_requests").fetchone()["id"]
        conn.close()
    with app.test_client() as shelter:
        login_as(shelter, "Shelter")
        token = csrf_token(shelter.get("/shelter/adoption-requests").get_data(as_text=True))
        assert respond(shelter, request_id, "Rejected", token).status_code == 302

    assert get_request(app, request_id)["status"] == "Rejected"
    with app.app_context():
        conn = get_db_connection()
        pet_status = conn.execute("SELECT status FROM pets WHERE id = ?", (pet_id,)).fetchone()["status"]
        conn.close()
    assert pet_status == "Available"
    with app.test_client() as adopter:
        login_as(adopter, "Applicant")
        assert "Rejected" in adopter.get("/adoption-requests").get_data(as_text=True)


def test_processed_request_cannot_be_processed_again(tmp_path):
    app = make_app(tmp_path)
    shelter_id = add_user(app, "Shelter", "Pet Shelter")
    adopter_id = add_user(app, "Applicant", "Adopter")
    request_id = add_request(app, adopter_id, add_pet(app, shelter_id), "Rejected")

    with app.test_client() as client:
        login_as(client, "Shelter")
        client.get("/shelter/adoption-requests")
        token = session_csrf_token(client)
        response = respond(client, request_id, "Approved", token)
        assert response.status_code == 302
        assert "already been processed" in client.get("/shelter/adoption-requests").get_data(as_text=True)

    assert get_request(app, request_id)["status"] == "Rejected"


def test_unavailable_or_adopted_pet_cannot_be_approved(tmp_path):
    app = make_app(tmp_path)
    shelter_id = add_user(app, "Shelter", "Pet Shelter")
    adopter_id = add_user(app, "Applicant", "Adopter")
    request_ids = []
    for status in ("Unavailable", "Adopted"):
        pet_id = add_pet(app, shelter_id, f"{status} Pet", status)
        request_ids.append(add_request(app, adopter_id, pet_id))

    with app.test_client() as client:
        login_as(client, "Shelter")
        token = csrf_token(client.get("/shelter/adoption-requests").get_data(as_text=True))
        for request_id in request_ids:
            assert respond(client, request_id, "Approved", token).status_code == 302
            assert "no longer available" in client.get("/shelter/adoption-requests").get_data(as_text=True)

    assert all(get_request(app, request_id)["status"] == "Pending" for request_id in request_ids)


def test_adopter_submission_rejects_missing_or_unavailable_pets(tmp_path):
    app = make_app(tmp_path)
    add_user(app, "Applicant", "Adopter")
    shelter_id = add_user(app, "Shelter", "Pet Shelter")
    unavailable_pet = add_pet(app, shelter_id, "Unavailable Pet", "Unavailable")

    with app.test_client() as client:
        login_as(client, "Applicant")
        for pet_id in (unavailable_pet, 99999):
            client.get("/find-pet?pet_type=dog")
            response = client.post(
                f"/pets/{pet_id}/adoption-requests",
                data={"csrf_token": session_csrf_token(client)},
            )
            assert response.status_code == 302

    with app.app_context():
        conn = get_db_connection()
        count = conn.execute("SELECT COUNT(*) FROM adoption_requests").fetchone()[0]
        conn.close()
    assert count == 0


def test_adoption_management_lists_only_its_shelters_approved_and_completed_records(tmp_path):
    app = make_app(tmp_path)
    shelter_one = add_user(app, "Management Shelter One", "Pet Shelter")
    shelter_two = add_user(app, "Management Shelter Two", "Pet Shelter")
    adopter = add_user(app, "Management Applicant", "Adopter")
    approved_pet = add_pet(app, shelter_one, "Approved Pet", "Unavailable")
    completed_pet = add_pet(app, shelter_one, "Completed Pet", "Adopted")
    cancelled_pet = add_pet(app, shelter_one, "Cancelled Pet")
    pending_pet = add_pet(app, shelter_one, "Pending Pet")
    rejected_pet = add_pet(app, shelter_one, "Rejected Pet")
    other_pet = add_pet(app, shelter_two, "Other Shelter Pet", "Unavailable")
    add_request(app, adopter, approved_pet, "Approved")
    add_request(app, adopter, completed_pet, "Completed")
    add_request(app, adopter, cancelled_pet, "Cancelled")
    add_request(app, adopter, pending_pet, "Pending")
    add_request(app, adopter, rejected_pet, "Rejected")
    add_request(app, adopter, other_pet, "Approved")

    with app.test_client() as client:
        login_as(client, "Management Shelter One")
        response = client.get("/shelter/adoption-management")
        html = response.get_data(as_text=True)
        assert response.status_code == 200
        assert "Adoption Management" in html
        assert "Track approved adoptions and manage their progress." in html
        assert 'class="shelter-hub-nav__link is-active"' in html
        assert "Approved Pet" in html and "Completed Pet" in html
        assert "Cancelled Pet" in html
        assert "Other Shelter Pet" not in html
        assert "Pending Pet" not in html and "Rejected Pet" not in html
        assert 'aria-label="Approved adoptions: 1"' in html
        assert 'aria-label="Completed adoptions: 1"' in html
        assert 'aria-label="Cancelled adoptions: 1"' in html
        assert html.count("Mark Completed") == 1


def test_adoption_management_requires_shelter_auth_and_has_empty_state(tmp_path):
    app = make_app(tmp_path)
    add_user(app, "Empty Management Shelter", "Pet Shelter")
    add_user(app, "Management Adopter", "Adopter")

    with app.test_client() as client:
        assert client.get("/shelter/adoption-management").status_code == 302
        login_as(client, "Management Adopter")
        assert client.get("/shelter/adoption-management").status_code == 403

    with app.test_client() as client:
        login_as(client, "Empty Management Shelter")
        response = client.get("/shelter/adoption-management")
        assert response.status_code == 200
        html = response.get_data(as_text=True)
        assert "No approved adoptions to manage yet." in html
        assert 'aria-label="Approved adoptions: 0"' in html
        assert 'aria-label="Completed adoptions: 0"' in html
        assert 'aria-label="Cancelled adoptions: 0"' in html


def test_pending_request_cannot_be_completed(tmp_path):
    app = make_app(tmp_path)
    shelter_name = "Pending Management Shelter"
    shelter_id = add_user(app, shelter_name, "Pet Shelter")
    adopter_id = add_user(app, "Pending Management Applicant", "Adopter")
    pet_id = add_pet(app, shelter_id)
    request_id = add_request(app, adopter_id, pet_id)

    with app.test_client() as client:
        login_as(client, shelter_name)
        client.get("/shelter/adoption-management")
        response = respond(client, request_id, "Completed", session_csrf_token(client))
        assert response.status_code == 302
        assert "already been processed" in client.get("/shelter/adoption-requests").get_data(as_text=True)

    assert get_request(app, request_id)["status"] == "Pending"
    assert get_pet(app, pet_id)["status"] == "Available"


def test_completion_synchronizes_pet_availability_and_adopter_pages(tmp_path):
    app = make_app(tmp_path)
    shelter_name = "Workflow Shelter"
    adopter_name = "Workflow Applicant"
    shelter_id = add_user(app, shelter_name, "Pet Shelter")
    adopter_id = add_user(app, adopter_name, "Adopter")
    pet_id = add_pet(app, shelter_id, "Milo")
    request_id = add_request(app, adopter_id, pet_id)

    with app.test_client() as shelter:
        login_as(shelter, shelter_name)
        token = csrf_token(shelter.get("/shelter/adoption-requests").get_data(as_text=True))
        assert respond(shelter, request_id, "Approved", token).status_code == 302

    assert get_request(app, request_id)["status"] == "Approved"
    assert get_pet(app, pet_id)["status"] == "Unavailable"
    with app.test_client() as adopter:
        login_as(adopter, adopter_name)
        assert "Milo" not in adopter.get("/find-pet?pet_type=dog").get_data(as_text=True)
        assert "Approved" in adopter.get("/adoption-requests").get_data(as_text=True)
        assert "Milo" not in adopter.get("/my-pets").get_data(as_text=True)

    with app.test_client() as shelter:
        login_as(shelter, shelter_name)
        management = shelter.get("/shelter/adoption-management")
        assert "Milo" in management.get_data(as_text=True)
        token = csrf_token(management.get_data(as_text=True))
        completed = respond(shelter, request_id, "Completed", token, "adoption-management")
        assert completed.status_code == 302
        assert completed.headers["Location"].endswith("/shelter/adoption-management")
        assert respond(shelter, request_id, "Completed", token, "adoption-management").status_code == 302

    assert get_request(app, request_id)["status"] == "Completed"
    assert get_pet(app, pet_id)["status"] == "Adopted"
    with app.test_client() as adopter:
        login_as(adopter, adopter_name)
        assert "Completed" in adopter.get("/adoption-requests").get_data(as_text=True)
        assert adopter.get("/my-pets").get_data(as_text=True).count("Milo") == 1
        assert "Milo" not in adopter.get("/find-pet?pet_type=dog").get_data(as_text=True)

    with app.app_context():
        conn = get_db_connection()
        request_count = conn.execute(
            "SELECT COUNT(*) FROM adoption_requests WHERE pet_id = ?",
            (pet_id,),
        ).fetchone()[0]
        conn.close()
    assert request_count == 1


def test_my_pets_shows_only_completed_requests_for_the_current_adopter(tmp_path):
    app = make_app(tmp_path)
    shelter_id = add_user(app, "My Pets Shelter", "Pet Shelter")
    adopter_name = "My Pets Applicant"
    adopter_id = add_user(app, adopter_name, "Adopter")
    other_adopter = add_user(app, "Other Applicant", "Adopter")
    pending_pet = add_pet(app, shelter_id, "Pending Pet")
    approved_pet = add_pet(app, shelter_id, "Approved Pet", "Unavailable")
    completed_pet = add_pet(app, shelter_id, "Completed Pet", "Adopted")
    add_request(app, adopter_id, pending_pet, "Pending")
    add_request(app, adopter_id, approved_pet, "Approved")
    add_request(app, adopter_id, completed_pet, "Completed")
    other_pet = add_pet(app, shelter_id, "Other Adopter Pet", "Adopted")
    add_request(app, other_adopter, other_pet, "Completed")

    with app.test_client() as client:
        login_as(client, adopter_name)
        html = client.get("/my-pets").get_data(as_text=True)
        assert "Completed Pet" in html
        assert "Pending Pet" not in html
        assert "Approved Pet" not in html
        assert "Other Adopter Pet" not in html


def test_other_shelter_cannot_complete_an_adoption_it_does_not_own(tmp_path):
    app = make_app(tmp_path)
    owner_name = "Adoption Owner Shelter"
    other_name = "Adoption Other Shelter"
    owner_id = add_user(app, owner_name, "Pet Shelter")
    add_user(app, other_name, "Pet Shelter")
    adopter_id = add_user(app, "Adoption Owner Applicant", "Adopter")
    pet_id = add_pet(app, owner_id, "Owner Pet", "Unavailable")
    request_id = add_request(app, adopter_id, pet_id, "Approved")

    with app.test_client() as client:
        login_as(client, other_name)
        client.get("/shelter/adoption-requests")
        response = respond(client, request_id, "Completed", session_csrf_token(client))
        assert response.status_code == 404

    assert get_request(app, request_id)["status"] == "Approved"
    assert get_pet(app, pet_id)["status"] == "Unavailable"