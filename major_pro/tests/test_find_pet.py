import pytest

from main import create_app
from routes.auth import get_stored_user, initialize_database


PET_TYPES = ("dog", "cat", "fish", "turtle")


@pytest.mark.parametrize("pet_type", PET_TYPES)
def test_find_pet_does_not_display_category_photo_previews(pet_type, tmp_path):
    app = create_app()
    app.instance_path = str(tmp_path / "instance")
    with app.app_context():
        initialize_database()
    with app.test_client() as client:
        with client.session_transaction() as session:
            session["user"] = {"name": "Photo Test Adopter"}
            session["profile"] = {"adoption_preferences": {"pet_type": pet_type}}

        response = client.get("/find-pet")

        assert response.status_code == 200
        html = response.get_data(as_text=True)
        assert f"Registered {pet_type.capitalize()} Listings" in html
        assert f"{pet_type.capitalize()} Photos" not in html
        assert "pet-photo-card" not in html
        assert "/static/images/pets/" not in html
        assert 'class="btn btn-primary w-100" disabled' not in html
        assert "No pets are currently available for adoption. Please check back later." in html


@pytest.mark.parametrize("pet_type", PET_TYPES)
def test_new_adopter_can_select_a_pet_type(pet_type, tmp_path):
    app = create_app()
    app.instance_path = str(tmp_path / "instance")
    with app.app_context():
        initialize_database()
    with app.test_client() as client:
        with client.session_transaction() as session:
            session["user"] = {"name": "New Adopter"}
            session["profile"] = {}

        chooser_response = client.get("/find-pet")
        assert chooser_response.status_code == 200
        chooser_html = chooser_response.get_data(as_text=True)
        assert 'name="pet_type"' in chooser_html
        assert "No pets are currently available for adoption. Please check back later." in chooser_html

        response = client.get(f"/find-pet?pet_type={pet_type}")
        assert response.status_code == 200
        assert f"Selected: {pet_type.capitalize()}" in response.get_data(as_text=True)
        assert "/static/images/pets/" not in response.get_data(as_text=True)


def test_dashboard_preference_change_is_persisted_and_used_by_find_pet(tmp_path):
    app = create_app()
    app.instance_path = str(tmp_path)
    with app.app_context():
        initialize_database()

    with app.test_client() as client:
        with client.session_transaction() as session:
            session["user"] = {"name": "Preference Test Adopter"}
            session["profile"] = {"adoption_preferences": {"pet_type": "dog"}}

        response = client.post("/adopter-dashboard", data={"pet_type": "turtle"})
        assert response.status_code == 302

        with app.app_context():
            stored_user = get_stored_user("Preference Test Adopter")
        assert stored_user["profile"]["adoption_preferences"]["pet_type"] == "turtle"

        find_response = client.get("/find-pet")
        assert find_response.status_code == 200
        assert b"Selected: Turtle" in find_response.data
        assert b"/static/images/pets/" not in find_response.data
        assert b"/static/images/pets/dog/" not in find_response.data


def test_missing_category_photos_do_not_render_broken_images(tmp_path):
    app = create_app()
    app.instance_path = str(tmp_path / "instance")
    with app.app_context():
        initialize_database()
    app.static_folder = str(tmp_path / "static")

    with app.test_client() as client:
        with client.session_transaction() as session:
            session["user"] = {"name": "Missing Photo Adopter"}
            session["profile"] = {"adoption_preferences": {"pet_type": "cat"}}

        response = client.get("/find-pet")

    assert response.status_code == 200
    assert b"No pets are currently available for adoption. Please check back later." in response.data
    assert b'src="/static/images/pets/' not in response.data
