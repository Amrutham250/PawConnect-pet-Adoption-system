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


def login_as(client, name):
    with client.session_transaction() as session:
        session["user"] = {"name": name}


def csrf_token(html):
    match = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert match
    return match.group(1)


def listing_data(token, name="Milo", status="Available", photo_name="milo.png"):
    return {
        "csrf_token": token,
        "name": name,
        "pet_type": "dog",
        "description": "A friendly dog looking for a home.",
        "status": status,
        "photo": (io.BytesIO(b"pet photo bytes"), photo_name),
    }


def create_listing(client, name="Milo", status="Available"):
    page = client.get("/shelter/pets")
    response = client.post(
        "/shelter/pets",
        data=listing_data(csrf_token(page.get_data(as_text=True)), name, status),
        content_type="multipart/form-data",
    )
    assert response.status_code == 302


def get_pet(app, name):
    with app.app_context():
        conn = get_db_connection()
        row = conn.execute("SELECT * FROM pets WHERE name = ?", (name,)).fetchone()
        conn.close()
    return dict(row) if row else None


def test_manage_pets_shows_only_the_logged_in_shelters_listings(tmp_path):
    app = make_app(tmp_path)
    add_user(app, "Shelter One", "Pet Shelter")
    add_user(app, "Shelter Two", "Pet Shelter")

    with app.test_client() as client:
        login_as(client, "Shelter One")
        create_listing(client, "One's Pet")
    with app.test_client() as client:
        login_as(client, "Shelter Two")
        create_listing(client, "Two's Pet")

    with app.test_client() as client:
        login_as(client, "Shelter One")
        response = client.get("/shelter/pets")
        html = response.get_data(as_text=True)

        assert response.status_code == 200
        assert "Manage Pets" in html
        assert "Add, update, and manage the pets available at your shelter." in html
        assert "Add New Pet" in html
        assert 'name="name"' in html and 'name="description"' in html
        assert "View" in html and "Edit" in html and "Delete" in html
        assert "category preview" in html
        assert "confirm('Delete this pet listing?" in html
        assert 'class="shelter-hub-nav__link is-active"' in html
        assert html.count('class="shelter-hub-nav__link') == 6
        assert "One&#39;s Pet" in html or "One's Pet" in html
        assert "Two&#39;s Pet" not in html and "Two's Pet" not in html


def test_pet_management_routes_require_shelter_authentication(tmp_path):
    app = make_app(tmp_path)
    add_user(app, "Shelter", "Pet Shelter")
    with app.test_client() as shelter:
        login_as(shelter, "Shelter")
        create_listing(shelter)

    pet = get_pet(app, "Milo")
    with app.test_client() as client:
        assert client.get("/shelter/pets").status_code == 302
        assert client.post("/shelter/pets").status_code == 302
        assert client.get(f"/shelter/pets/{pet['id']}/edit").status_code == 302
        assert client.post(f"/shelter/pets/{pet['id']}/edit").status_code == 302
        assert client.post(f"/shelter/pets/{pet['id']}/delete").status_code == 302


def test_create_pet_upload_and_find_pet_use_the_database_listing(tmp_path):
    app = make_app(tmp_path)
    shelter_id = add_user(app, "Shelter", "Pet Shelter")
    add_user(app, "Adopter", "Adopter")

    with app.test_client() as shelter:
        login_as(shelter, "Shelter")
        create_listing(shelter)

        with app.app_context():
            conn = get_db_connection()
            count = conn.execute("SELECT COUNT(*) FROM pets").fetchone()[0]
            conn.close()
        assert count == 1

    pet = get_pet(app, "Milo")
    assert pet["shelter_id"] == shelter_id
    assert pet["pet_type"] == "dog"
    assert pet["status"] == "Available"
    assert pet["image_path"].startswith("uploads/pet_")
    photo_path = tmp_path / "static" / pet["image_path"]
    assert photo_path.is_file()

    with app.test_client() as adopter:
        login_as(adopter, "Adopter")
        with adopter.session_transaction() as session:
            session["profile"] = {"adoption_preferences": {"pet_type": "dog"}}
        page = adopter.get("/find-pet?pet_type=dog")
        html = page.get_data(as_text=True)
        assert page.status_code == 200
        assert "Milo" in html
        assert f"/static/{pet['image_path']}" in html

        token = csrf_token(html)
        response = adopter.post(
            f"/pets/{pet['id']}/adoption-requests",
            data={"csrf_token": token},
        )
        assert response.status_code == 302

    with app.app_context():
        conn = get_db_connection()
        status = conn.execute("SELECT status FROM pets WHERE id = ?", (pet["id"],)).fetchone()["status"]
        conn.close()
    assert status == "Available"


def test_edit_pet_retains_or_safely_replaces_its_photo(tmp_path):
    app = make_app(tmp_path)
    add_user(app, "Shelter", "Pet Shelter")

    with app.test_client() as client:
        login_as(client, "Shelter")
        create_listing(client)
        original = get_pet(app, "Milo")
        original_photo = tmp_path / "static" / original["image_path"]

        edit_page = client.get(f"/shelter/pets/{original['id']}/edit")
        edit_html = edit_page.get_data(as_text=True)
        assert edit_page.status_code == 200
        assert 'value="Milo"' in edit_html
        assert 'value="Available" selected' in edit_html
        token = csrf_token(edit_html)
        response = client.post(
            f"/shelter/pets/{original['id']}/edit",
            data={
                "csrf_token": token,
                "name": "Milo Updated",
                "pet_type": "dog",
                "description": "Updated description.",
                "status": "Available",
            },
            content_type="multipart/form-data",
        )
        assert response.status_code == 302
        updated = get_pet(app, "Milo Updated")
        assert updated["image_path"] == original["image_path"]
        assert original_photo.is_file()

        edit_page = client.get(f"/shelter/pets/{updated['id']}/edit")
        response = client.post(
            f"/shelter/pets/{updated['id']}/edit",
            data={
                "csrf_token": csrf_token(edit_page.get_data(as_text=True)),
                "name": "Milo Updated",
                "pet_type": "dog",
                "description": "Updated description.",
                "status": "Available",
                "photo": (io.BytesIO(b"replacement photo bytes"), "milo.png"),
            },
            content_type="multipart/form-data",
        )
        assert response.status_code == 302
        replaced = get_pet(app, "Milo Updated")
        replacement_photo = tmp_path / "static" / replaced["image_path"]
        assert replaced["image_path"] != original["image_path"]
        assert replacement_photo.is_file()
        assert not original_photo.exists()


def test_shelter_cannot_edit_or_delete_another_shelters_pet(tmp_path):
    app = make_app(tmp_path)
    owner_id = add_user(app, "Owner Shelter", "Pet Shelter")
    add_user(app, "Other Shelter", "Pet Shelter")
    with app.test_client() as owner:
        login_as(owner, "Owner Shelter")
        create_listing(owner)
    pet = get_pet(app, "Milo")

    with app.test_client() as other:
        login_as(other, "Other Shelter")
        assert other.get(f"/shelter/pets/{pet['id']}/edit").status_code == 404
        page = other.get("/shelter/pets")
        token = csrf_token(page.get_data(as_text=True))
        edit_response = other.post(
            f"/shelter/pets/{pet['id']}/edit",
            data={
                "csrf_token": token,
                "name": "Stolen Listing",
                "pet_type": "cat",
                "description": "Not owned by this shelter.",
                "status": "Available",
            },
        )
        delete_response = other.post(
            f"/shelter/pets/{pet['id']}/delete",
            data={"csrf_token": token},
        )
        assert edit_response.status_code == 404
        assert delete_response.status_code == 404

    unchanged = get_pet(app, "Milo")
    assert unchanged["shelter_id"] == owner_id
    assert get_pet(app, "Stolen Listing") is None


def test_delete_owned_pet_and_block_deletion_with_adoption_records(tmp_path):
    app = make_app(tmp_path)
    shelter_id = add_user(app, "Shelter", "Pet Shelter")
    adopter_id = add_user(app, "Adopter", "Adopter")

    with app.test_client() as client:
        login_as(client, "Shelter")
        create_listing(client, "Delete Me")
        deletable = get_pet(app, "Delete Me")
        photo_path = tmp_path / "static" / deletable["image_path"]
        page = client.get("/shelter/pets")
        response = client.post(
            f"/shelter/pets/{deletable['id']}/delete",
            data={"csrf_token": csrf_token(page.get_data(as_text=True))},
        )
        assert response.status_code == 302
        assert get_pet(app, "Delete Me") is None
        assert not photo_path.exists()

        for name, request_status in (("Pending Pet", "Pending"), ("Completed Pet", "Completed")):
            create_listing(client, name)
            pet = get_pet(app, name)
            with app.app_context():
                conn = get_db_connection()
                conn.execute(
                    "INSERT INTO adoption_requests (adopter_id, pet_id, status) VALUES (?, ?, ?)",
                    (adopter_id, pet["id"], request_status),
                )
                conn.commit()
                conn.close()
            page = client.get("/shelter/pets")
            blocked = client.post(
                f"/shelter/pets/{pet['id']}/delete",
                data={"csrf_token": csrf_token(page.get_data(as_text=True))},
                follow_redirects=True,
            )
            assert "has adoption records and cannot be deleted" in blocked.get_data(as_text=True)
            assert get_pet(app, name) is not None


def test_validation_rejects_bad_uploads_and_prevents_relisting_nonavailable_pets(tmp_path):
    app = make_app(tmp_path)
    add_user(app, "Shelter", "Pet Shelter")
    add_user(app, "Adopter", "Adopter")

    with app.test_client() as client:
        login_as(client, "Shelter")
        page = client.get("/shelter/pets")
        token = csrf_token(page.get_data(as_text=True))
        invalid_photo = client.post(
            "/shelter/pets",
            data=listing_data(token, photo_name="malware.txt"),
            content_type="multipart/form-data",
        )
        assert invalid_photo.status_code == 200
        assert "Choose a JPG, PNG, WEBP, or GIF photo." in invalid_photo.get_data(as_text=True)
        assert get_pet(app, "Milo") is None

        create_listing(client, "Unavailable Pet", "Unavailable")
        unavailable = get_pet(app, "Unavailable Pet")
        page = client.get(f"/shelter/pets/{unavailable['id']}/edit")
        status_attempt = client.post(
            f"/shelter/pets/{unavailable['id']}/edit",
            data={
                "csrf_token": csrf_token(page.get_data(as_text=True)),
                "name": unavailable["name"],
                "pet_type": unavailable["pet_type"],
                "description": unavailable["description"],
                "status": "Available",
            },
        )
        assert status_attempt.status_code == 200
        assert get_pet(app, "Unavailable Pet")["status"] == "Unavailable"

        with app.test_client() as adopter:
            login_as(adopter, "Adopter")
            with adopter.session_transaction() as session:
                session["profile"] = {"adoption_preferences": {"pet_type": "dog"}}
            available_page = adopter.get("/find-pet?pet_type=dog").get_data(as_text=True)
            assert "Unavailable Pet" not in available_page

        with app.app_context():
            conn = get_db_connection()
            conn.execute("UPDATE pets SET status = 'Adopted' WHERE id = ?", (unavailable["id"],))
            conn.commit()
            conn.close()
        page = client.get(f"/shelter/pets/{unavailable['id']}/edit")
        adopted_attempt = client.post(
            f"/shelter/pets/{unavailable['id']}/edit",
            data={
                "csrf_token": csrf_token(page.get_data(as_text=True)),
                "name": unavailable["name"],
                "pet_type": unavailable["pet_type"],
                "description": unavailable["description"],
                "status": "Available",
            },
        )
        assert adopted_attempt.status_code == 200
        assert get_pet(app, "Unavailable Pet")["status"] == "Adopted"

        with app.test_client() as adopter:
            login_as(adopter, "Adopter")
            with adopter.session_transaction() as session:
                session["profile"] = {"adoption_preferences": {"pet_type": "dog"}}
            adopted_page = adopter.get("/find-pet?pet_type=dog").get_data(as_text=True)
            assert "Unavailable Pet" not in adopted_page

        page = client.get("/shelter/pets")
        assert client.post("/shelter/pets", data={"name": "No CSRF"}).status_code == 400