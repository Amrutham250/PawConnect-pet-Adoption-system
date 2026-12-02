import json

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
        conn.execute(
            "INSERT INTO users (name, normalized_name, selected_role, profile) VALUES (?, ?, ?, ?)",
            (name, name.strip().lower(), role, json.dumps(profile or {})),
        )
        conn.commit()
        conn.close()


def login_as(client, name):
    with client.session_transaction() as session:
        session["user"] = {"name": name}


def test_shelter_hub_uses_stored_shelter_and_links_all_six_pages(tmp_path):
    app = make_app(tmp_path)
    add_user(app, "Account One", "Pet Shelter", {"shelter_name": "Northside Animal Home"})
    add_user(app, "Account Two", "Pet Shelter", {"shelter_name": "Lakeside Pet Rescue"})

    with app.test_client() as client:
        login_as(client, "Account One")
        response = client.get("/shelter-dashboard")
        html = response.get_data(as_text=True)

        assert response.status_code == 200
        assert "Northside Animal Home" in html
        assert "Lakeside Pet Rescue" not in html
        assert "Welcome to Shelter Hub" in html
        assert "Manage your pets and adoption activities." in html
        assert "Everything your shelter needs, in one place" in html
        assert "Manage pet listings, review adoption requests" in html
        assert html.count('class="shelter-hub-nav__link') == 6
        assert 'class="shelter-hub-card"' not in html
        assert "images/shelter-dashboard-bg.png" in html

        destinations = (
            "/shelter-dashboard",
            "/shelter/pets",
            "/shelter/adoption-requests",
            "/shelter/adoption-management",
            "/shelter/notifications",
            "/shelter/my-profile",
        )
        for destination in destinations:
            assert f'href="{destination}"' in html
            page = client.get(destination)
            assert page.status_code == 200
            page_html = page.get_data(as_text=True)
            assert "shelter-hub-main" in page_html
            assert "images/shelter-dashboard-bg.png" in page_html
            if destination.startswith("/shelter-hub/"):
                assert "This section is not implemented yet." in page_html

        image = client.get("/static/images/shelter-dashboard-bg.png")
        assert image.status_code == 200
        assert image.mimetype == "image/png"


def test_shelter_hub_requires_a_registered_shelter_session(tmp_path):
    app = make_app(tmp_path)
    add_user(app, "Adopter Account", "Adopter")
    add_user(app, "Incomplete Shelter", "Pet Shelter")

    with app.test_client() as client:
        assert client.get("/shelter-dashboard").status_code == 302

        login_as(client, "Adopter Account")
        assert client.get("/shelter-dashboard").status_code == 403

        login_as(client, "Incomplete Shelter")
        response = client.get("/shelter-dashboard")
        assert response.status_code == 302
        assert response.headers["Location"].endswith("/shelter-registration")


def test_shelter_hub_rejects_unknown_module(tmp_path):
    app = make_app(tmp_path)
    add_user(app, "Shelter Account", "Pet Shelter", {"shelter_name": "Northside Animal Home"})

    with app.test_client() as client:
        login_as(client, "Shelter Account")
        assert client.get("/shelter-hub/unknown").status_code == 404