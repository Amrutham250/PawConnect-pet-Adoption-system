import io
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


def add_user(app, name, role):
    with app.app_context():
        conn = get_db_connection()
        cursor = conn.execute(
            "INSERT INTO users (name, normalized_name, selected_role, profile) VALUES (?, ?, ?, '{}')",
            (name, name.strip().lower(), role),
        )
        user_id = cursor.lastrowid
        conn.commit()
        conn.close()
    return user_id


def login_as(client, name, role):
    with client.session_transaction() as session:
        session["user"] = {"name": name}
        session["selected_role"] = role


def csrf_token(html):
    match = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert match
    return match.group(1)


def register_pet(client, token, name="Milo"):
    response = client.post(
        "/shelter/pets",
        data={
            "csrf_token": token,
            "name": name,
            "pet_type": "cat",
            "description": "A gentle cat seeking a home.",
            "photo": (io.BytesIO(b"test image bytes"), "milo.png"),
        },
        content_type="multipart/form-data",
    )
    assert response.status_code == 302


def test_real_listing_request_cancel_and_adopter_isolation(tmp_path):
    app = make_app(tmp_path)
    add_user(app, "Shelter One", "Pet Shelter")
    add_user(app, "Adopter One", "Adopter")
    add_user(app, "Adopter Two", "Adopter")

    with app.test_client() as shelter_client:
        login_as(shelter_client, "Shelter One", "Pet Shelter")
        page = shelter_client.get("/shelter/pets")
        register_pet(shelter_client, csrf_token(page.get_data(as_text=True)))

    with app.app_context():
        conn = get_db_connection()
        pet = conn.execute("SELECT * FROM pets").fetchone()
        conn.close()
    assert pet["name"] == "Milo"
    assert pet["image_path"].startswith("uploads/pet_")

    with app.test_client() as adopter_client:
        login_as(adopter_client, "Adopter One", "Adopter")
        with adopter_client.session_transaction() as session:
            session["profile"] = {"adoption_preferences": {"pet_type": "cat"}}

        dashboard_html = adopter_client.get("/adopter-dashboard").get_data(as_text=True)
        assert 'href="/adoption-requests"' in dashboard_html

        page = adopter_client.get("/find-pet")
        html = page.get_data(as_text=True)
        assert "Milo" in html
        assert f"/pets/{pet['id']}/adoption-requests" in html
        assert "Registered Cat Listings" in html
        assert html.count("pet-listing-card") == 1
        assert "pet-photo-card" not in html
        assert "Cat Photos" not in html
        assert html.count('class="btn btn-primary w-100">Adopt</button>') == 1
        assert f'/static/{pet["image_path"]}' in html
        assert 'class="btn btn-primary w-100">Adopt</button>' in html

        token = csrf_token(html)
        submitted = adopter_client.post(
            f"/pets/{pet['id']}/adoption-requests",
            data={"csrf_token": token},
        )
        assert submitted.status_code == 302

        page = adopter_client.get("/find-pet")
        html = page.get_data(as_text=True)
        assert "Your adoption request has been submitted successfully!" in html
        assert 'alert("Your adoption request has been submitted successfully!")' in html
        assert 'href="/adoption-requests"' in html
        assert "View My Requests" in html
        assert "Pending" in html
        assert "Cancel Request" in html

        duplicate = adopter_client.post(
            f"/pets/{pet['id']}/adoption-requests",
            data={"csrf_token": token},
        )
        assert duplicate.status_code == 302
        assert b"You already have an active request for this pet." in adopter_client.get("/find-pet").data

        requests_page = adopter_client.get("/adoption-requests")
        request_html = requests_page.get_data(as_text=True)
        assert "Your adoption request has been submitted successfully!" in request_html
        assert "Milo" in request_html
        assert "PC-000001" in request_html
        assert "Pending" in request_html
        assert "Cancel Request" in request_html
        assert f"/static/{pet['image_path']}" in request_html

        with app.test_client() as other_client:
            login_as(other_client, "Adopter Two", "Adopter")
            other_requests = other_client.get("/adoption-requests").get_data(as_text=True)
            assert "Milo" not in other_requests
            assert "PC-000001" not in other_requests
            with other_client.session_transaction() as session:
                session["_csrf_token"] = "other-adopter-csrf"
            unauthorized_cancel = other_client.post(
                "/adoption-requests/1/cancel",
                data={"csrf_token": "other-adopter-csrf"},
            )
            assert unauthorized_cancel.status_code == 404

        cancel = adopter_client.post(
            "/adoption-requests/1/cancel",
            data={"csrf_token": token},
        )
        assert cancel.status_code == 302
        cancelled_page = adopter_client.get("/adoption-requests").get_data(as_text=True)
        assert "Your adoption request has been cancelled." in cancelled_page
        assert "Cancelled" in cancelled_page
        assert "Cancel Request" not in cancelled_page


def test_cannot_submit_or_cancel_without_auth_or_csrf(tmp_path):
    app = make_app(tmp_path)
    add_user(app, "Adopter", "Adopter")
    with app.test_client() as client:
        assert client.post("/pets/1/adoption-requests").status_code == 302
        login_as(client, "Adopter", "Adopter")
        assert client.post("/pets/1/adoption-requests").status_code == 400


def test_cancel_is_blocked_after_shelter_approval(tmp_path):
    app = make_app(tmp_path)
    add_user(app, "Shelter Two", "Pet Shelter")
    add_user(app, "Adopter Three", "Adopter")

    with app.test_client() as shelter_client:
        login_as(shelter_client, "Shelter Two", "Pet Shelter")
        page = shelter_client.get("/shelter/pets")
        register_pet(shelter_client, csrf_token(page.get_data(as_text=True)), "Nala")

    with app.app_context():
        conn = get_db_connection()
        pet = conn.execute("SELECT id FROM pets").fetchone()
        conn.close()

    with app.test_client() as adopter_client:
        login_as(adopter_client, "Adopter Three", "Adopter")
        with adopter_client.session_transaction() as session:
            session["profile"] = {"adoption_preferences": {"pet_type": "cat"}}
        page = adopter_client.get("/find-pet")
        token = csrf_token(page.get_data(as_text=True))
        adopter_client.post(f"/pets/{pet['id']}/adoption-requests", data={"csrf_token": token})

    with app.test_client() as shelter_client:
        login_as(shelter_client, "Shelter Two", "Pet Shelter")
        page = shelter_client.get("/shelter/adoption-requests")
        token = csrf_token(page.get_data(as_text=True))
        review = shelter_client.post(
            "/shelter/adoption-requests",
            data={"csrf_token": token, "request_id": 1, "status": "Approved"},
        )
        assert review.status_code == 302

    with app.test_client() as adopter_client:
        login_as(adopter_client, "Adopter Three", "Adopter")
        with adopter_client.session_transaction() as session:
            session["profile"] = {"adoption_preferences": {"pet_type": "cat"}}
        page = adopter_client.get("/adoption-requests")
        assert "Approved" in page.get_data(as_text=True)
        assert "Cancel Request" not in page.get_data(as_text=True)
        with adopter_client.session_transaction() as session:
            session["_csrf_token"] = "test-csrf"
        adopter_client.post("/adoption-requests/1/cancel", data={"csrf_token": "test-csrf"})
        with app.app_context():
            conn = get_db_connection()
            status = conn.execute("SELECT status FROM adoption_requests WHERE id = 1").fetchone()["status"]
            conn.close()
        assert status == "Approved"


def test_shelter_cannot_manage_another_shelters_request(tmp_path):
    app = make_app(tmp_path)
    add_user(app, "Owner Shelter", "Pet Shelter")
    add_user(app, "Other Shelter", "Pet Shelter")
    add_user(app, "Adopter Four", "Adopter")

    with app.test_client() as owner:
        login_as(owner, "Owner Shelter", "Pet Shelter")
        page = owner.get("/shelter/pets")
        register_pet(owner, csrf_token(page.get_data(as_text=True)))
    with app.app_context():
        conn = get_db_connection()
        pet_id = conn.execute("SELECT id FROM pets").fetchone()["id"]
        adopter_id = conn.execute("SELECT id FROM users WHERE normalized_name = 'adopter four'").fetchone()["id"]
        conn.execute("INSERT INTO adoption_requests (adopter_id, pet_id) VALUES (?, ?)", (adopter_id, pet_id))
        conn.commit()
        conn.close()

    with app.test_client() as other_shelter:
        login_as(other_shelter, "Other Shelter", "Pet Shelter")
        other_shelter.get("/shelter/adoption-requests")
        with other_shelter.session_transaction() as session:
            session["_csrf_token"] = "test-csrf"
        response = other_shelter.post(
            "/shelter/adoption-requests",
            data={"csrf_token": "test-csrf", "request_id": 1, "status": "Approved"},
        )
        assert response.status_code == 404


def test_active_duplicate_constraint_releases_after_rejection(tmp_path):
    app = make_app(tmp_path)
    add_user(app, "Shelter Three", "Pet Shelter")
    add_user(app, "Adopter Five", "Adopter")
    with app.test_client() as shelter_client:
        login_as(shelter_client, "Shelter Three", "Pet Shelter")
        page = shelter_client.get("/shelter/pets")
        register_pet(shelter_client, csrf_token(page.get_data(as_text=True)))

    with app.test_client() as adopter_client:
        login_as(adopter_client, "Adopter Five", "Adopter")
        with adopter_client.session_transaction() as session:
            session["profile"] = {"adoption_preferences": {"pet_type": "cat"}}
        page = adopter_client.get("/find-pet")
        token = csrf_token(page.get_data(as_text=True))
        adopter_client.post("/pets/1/adoption-requests", data={"csrf_token": token})

    with app.test_client() as shelter_client:
        login_as(shelter_client, "Shelter Three", "Pet Shelter")
        token = csrf_token(shelter_client.get("/shelter/adoption-requests").get_data(as_text=True))
        shelter_client.post("/shelter/adoption-requests", data={"csrf_token": token, "request_id": 1, "status": "Rejected"})

    with app.test_client() as adopter_client:
        login_as(adopter_client, "Adopter Five", "Adopter")
        with adopter_client.session_transaction() as session:
            session["profile"] = {"adoption_preferences": {"pet_type": "cat"}}
        token = csrf_token(adopter_client.get("/find-pet").get_data(as_text=True))
        response = adopter_client.post("/pets/1/adoption-requests", data={"csrf_token": token})
        assert response.status_code == 302
        with app.app_context():
            conn = get_db_connection()
            statuses = [row["status"] for row in conn.execute("SELECT status FROM adoption_requests ORDER BY id")]
            conn.close()
        assert statuses == ["Rejected", "Pending"]
