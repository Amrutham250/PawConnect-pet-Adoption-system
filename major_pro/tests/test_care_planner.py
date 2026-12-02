import re
from datetime import datetime, timedelta

from main import create_app
from routes.auth import get_db_connection, initialize_database


def make_app(tmp_path):
    app = create_app()
    app.config.update(TESTING=True)
    app.instance_path = str(tmp_path / "instance")
    with app.app_context():
        initialize_database()
    return app


def add_user(app, name, role):
    with app.app_context():
        conn = get_db_connection()
        cursor = conn.execute(
            "INSERT INTO users (name, normalized_name, email, selected_role, profile) VALUES (?, ?, ?, ?, '{}')",
            (name, name.lower(), f"{name.lower().replace(' ', '.')}@example.test", role),
        )
        user_id = cursor.lastrowid
        conn.commit()
        conn.close()
    return user_id


def add_pet(app, shelter_id, name):
    with app.app_context():
        conn = get_db_connection()
        cursor = conn.execute(
            "INSERT INTO pets (shelter_id, name, pet_type, description, image_path, status) VALUES (?, ?, 'dog', 'Friendly dog', ?, 'Adopted')",
            (shelter_id, name, f"uploads/{name.lower()}.jpg"),
        )
        pet_id = cursor.lastrowid
        conn.commit()
        conn.close()
    return pet_id


def complete_adoption(app, adopter_id, pet_id):
    with app.app_context():
        conn = get_db_connection()
        conn.execute(
            "INSERT INTO adoption_requests (adopter_id, pet_id, status) VALUES (?, ?, 'Completed')",
            (adopter_id, pet_id),
        )
        conn.commit()
        conn.close()


def login_as(client, name, role="Adopter"):
    with client.session_transaction() as session:
        session["user"] = {"name": name}
        session["selected_role"] = role
        session["profile"] = {"selected_role": role}


def token_from(html):
    match = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert match
    return match.group(1)


def task_rows(app):
    with app.app_context():
        conn = get_db_connection()
        rows = conn.execute("SELECT * FROM care_tasks ORDER BY id").fetchall()
        conn.close()
    return [dict(row) for row in rows]


def task_data(token, pet_id, **overrides):
    values = {
        "csrf_token": token,
        "pet_id": str(pet_id),
        "title": "Evening walk",
        "category": "Exercise/Walk",
        "task_date": (datetime.now() + timedelta(days=2)).strftime("%Y-%m-%d"),
        "task_time": "18:30",
        "notes": "Bring the blue lead.",
    }
    values.update(overrides)
    return values


def setup_adopter_and_pet(app, adopter_name="Planner Adopter"):
    shelter_id = add_user(app, "Planner Shelter", "Pet Shelter")
    adopter_id = add_user(app, adopter_name, "Adopter")
    pet_id = add_pet(app, shelter_id, "Milo")
    complete_adoption(app, adopter_id, pet_id)
    return adopter_id, pet_id


def test_care_planner_empty_state_and_authentication(tmp_path):
    app = make_app(tmp_path)
    add_user(app, "Empty Planner Adopter", "Adopter")
    with app.test_client() as client:
        assert client.get("/care-planner").status_code == 302
        login_as(client, "Empty Planner Adopter")
        response = client.get("/care-planner")
        html = response.get_data(as_text=True)
        assert response.status_code == 200
        assert "Care Planner" in html
        assert "Organize your pet's daily care activities and reminders." in html
        assert "No eligible pets yet." in html
        assert 'class="adopter-hub-nav__link is-active"' in html
        assert "Add Care Task" in html


def test_create_task_persists_and_renders_under_upcoming(tmp_path):
    app = make_app(tmp_path)
    adopter_id, pet_id = setup_adopter_and_pet(app)
    with app.test_client() as client:
        login_as(client, "Planner Adopter")
        page = client.get("/care-planner?add=1")
        response = client.post("/care-planner", data=task_data(token_from(page.get_data(as_text=True)), pet_id))
        assert response.status_code == 302
        html = client.get("/care-planner").get_data(as_text=True)
        assert "Evening walk" in html
        assert "Milo" in html
        assert "Bring the blue lead." in html
        assert "Upcoming" in html

    rows = task_rows(app)
    assert len(rows) == 1
    assert rows[0]["adopter_id"] == adopter_id
    assert rows[0]["pet_id"] == pet_id
    assert rows[0]["status"] == "Pending"

    restarted_app = make_app(tmp_path)
    with restarted_app.test_client() as client:
        login_as(client, "Planner Adopter")
        assert "Evening walk" in client.get("/care-planner").get_data(as_text=True)


def test_task_validation_rejects_invalid_fields_and_unowned_pet(tmp_path):
    app = make_app(tmp_path)
    _, pet_id = setup_adopter_and_pet(app, "Validation Planner Adopter")
    shelter_id = add_user(app, "Other Planner Shelter", "Pet Shelter")
    other_adopter_id = add_user(app, "Other Planner Adopter", "Adopter")
    other_pet_id = add_pet(app, shelter_id, "Other Pet")
    complete_adoption(app, other_adopter_id, other_pet_id)
    with app.test_client() as client:
        login_as(client, "Validation Planner Adopter")
        page = client.get("/care-planner?add=1")
        token = token_from(page.get_data(as_text=True))
        cases = (
            (task_data(token, pet_id, title=""), "Enter a task title"),
            (task_data(token, pet_id, category="Invalid"), "Select a valid care task category"),
            (task_data(token, pet_id, task_date="not-a-date"), "Enter a valid date and time"),
            (task_data(token, other_pet_id), "not available in your completed adoptions"),
        )
        for data, message in cases:
            response = client.post("/care-planner", data=data)
            assert response.status_code == 200
            assert message in response.get_data(as_text=True)
    assert task_rows(app) == []


def test_edit_complete_and_delete_task(tmp_path):
    app = make_app(tmp_path)
    _, pet_id = setup_adopter_and_pet(app, "Lifecycle Planner Adopter")
    with app.test_client() as client:
        login_as(client, "Lifecycle Planner Adopter")
        page = client.get("/care-planner?add=1")
        token = token_from(page.get_data(as_text=True))
        assert client.post("/care-planner", data=task_data(token, pet_id)).status_code == 302
        task_id = task_rows(app)[0]["id"]
        edit_page = client.get(f"/care-planner?edit={task_id}")
        assert "Edit Care Task" in edit_page.get_data(as_text=True)
        updated = task_data(token_from(edit_page.get_data(as_text=True)), pet_id, title="Dinner", category="Feeding", task_id=str(task_id))
        assert client.post("/care-planner", data=updated).status_code == 302
        assert task_rows(app)[0]["title"] == "Dinner"
        list_html = client.get("/care-planner").get_data(as_text=True)
        token = token_from(list_html)
        assert client.post(f"/care-planner/{task_id}/complete", data={"csrf_token": token}).status_code == 302
        assert task_rows(app)[0]["status"] == "Completed"
        completed_html = client.get("/care-planner").get_data(as_text=True)
        assert "Completed" in completed_html
        assert client.post(f"/care-planner/{task_id}/delete", data={"csrf_token": token_from(completed_html)}).status_code == 302
    assert task_rows(app) == []


def test_other_adopter_cannot_view_edit_complete_or_delete_task(tmp_path):
    app = make_app(tmp_path)
    shelter_id = add_user(app, "Ownership Planner Shelter", "Pet Shelter")
    owner_id = add_user(app, "Task Owner", "Adopter")
    stranger_name = "Task Stranger"
    stranger_id = add_user(app, stranger_name, "Adopter")
    pet_id = add_pet(app, shelter_id, "Owner Pet")
    complete_adoption(app, owner_id, pet_id)
    with app.app_context():
        conn = get_db_connection()
        cursor = conn.execute(
            "INSERT INTO care_tasks (adopter_id, pet_id, title, category, task_date, task_time) VALUES (?, ?, 'Private task', 'Feeding', ?, '08:00')",
            (owner_id, pet_id, datetime.now().date().isoformat()),
        )
        task_id = cursor.lastrowid
        conn.commit()
        conn.close()
    with app.test_client() as client:
        login_as(client, stranger_name)
        assert "Private task" not in client.get("/care-planner").get_data(as_text=True)
        assert client.get(f"/care-planner?edit={task_id}").status_code == 404
        assert client.get("/care-planner").status_code == 200
        with client.session_transaction() as session:
            csrf = session["_csrf_token"]
        assert client.post("/care-planner", data=task_data(csrf, pet_id, task_id=str(task_id))).status_code == 404
        assert client.post(f"/care-planner/{task_id}/complete", data={"csrf_token": csrf}).status_code == 404
        assert client.post(f"/care-planner/{task_id}/delete", data={"csrf_token": csrf}).status_code == 404
    assert task_rows(app)[0]["title"] == "Private task"