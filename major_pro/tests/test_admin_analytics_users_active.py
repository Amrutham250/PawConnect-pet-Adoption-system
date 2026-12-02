import json

from main import create_app
from routes.auth import get_db_connection, initialize_database


def test_admin_analytics_users_active_uses_database_counts_and_filters(tmp_path):
    app = create_app()
    app.config.update(TESTING=True)
    app.instance_path = str(tmp_path / "instance")
    with app.app_context():
        initialize_database()
    users = (
        ("Avery Adopter", "Adopter", {"account_status": "active", "city": "Paw City"}),
        ("Bright Shelter", "Pet Shelter", {"account_status": "active", "shelter_type": "Rescue", "pets_housed": 12}),
        ("Dr Casey Vet", "Veterinarian", {"account_status": "active", "qualification": "BVSc", "specialization": "Surgery"}),
        ("Unclassified Adopter", "Adopter", {"city": "Unknown City"}),
        ("Inactive Adopter", "Adopter", {"account_status": "deactivated"}),
        ("Fresh Shelter", "Pet Shelter", {"account_status": "fresh_registered"}),
    )
    with app.app_context():
        conn = get_db_connection()
        for name, role, profile in users:
            conn.execute(
                "INSERT INTO users (name, normalized_name, selected_role, profile) VALUES (?, ?, ?, ?)",
                (name, name.lower(), role, json.dumps(profile)),
            )
        conn.commit()
        conn.close()

    with app.test_client() as client:
        with client.session_transaction() as session:
            session['user'] = {'name': 'Admin'}
            session['is_admin'] = True

        response = client.get('/admin/analytics/users/active')
        html = response.get_data(as_text=True)

        assert response.status_code == 200
        assert "Active Users" in html
        assert "admin-active-users-page" in html
        assert "images/admin-dashboard-bg.png" in html
        assert "Active Adopters" in html
        assert "Active Shelters" in html
        assert "Active Veterinarians" in html
        assert "Avery Adopter" in html
        assert "Unclassified Adopter" in html
        assert "Bright Shelter" in html and "Rescue" in html
        assert "Dr Casey Vet" in html and "BVSc" in html and "Surgery" in html
        assert "Inactive Adopter" not in html
        assert "Fresh Shelter" not in html
        assert "<strong>2</strong>" in html
        assert html.count("<strong>1</strong>") == 2
        assert "4 active" in html
        assert 'data-role-filter="all"' in html
        assert 'data-role-filter="adopter"' in html
        assert 'data-role-filter="shelter"' in html
        assert 'data-role-filter="veterinarian"' in html
        assert 'type="search"' in html
        assert 'Active users by role: 2 adopters, 1 shelters, 1 veterinarians' in html
        assert "conic-gradient(" in html

        fresh_page = client.get('/admin/analytics/users/fresh_registered')
        fresh_html = fresh_page.get_data(as_text=True)
        assert fresh_page.status_code == 200
        assert "FRESH REGISTERED" in fresh_html
        assert "Active Users" not in fresh_html
        assert "admin-active-users-page" not in fresh_html
