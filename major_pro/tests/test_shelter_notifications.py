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
            (name, name.lower(), role),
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
            (shelter_id, name, "A friendly dog seeking a home.", f"uploads/{name.lower()}.jpg", status),
        )
        pet_id = cursor.lastrowid
        conn.commit()
        conn.close()
    return pet_id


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


def notification_rows(app):
    with app.app_context():
        conn = get_db_connection()
        rows = conn.execute("SELECT * FROM notifications ORDER BY id").fetchall()
        conn.close()
    return [dict(row) for row in rows]


def submit_request(client, pet_id):
    page = client.get("/find-pet?pet_type=dog")
    return client.post(
        f"/pets/{pet_id}/adoption-requests",
        data={"csrf_token": csrf_token(page.get_data(as_text=True))},
    )


def test_shelter_notifications_auth_empty_state_and_existing_bell(tmp_path):
    app = make_app(tmp_path)
    add_user(app, "Notifications Shelter", "Pet Shelter")

    with app.test_client() as client:
        assert client.get("/shelter/notifications").status_code == 302
        login_as(client, "Notifications Shelter")
        response = client.get("/shelter/notifications")
        html = response.get_data(as_text=True)
        assert response.status_code == 200
        assert "Notifications" in html
        assert "Stay updated on your pets and adoption activities." in html
        assert 'class="shelter-hub-nav__link is-active"' in html
        assert "You're all caught up! No notifications yet." in html
        assert client.get("/notifications").status_code == 302


def test_successful_request_creates_one_persistent_shelter_notification(tmp_path):
    app = make_app(tmp_path)
    shelter_name = "Request Notice Shelter"
    shelter_id = add_user(app, shelter_name, "Pet Shelter")
    add_user(app, "Request Notice Applicant", "Adopter")
    pet_id = add_pet(app, shelter_id, "Notice Dog")

    with app.test_client() as adopter:
        login_as(adopter, "Request Notice Applicant")
        response = submit_request(adopter, pet_id)
        assert response.status_code == 302
        request_id = int(response.location.split("pet_type=")[0].split("/")[-1]) if False else None

    rows = notification_rows(app)
    assert len(rows) == 1
    notification = rows[0]
    assert notification["shelter_id"] == shelter_id
    assert notification["event_type"] == "request_submitted"
    assert notification["title"] == "New adoption request"
    assert "Notice Dog" in notification["message"]
    assert notification["is_read"] == 0
    assert notification["adoption_request_id"] is not None

    restarted_app = make_app(tmp_path)
    with restarted_app.test_client() as shelter:
        login_as(shelter, shelter_name)
        page = shelter.get("/shelter/notifications")
        html = page.get_data(as_text=True)
        assert page.status_code == 200
        assert "New adoption request" in html
        assert "Notice Dog" in html
        assert f"/shelter/adoption-requests/{notification['adoption_request_id']}" in html
        shelter.get("/shelter/notifications")
    assert len(notification_rows(restarted_app)) == 1


def test_failed_and_duplicate_request_submissions_do_not_duplicate_notifications(tmp_path):
    app = make_app(tmp_path)
    shelter_id = add_user(app, "Failed Notice Shelter", "Pet Shelter")
    add_user(app, "Failed Notice Applicant", "Adopter")
    available_pet = add_pet(app, shelter_id, "Available Dog")
    unavailable_pet = add_pet(app, shelter_id, "Unavailable Dog", "Unavailable")

    with app.test_client() as adopter:
        login_as(adopter, "Failed Notice Applicant")
        assert submit_request(adopter, available_pet).status_code == 302
        assert submit_request(adopter, available_pet).status_code == 302
        assert submit_request(adopter, unavailable_pet).status_code == 302
        assert submit_request(adopter, 99999).status_code == 302

    rows = notification_rows(app)
    assert len(rows) == 1
    assert rows[0]["event_type"] == "request_submitted"


def test_pending_cancellation_creates_one_shelter_notification(tmp_path):
    app = make_app(tmp_path)
    shelter_id = add_user(app, "Cancellation Notice Shelter", "Pet Shelter")
    add_user(app, "Cancellation Notice Applicant", "Adopter")
    pet_id = add_pet(app, shelter_id, "Cancelled Dog")

    with app.test_client() as adopter:
        login_as(adopter, "Cancellation Notice Applicant")
        submit_request(adopter, pet_id)
        history = adopter.get("/adoption-requests")
        request_id = notification_request_id = None
        with app.app_context():
            conn = get_db_connection()
            request_id = conn.execute("SELECT id FROM adoption_requests").fetchone()["id"]
            conn.close()
        response = adopter.post(
            f"/adoption-requests/{request_id}/cancel",
            data={"csrf_token": csrf_token(history.get_data(as_text=True))},
        )
        assert response.status_code == 302

    rows = [row for row in notification_rows(app) if row["shelter_id"] == shelter_id]
    assert len(rows) == 2
    cancel_notice = rows[1]
    assert cancel_notice["shelter_id"] == shelter_id
    assert cancel_notice["adoption_request_id"] == request_id
    assert cancel_notice["event_type"] == "request_cancelled"
    assert "Cancelled Dog" in cancel_notice["message"]


def test_completed_adoption_creates_shelter_notification_after_success(tmp_path):
    app = make_app(tmp_path)
    shelter_name = "Completion Notice Shelter"
    adopter_name = "Completion Notice Applicant"
    shelter_id = add_user(app, shelter_name, "Pet Shelter")
    add_user(app, adopter_name, "Adopter")
    pet_id = add_pet(app, shelter_id, "Completed Notice Dog")

    with app.test_client() as adopter:
        login_as(adopter, adopter_name)
        submit_request(adopter, pet_id)
    with app.app_context():
        conn = get_db_connection()
        request_id = conn.execute("SELECT id FROM adoption_requests").fetchone()["id"]
        conn.close()

    with app.test_client() as shelter:
        login_as(shelter, shelter_name)
        page = shelter.get("/shelter/adoption-requests")
        token = csrf_token(page.get_data(as_text=True))
        shelter.post("/shelter/adoption-requests", data={"csrf_token": token, "request_id": request_id, "status": "Approved"})
        management = shelter.get("/shelter/adoption-management")
        token = csrf_token(management.get_data(as_text=True))
        completed = shelter.post(
            "/shelter/adoption-requests",
            data={"csrf_token": token, "request_id": request_id, "status": "Completed", "return_to": "adoption-management"},
        )
        assert completed.status_code == 302
        assert completed.location.endswith("/shelter/adoption-management")
        repeated = shelter.post(
            "/shelter/adoption-requests",
            data={"csrf_token": token, "request_id": request_id, "status": "Completed", "return_to": "adoption-management"},
        )
        assert repeated.status_code == 302

    rows = [row for row in notification_rows(app) if row["shelter_id"] == shelter_id]
    assert len(rows) == 2
    completed_notice = rows[1]
    assert completed_notice["shelter_id"] == shelter_id
    assert completed_notice["event_type"] == "adoption_completed"
    assert completed_notice["adoption_request_id"] == request_id
    assert "Completed Notice Dog" in completed_notice["message"]


def test_shelters_only_see_and_mark_their_own_notifications_read(tmp_path):
    app = make_app(tmp_path)
    shelter_one_name = "Notification Shelter One"
    shelter_two_name = "Notification Shelter Two"
    shelter_one_id = add_user(app, shelter_one_name, "Pet Shelter")
    shelter_two_id = add_user(app, shelter_two_name, "Pet Shelter")
    adopter_one = add_user(app, "Notification Applicant One", "Adopter")
    adopter_two = add_user(app, "Notification Applicant Two", "Adopter")
    pet_one = add_pet(app, shelter_one_id, "One's Notice Pet")
    pet_one_second = add_pet(app, shelter_one_id, "One's Second Notice Pet")
    pet_two = add_pet(app, shelter_two_id, "Two's Notice Pet")

    with app.test_client() as client:
        login_as(client, "Notification Applicant One")
        submit_request(client, pet_one)
        submit_request(client, pet_one_second)
    with app.test_client() as client:
        login_as(client, "Notification Applicant Two")
        submit_request(client, pet_two)

    rows = notification_rows(app)
    one_notifications = [row for row in rows if row["shelter_id"] == shelter_one_id]
    one_notification = one_notifications[0]
    two_notification = next(row for row in rows if row["shelter_id"] == shelter_two_id)

    with app.test_client() as shelter_one:
        login_as(shelter_one, shelter_one_name)
        page = shelter_one.get("/shelter/notifications")
        html = page.get_data(as_text=True)
        assert "One&#39;s Notice Pet" in html or "One's Notice Pet" in html
        assert "Two&#39;s Notice Pet" not in html and "Two's Notice Pet" not in html
        assert 'aria-label="2 unread notifications"' in html
        token = csrf_token(html)
        denied = shelter_one.post(
            f"/shelter/notifications/{two_notification['id']}/read",
            data={"csrf_token": token},
        )
        assert denied.status_code == 404
        assert shelter_one.post(
            f"/shelter/notifications/{one_notification['id']}/read",
            data={"csrf_token": token},
        ).status_code == 302
        assert shelter_one.post(
            "/shelter/notifications/read-all",
            data={"csrf_token": token},
        ).status_code == 302

    rows = notification_rows(app)
    assert all(row["is_read"] == 1 for row in rows if row["shelter_id"] == shelter_one_id)
    assert next(row for row in rows if row["id"] == two_notification["id"])["is_read"] == 0

    restarted_app = make_app(tmp_path)
    with restarted_app.test_client() as shelter_one:
        login_as(shelter_one, shelter_one_name)
        html = shelter_one.get("/shelter/notifications").get_data(as_text=True)
        assert html.count('class="shelter-notification__state">Read</span>') == 2
        assert "Unread" not in html


def test_page_refresh_does_not_create_notifications_and_empty_state_is_clear(tmp_path):
    app = make_app(tmp_path)
    add_user(app, "Refresh Test Shelter", "Pet Shelter")

    with app.test_client() as client:
        login_as(client, "Refresh Test Shelter")
        for _ in range(3):
            page = client.get("/shelter/notifications")
            assert "You're all caught up! No notifications yet." in page.get_data(as_text=True)
    assert notification_rows(app) == []