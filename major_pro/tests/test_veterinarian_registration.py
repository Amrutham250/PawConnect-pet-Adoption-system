import json
import re
from io import BytesIO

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
        conn.execute(
            "INSERT INTO users (name, normalized_name, email, phone, selected_role, profile) VALUES (?, ?, ?, ?, ?, ?)",
            (name, name.lower(), f"{name.lower().replace(' ', '.')}@example.test", "555-0100", role, json.dumps({"selected_role": role})),
        )
        conn.commit()
        conn.close()


def csrf_token(html):
    match = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert match
    return match.group(1)


def login_as(client, name, role):
    with client.session_transaction() as session:
        session["user"] = {"name": name}
        session["selected_role"] = role
        session["profile"] = {"name": name, "email": f"{name.lower().replace(' ', '.')}@example.test", "mobile": "555-0100", "selected_role": role}


def submit_step(client, step, values, direction="next"):
    page = client.get(f"/veterinarian-registration?step={step}")
    data = {
        "csrf_token": csrf_token(page.get_data(as_text=True)),
        "current_step": str(step),
        "direction": direction,
        **values,
    }
    return client.post("/veterinarian-registration", data=data)


def stored_user(app, name):
    with app.app_context():
        conn = get_db_connection()
        row = conn.execute("SELECT * FROM users WHERE normalized_name = ?", (name.lower(),)).fetchone()
        conn.close()
    return dict(row)


def test_veterinarian_create_profile_entry_redirects_to_registration_wizard(tmp_path):
    app = make_app(tmp_path)
    veterinarian_name = "Dr Step Vet"
    add_user(app, veterinarian_name, "Veterinarian")

    with app.test_client() as client:
        login_as(client, veterinarian_name, "Veterinarian")
        response = client.get("/create-profile")
        assert response.status_code == 302
        assert response.location.endswith("/veterinarian-registration?step=1")
        response = client.post("/create-profile", data={"name": veterinarian_name})
        assert response.status_code == 302
        assert response.location.endswith("/veterinarian-registration?step=1")


def test_registration_requires_valid_personal_fields_and_preserves_back_navigation(tmp_path):
    app = make_app(tmp_path)
    veterinarian_name = "Dr Navigation Vet"
    add_user(app, veterinarian_name, "Veterinarian")
    with app.app_context():
        conn = get_db_connection()
        conn.execute(
            "UPDATE users SET email = '', phone = '' WHERE normalized_name = ?",
            (veterinarian_name.lower(),),
        )
        conn.commit()
        conn.close()

    with app.test_client() as client:
        login_as(client, veterinarian_name, "Veterinarian")
        page = client.get("/veterinarian-registration?step=1")
        html = page.get_data(as_text=True)
        invalid = client.post("/veterinarian-registration", data={
            "csrf_token": csrf_token(html),
            "current_step": "1",
            "direction": "next",
            "name": "",
            "dob": "2099-01-01",
            "gender": "Invalid",
            "email": "bad-email",
            "mobile": "invalid",
            "profile_photo": (BytesIO(b"not an image"), "profile.svg"),
        })
        invalid_html = invalid.get_data(as_text=True)
        assert invalid.status_code == 200
        assert "Full name is required" in invalid_html
        assert "valid gender" in invalid_html
        assert "date of birth" in invalid_html
        assert "valid email address" in invalid_html
        assert "Choose a permitted JPG, JPEG, PNG, or PDF file." in invalid_html

        first_step = client.get("/veterinarian-registration?step=1")
        response = client.post("/veterinarian-registration", data={
            "csrf_token": csrf_token(first_step.get_data(as_text=True)),
            "current_step": "1",
            "direction": "next",
            "name": veterinarian_name,
            "dob": "1987-04-11",
            "gender": "Female",
            "email": "dr.navigation.vet@example.test",
            "mobile": "555-0100",
            "password": "secure-vet-password",
            "confirm_password": "secure-vet-password",
        })
        assert response.status_code == 302
        professional_page = client.get(response.location)
        response = client.post("/veterinarian-registration", data={
            "csrf_token": csrf_token(professional_page.get_data(as_text=True)),
            "current_step": "2",
            "direction": "back",
            "qualification": "BVSc",
            "specialization": "Surgery",
            "years_experience": "4",
        })
        assert response.status_code == 302
        personal_page = client.get(response.location)
        assert 'value="Dr Navigation Vet"' in personal_page.get_data(as_text=True)
        professional_page = client.get("/veterinarian-registration?step=2")
        professional_html = professional_page.get_data(as_text=True)
        assert 'value="BVSc" selected' in professional_html
        assert 'value="Surgery" selected' in professional_html
        assert 'value="4"' in professional_html


def test_adopter_still_reaches_adoption_information_after_address_step(tmp_path):
    app = make_app(tmp_path)
    adopter_name = "Step Adopter"
    add_user(app, adopter_name, "Adopter")
    with app.test_client() as client:
        login_as(client, adopter_name, "Adopter")
        response = client.post(
            "/address-details",
            data={"address": "1 Pet Lane", "city": "Pet City", "state": "State", "pin_code": "12345"},
        )
        assert response.status_code == 302
        assert response.location.endswith("/adoption-info")
        assert client.get("/adoption-info").status_code == 200


def test_five_step_registration_persists_choices_uploads_and_pending_review(tmp_path):
    app = make_app(tmp_path)
    veterinarian_name = "Dr Wizard Vet"
    add_user(app, veterinarian_name, "Veterinarian")

    with app.test_client() as client:
        login_as(client, veterinarian_name, "Veterinarian")
        first_page = client.get("/veterinarian-registration?step=1")
        first_html = first_page.get_data(as_text=True)
        assert "Step 1 of 5" in first_html
        assert "Personal Information" in first_html
        response = client.post("/veterinarian-registration", data={
            "csrf_token": csrf_token(first_html),
            "current_step": "1",
            "direction": "next",
            "name": veterinarian_name,
            "dob": "1987-04-11",
            "gender": "Female",
            "email": "dr.wizard.vet@example.test",
            "mobile": "555-0100",
            "password": "secure-vet-password",
            "confirm_password": "secure-vet-password",
            "profile_photo": (BytesIO(b"\x89PNG\r\n\x1a\nphoto"), "../../profile.png"),
        })
        assert response.status_code == 302
        second_page = client.get(response.location)
        second_html = second_page.get_data(as_text=True)
        assert "Step 2 of 5" in second_html
        assert "Professional Details" in second_html

        bad_certificate = client.post("/veterinarian-registration", data={
            "csrf_token": csrf_token(second_html),
            "current_step": "2",
            "direction": "next",
            "qualification": "Other",
            "qualification_other": "DVM",
            "specialization": "Other",
            "specialization_other": "Animal nutrition",
            "years_experience": "6",
            "graduation_year": "2018",
            "professional_designation": "Veterinary Surgeon",
            "council_registration_number": "WV-REG-0091",
            "issuing_council": "Western Veterinary Council",
            "declaration_accuracy": "on",
            "registration_certificate": (BytesIO(b"not a PDF"), "certificate.pdf"),
        })
        assert bad_certificate.status_code == 200
        assert "content does not match its extension" in bad_certificate.get_data(as_text=True)

        second_html = bad_certificate.get_data(as_text=True)
        response = client.post("/veterinarian-registration", data={
            "csrf_token": csrf_token(second_html),
            "current_step": "2",
            "direction": "next",
            "qualification": "Other",
            "qualification_other": "DVM",
            "specialization": "Other",
            "specialization_other": "Animal nutrition",
            "years_experience": "6",
            "graduation_year": "2018",
            "professional_designation": "Veterinary Surgeon",
            "council_registration_number": "WV-REG-0091",
            "issuing_council": "Western Veterinary Council",
            "declaration_accuracy": "on",
            "registration_certificate": (BytesIO(b"%PDF-1.7\ncertificate"), "../../registration.pdf"),
            "verification_status": "Verified",
        })
        assert response.status_code == 302

        third_page = client.get(response.location)
        third_html = third_page.get_data(as_text=True)
        assert "Step 3 of 5" in third_html
        assert "Clinic and Address Details" in third_html
        response = client.post("/veterinarian-registration", data={
            "csrf_token": csrf_token(third_html),
            "current_step": "3",
            "direction": "next",
            "practice_type": "Visiting Veterinarian",
            "clinic_name": "",
            "clinic_phone": "",
            "clinic_address": "",
            "clinic_city": "",
            "clinic_state": "",
            "clinic_postal_code": "",
            "address": "12 Vet Lane",
            "city": "Paw City",
            "state": "West State",
            "pin_code": "12345",
        })
        assert response.status_code == 302

        fourth_page = client.get(response.location)
        fourth_html = fourth_page.get_data(as_text=True)
        assert "Step 4 of 5" in fourth_html
        assert "Services and Availability" in fourth_html
        assert "Animals treated" in fourth_html
        assert 'name="animals_treated" value="dog"' in fourth_html
        invalid_fee = client.post("/veterinarian-registration", data={
            "csrf_token": csrf_token(fourth_html),
            "current_step": "4",
            "direction": "next",
            "services": ["General Consultation"],
            "animals_treated": ["dog"],
            "working_days": ["Monday"],
            "availability_start": "09:00",
            "availability_end": "17:00",
            "consultation_modes": ["In-clinic"],
            "consultation_fee": "-1",
        })
        assert invalid_fee.status_code == 200
        assert "Consultation fee must be a non-negative number." in invalid_fee.get_data(as_text=True)
        invalid_animals = client.post("/veterinarian-registration", data={
            "csrf_token": csrf_token(fourth_html),
            "current_step": "4",
            "direction": "next",
            "services": ["General Consultation"],
            "animals_treated": ["unlisted-animal"],
            "working_days": ["Monday"],
            "availability_start": "09:00",
            "availability_end": "17:00",
            "consultation_modes": ["In-clinic"],
            "consultation_fee": "0",
        })
        assert invalid_animals.status_code == 200
        assert "Select only supported animal types." in invalid_animals.get_data(as_text=True)
        response = client.post("/veterinarian-registration", data={
            "csrf_token": csrf_token(fourth_html),
            "current_step": "4",
            "direction": "next",
            "services": ["General Consultation", "Other"],
            "service_other": "Animal nutrition",
            "animals_treated": ["dog"],
            "working_days": ["Monday", "Wednesday"],
            "availability_start": "09:00",
            "availability_end": "17:00",
            "consultation_modes": ["In-clinic", "Online Consultation"],
            "consultation_fee": "75.50",
            "availability_note": "By appointment",
        })
        assert response.status_code == 302

        review_page = client.get(response.location)
        review_html = review_page.get_data(as_text=True)
        assert "Step 5 of 5" in review_html
        assert "Review and Submit" in review_html
        assert "profile.png" in review_html
        assert "registration.pdf" in review_html
        assert "DVM" in review_html
        assert "Animal nutrition" in review_html
        response = client.post("/veterinarian-registration", data={
            "csrf_token": csrf_token(review_html),
            "current_step": "5",
            "direction": "submit",
            "confirm_accuracy": "on",
            "verification_status": "Verified",
        })
        assert response.status_code == 302
        assert response.location.endswith("/veterinarian-dashboard")

        saved = json.loads(stored_user(app, veterinarian_name)["profile"])
        registration = saved["veterinarian_registration"]
        assert registration["verification_status"] == "Pending"
        assert registration["qualification_other"] == "DVM"
        assert registration["specialization_other"] == "Animal nutrition"
        assert registration["services"] == ["General Consultation", "Other"]
        assert registration["animals_treated"] == ["dog"]
        assert registration["consultation_modes"] == ["In-clinic", "Online Consultation"]
        assert registration["clinic_name"] == ""
        assert registration["files"]["profile_photo"]["filename"] == "profile.png"
        assert registration["files"]["registration_certificate"]["filename"] == "registration.pdf"

        pending_profile = client.get("/veterinarian-hub/my-profile?edit=1")
        assert pending_profile.status_code == 302
        assert pending_profile.headers["Location"].endswith("/registration-status")
        pending_post = client.post("/veterinarian-hub/my-profile", data={
            "name": veterinarian_name,
            "address": "Unauthorized Update",
        })
        assert pending_post.status_code == 302
        assert pending_post.headers["Location"].endswith("/registration-status")
        unchanged = json.loads(stored_user(app, veterinarian_name)["profile"])
        assert unchanged["veterinarian_registration"]["verification_status"] == "Pending"
        assert unchanged["veterinarian_registration"]["animals_treated"] == ["dog"]
        assert unchanged["address"] == "12 Vet Lane"

    with app.test_client() as reviewer:
        with reviewer.session_transaction() as session:
            session["user"] = {"name": "Project Admin"}
            session["is_admin"] = True
        admin_page = reviewer.get("/admin/veterinarians")
        admin_html = admin_page.get_data(as_text=True)
        assert admin_html.count("Dr Wizard Vet") == 1
        response = reviewer.post("/admin/veterinarians", data={
            "csrf_token": csrf_token(admin_html),
            "veterinarian_id": stored_user(app, veterinarian_name)["id"],
            "verification_status": "Verified",
        })
        assert response.status_code == 302
        reviewed = json.loads(stored_user(app, veterinarian_name)["profile"])
        assert reviewed["veterinarian_registration"]["verification_status"] == "Verified"

    with app.test_client() as returning_vet:
        login_response = returning_vet.post("/password-login", data={
            "name": veterinarian_name,
            "password": "secure-vet-password",
        })
        assert login_response.status_code == 302
        profile_response = returning_vet.get("/veterinarian-hub/my-profile")
        profile_html = profile_response.get_data(as_text=True)
        assert profile_response.status_code == 200
        assert "12 Vet Lane" in profile_html
        assert "Animal nutrition" in profile_html
        assert "Verified" in profile_html
        own_certificate = returning_vet.get("/veterinarian-hub/my-profile/document/registration_certificate")
        assert own_certificate.status_code == 200
        assert own_certificate.data.startswith(b"%PDF-")

    with app.test_client() as verified_vet:
        login_as(verified_vet, veterinarian_name, "Veterinarian")
        locked_page = verified_vet.get("/veterinarian-registration?step=2&edit=1")
        locked_html = locked_page.get_data(as_text=True)
        assert 'name="council_registration_number"' in locked_html
        assert 'name="council_registration_number" maxlength="100" value="WV-REG-0091" readonly' in locked_html
        assert 'name="registration_certificate"' not in locked_html
        rejected_edit = verified_vet.post("/veterinarian-registration", data={
            "csrf_token": csrf_token(locked_html),
            "current_step": "2",
            "direction": "next",
            "qualification": "Other",
            "qualification_other": "DVM",
            "specialization": "Other",
            "specialization_other": "Animal nutrition",
            "years_experience": "6",
            "graduation_year": "2018",
            "professional_designation": "Veterinary Surgeon",
            "council_registration_number": "TAMPERED-REGISTRATION",
            "issuing_council": "Western Veterinary Council",
            "declaration_accuracy": "on",
            "registration_certificate": (BytesIO(b"%PDF-1.7\nreplacement"), "replacement.pdf"),
        })
        rejected_html = rejected_edit.get_data(as_text=True)
        assert rejected_edit.status_code == 200
        assert "Verified professional credentials cannot be changed here." in rejected_html
        assert "The verified registration certificate cannot be replaced here." in rejected_html
        unchanged = json.loads(stored_user(app, veterinarian_name)["profile"])["veterinarian_registration"]
        assert unchanged["verification_status"] == "Verified"
        assert unchanged["council_registration_number"] == "WV-REG-0091"
        assert unchanged["files"]["registration_certificate"]["filename"] == "registration.pdf"

    with app.test_client() as other_vet:
        add_user(app, "Dr Separate Vet", "Veterinarian")
        login_as(other_vet, "Dr Separate Vet", "Veterinarian")
        assert other_vet.get("/veterinarian-hub/my-profile/document/registration_certificate").status_code == 404