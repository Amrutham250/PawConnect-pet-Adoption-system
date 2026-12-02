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
            "INSERT INTO users (name, normalized_name, email, phone, selected_role, profile) VALUES (?, ?, ?, ?, ?, ?)",
            (name, name.strip().lower(), f"{name.lower().replace(' ', '.')}@example.test", "555-0100", role, json.dumps(profile or {"selected_role": role})),
        )
        conn.commit()
        conn.close()


def login_as(client, name, role):
    with client.session_transaction() as session:
        session["user"] = {"name": name}
        session["selected_role"] = role
        session["profile"] = {"selected_role": role}


def test_authenticated_veterinarian_sees_hub_and_real_account_name(tmp_path):
    app = make_app(tmp_path)
    veterinarian_name = "Dr Real Hub Name"
    add_user(app, veterinarian_name, "Veterinarian")

    with app.test_client() as client:
        login_as(client, veterinarian_name, "Veterinarian")
        response = client.get("/veterinarian-dashboard")
        html = response.get_data(as_text=True)
        assert response.status_code == 200
        assert "VETERINARIAN HUB" in html
        assert "Welcome to Veterinarian Hub" in html
        assert "Manage appointments and maintain pet health records in one place." in html
        assert veterinarian_name in html
        assert "Manage your appointments" in html
        assert "authorized to care for" in html
        assert "images/veterinarian-background.png" in html
        assert html.count('class="veterinarian-hub-nav__link') == 6
        assert html.count('class="veterinarian-hub-nav__link is-active"') == 1
        assert 'class="veterinarian-hub-nav__link is-active" aria-current="page"' in html

        labels = (
            "Dashboard",
            "Appointments",
            "Pet Medical Records",
            "Vaccination Records",
            "Notifications",
            "My Profile",
        )
        positions = [html.index(f">{label}</span>") for label in labels]
        assert positions == sorted(positions)


def test_veterinarian_sidebar_destinations_resolve_and_mark_active_page(tmp_path):
    app = make_app(tmp_path)
    veterinarian_name = "Dr Sidebar Vet"
    add_user(app, veterinarian_name, "Veterinarian")
    destinations = (
        ("/veterinarian-dashboard", "Dashboard"),
        ("/veterinarian/appointments", "Appointments"),
        ("/veterinarian-hub/medical-records", "Pet Medical Records"),
        ("/veterinarian-hub/vaccination-records", "Vaccination Records"),
        ("/veterinarian/notifications", "Notifications"),
        ("/veterinarian-hub/my-profile", "My Profile"),
    )
    with app.test_client() as client:
        login_as(client, veterinarian_name, "Veterinarian")
        for path, active_label in destinations:
            response = client.get(path)
            html = response.get_data(as_text=True)
            assert response.status_code == 200, path
            assert "veterinarian-hub-main" in html
            assert "images/veterinarian-background.png" in html
            assert f'href="{path}"' in html, path
            active_link = html.split('class="veterinarian-hub-nav__link is-active"', 1)[1].split("</a>", 1)[0]
            assert active_label in active_link, path
            if path == "/veterinarian-hub/medical-records":
                assert "Pet Medical Records" in html
                assert "No pets with appointments assigned to you are available for medical records." in html
            elif path == "/veterinarian-hub/vaccination-records":
                assert "Vaccination Records" in html
                assert "No pets with appointments assigned to you are available for vaccination records." in html
            elif path == "/veterinarian/notifications":
                assert "Stay updated on appointments and pet healthcare activities." in html
                assert "You're all caught up! No notifications yet." in html
            elif path == "/veterinarian-hub/my-profile":
                assert "View and update your professional information." in html
                assert "Edit Profile" in html
            elif path not in {"/veterinarian-dashboard", "/veterinarian/appointments"}:
                assert "This section is not implemented yet." in html
                assert "functionality will be added in a later project step" in html
            image = client.get("/static/images/veterinarian-background.png")
            assert image.status_code == 200
            assert image.mimetype == "image/png"


def test_only_veterinarian_accounts_can_access_veterinarian_hub_pages(tmp_path):
    app = make_app(tmp_path)
    add_user(app, "Adopter Account", "Adopter")
    add_user(app, "Shelter Account", "Pet Shelter", {"selected_role": "Pet Shelter", "shelter_name": "Shelter Account"})
    add_user(app, "Administrator Account", "Adopter")

    with app.test_client() as client:
        assert client.get("/veterinarian-dashboard").status_code == 302
        assert client.get("/veterinarian-hub/medical-records").status_code == 302
        assert client.get("/veterinarian/appointments").status_code == 302

        for name, role in (("Adopter Account", "Adopter"), ("Shelter Account", "Pet Shelter"), ("Administrator Account", "Admin")):
            login_as(client, name, role)
            assert client.get("/veterinarian-dashboard").status_code == 403
            assert client.get("/veterinarian-hub/medical-records").status_code == 403
            assert client.get("/veterinarian/appointments").status_code == 403

        add_user(app, "Adopter Background Account", "Adopter")
        login_as(client, "Adopter Background Account", "Adopter")
        adopter_page = client.get("/my-pet-hub").get_data(as_text=True)
        assert "veterinarian-background.png" not in adopter_page

        with client.session_transaction() as session:
            session["user"] = {"name": "Administrator Account"}
            session["is_admin"] = True
        assert client.get("/veterinarian-dashboard").status_code == 403
