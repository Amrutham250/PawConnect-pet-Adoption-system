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
            "INSERT INTO users (name, normalized_name, email, selected_role, profile) VALUES (?, ?, ?, ?, ?)",
            (name, name.strip().lower(), "adopter@example.test", role, json.dumps(profile or {})),
        )
        conn.commit()
        conn.close()


def login_as(client, name, role):
    with client.session_transaction() as session:
        session["user"] = {"name": name}
        session["selected_role"] = role
        session["profile"] = {"selected_role": role, "email": "adopter@example.test"}


def test_my_pet_hub_has_clean_welcome_and_ordered_module_sidebar(tmp_path):
    app = make_app(tmp_path)
    add_user(app, "Adopter Hub User", "Adopter")

    with app.test_client() as client:
        login_as(client, "Adopter Hub User", "Adopter")
        response = client.get("/my-pet-hub")
        html = response.get_data(as_text=True)

        assert response.status_code == 200
        assert "MY PET HUB" in html
        assert "Welcome to My Pet Hub" in html
        assert "Your pet adoption and care activities, all in one place." in html
        assert "Your pet journey starts here." in html
        assert "Discover pets, track adoption requests, and manage your pet care activities." in html
        assert "action-card" not in html
        assert "stats-card" not in html
        assert html.count('class="adopter-hub-nav__link') == 9

        labels = (
            "My Pet Hub",
            "Find a Pet",
            "My Adoption Requests",
            "My Pets",
            "Pet Health",
            "Appointments",
            "Care Planner",
            "Notifications",
            "My Profile",
        )
        positions = [html.index(f">{label}</span>") for label in labels]
        assert positions == sorted(positions)
        assert html.count('class="adopter-hub-nav__link is-active"') == 1
        assert 'class="adopter-hub-nav__link is-active" aria-current="page"' in html


def test_each_adopter_module_uses_the_correct_route_and_active_state(tmp_path):
    app = make_app(tmp_path)
    add_user(app, "Adopter Route User", "Adopter")
    expected = (
        ("/my-pet-hub", "/adopter-dashboard", "My Pet Hub"),
        ("/find-pet", "/find-pet", "Find a Pet"),
        ("/adoption-requests", "/adoption-requests", "My Adoption Requests"),
        ("/my-pets", "/my-pets", "My Pets"),
        ("/pet-health", "/pet-health", "Pet Health"),
        ("/appointments", "/appointments", "Appointments"),
        ("/care-planner", "/care-planner", "Care Planner"),
        ("/notifications", "/notifications", "Notifications"),
        ("/my-profile", "/my-profile", "My Profile"),
    )

    with app.test_client() as client:
        login_as(client, "Adopter Route User", "Adopter")
        for page_path, sidebar_path, active_label in expected:
            response = client.get(page_path)
            html = response.get_data(as_text=True)
            assert response.status_code == 200, page_path
            assert 'adopter-hub-main' in html, page_path
            assert 'images/adopter-dashboard-bg.png' in html, page_path
            assert f'href="{sidebar_path}"' in html, page_path
            assert html.count('class="adopter-hub-nav__link is-active"') == 1, page_path
            active_link = html.split('class="adopter-hub-nav__link is-active"', 1)[1].split("</a>", 1)[0]
            assert active_label in active_link, page_path


def test_adopter_sidebar_is_not_added_to_shelter_hub(tmp_path):
    app = make_app(tmp_path)
    add_user(app, "Shelter Layout User", "Pet Shelter", {"shelter_name": "North Paw Shelter"})

    with app.test_client() as client:
        login_as(client, "Shelter Layout User", "Pet Shelter")
        response = client.get("/shelter-dashboard")
        html = response.get_data(as_text=True)
        assert response.status_code == 200
        assert "adopter-hub-sidebar" not in html
        assert "adopter-dashboard-bg.png" not in html
        assert 'class="shelter-hub-nav__link' in html