from main import create_app


def test_admin_geography_routes_are_removed():
    app = create_app()
    with app.test_client() as client:
        with client.session_transaction() as session:
            session['user'] = {'name': 'Admin'}
            session['is_admin'] = True

        assert client.get('/admin/analytics/geography').status_code == 404
        assert client.get('/admin/analytics/geography/adopter').status_code == 404

        admin_pages = (
            '/admin-dashboard',
            '/admin/adopters',
            '/admin/shelters',
            '/admin/veterinarians',
            '/admin/analytics/users',
        )
        for path in admin_pages:
            response = client.get(path)
            assert response.status_code == 200
            assert b'Geography' not in response.data
