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


def add_user(app, name, role, profile=None):
    with app.app_context():
        conn = get_db_connection()
        cursor = conn.execute(
            "INSERT INTO users (name, normalized_name, selected_role, profile) VALUES (?, ?, ?, ?)",
            (name, name.lower(), role, json.dumps(profile or {})),
        )
        user_id = cursor.lastrowid
        conn.commit()
        conn.close()
    return user_id


def login_as(client, name, role, profile=None):
    with client.session_transaction() as session:
        session["user"] = {"name": name}
        session["selected_role"] = role
        session["profile"] = profile or {}
        if role == "Admin":
            session["is_admin"] = True


@pytest.mark.parametrize(
    ("role", "path", "previous_path"),
    (
        ("Pet Shelter", "/shelter/pets", "/shelter-dashboard"),
        ("Pet Shelter", "/shelter/adoption-requests", "/shelter-dashboard"),
        ("Adopter", "/find-pet", "/adopter-dashboard"),
        ("Adopter", "/adoption-requests", "/my-pet-hub"),
        ("Admin", "/admin/adopters", "/admin-dashboard"),
    ),
)
def test_back_link_returns_to_same_origin_previous_page(tmp_path, role, path, previous_path):
    app = make_app(tmp_path)
    profile = {"shelter_name": "Test Shelter"} if role == "Pet Shelter" else {}
    add_user(app, "Back Test User", role, profile)

    with app.test_client() as client:
        login_as(client, "Back Test User", role, profile)
        response = client.get(path, headers={"Referer": f"http://localhost{previous_path}"})
        html = response.get_data(as_text=True)

        assert response.status_code == 200
        assert html.count('class="page-back-link"') == 1
        assert f'href="{previous_path}"' in html


def test_shelter_request_detail_back_link_returns_to_request_list(tmp_path):
    app = make_app(tmp_path)
    shelter_id = add_user(app, "Detail Shelter", "Pet Shelter", {"shelter_name": "Detail Shelter"})
    adopter_id = add_user(app, "Detail Applicant", "Adopter")
    with app.app_context():
        conn = get_db_connection()
        pet_cursor = conn.execute(
            "INSERT INTO pets (shelter_id, name, pet_type, description, image_path) VALUES (?, ?, ?, ?, ?)",
            (shelter_id, "Milo", "dog", "Friendly dog", "uploads/milo.jpg"),
        )
        request_cursor = conn.execute(
            "INSERT INTO adoption_requests (adopter_id, pet_id) VALUES (?, ?)",
            (adopter_id, pet_cursor.lastrowid),
        )
        request_id = request_cursor.lastrowid
        conn.commit()
        conn.close()

    with app.test_client() as client:
        login_as(client, "Detail Shelter", "Pet Shelter", {"shelter_name": "Detail Shelter"})
        response = client.get(
            f"/shelter/adoption-requests/{request_id}",
            headers={"Referer": "http://localhost/shelter/adoption-requests"},
        )
        html = response.get_data(as_text=True)
        assert response.status_code == 200
        assert html.count('class="page-back-link"') == 1
        assert 'href="/shelter/adoption-requests"' in html


@pytest.mark.parametrize(
    ("role", "path", "fallback_path"),
    (
        ("Pet Shelter", "/shelter/pets", "/shelter-dashboard"),
        ("Adopter", "/find-pet", "/adopter-dashboard"),
        ("Admin", "/admin/adopters", "/admin-dashboard"),
    ),
)
def test_direct_page_uses_role_fallback(tmp_path, role, path, fallback_path):
    app = make_app(tmp_path)
    profile = {"shelter_name": "Test Shelter"} if role == "Pet Shelter" else {}
    add_user(app, "Direct Visit User", role, profile)

    with app.test_client() as client:
        login_as(client, "Direct Visit User", role, profile)
        response = client.get(path)
        html = response.get_data(as_text=True)
        assert response.status_code == 200
        assert html.count('class="page-back-link"') == 1
        assert f'href="{fallback_path}"' in html


def test_external_referrer_uses_role_fallback(tmp_path):
    app = make_app(tmp_path)
    profile = {"shelter_name": "Test Shelter"}
    add_user(app, "External Referrer User", "Pet Shelter", profile)

    with app.test_client() as client:
        login_as(client, "External Referrer User", "Pet Shelter", profile)
        for referrer in (
            "https://outside.example/return?next=https://unsafe.example",
            "http://localhost//unsafe.example/path",
        ):
            response = client.get("/shelter/pets", headers={"Referer": referrer})
            html = response.get_data(as_text=True)
            assert response.status_code == 200
            assert html.count('class="page-back-link"') == 1
            assert 'href="/shelter-dashboard"' in html
            assert "outside.example" not in html
            assert "unsafe.example" not in html


@pytest.mark.parametrize("path", ("/login", "/shelter-registration"))
def test_authentication_and_registration_pages_do_not_get_shared_back_link(tmp_path, path):
    app = make_app(tmp_path)
    profile = {"shelter_name": "Test Shelter"}
    add_user(app, "Registration User", "Pet Shelter", profile)

    with app.test_client() as client:
        login_as(client, "Registration User", "Pet Shelter", profile)
        response = client.get(path)
        assert response.status_code == 200
        assert 'class="page-back-link"' not in response.get_data(as_text=True)