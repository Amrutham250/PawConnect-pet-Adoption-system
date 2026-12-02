from main import create_app
from routes import auth
from routes.auth import initialize_database


def test_name_phone_otp_login_verifies_code_without_console_secrets(tmp_path, monkeypatch, capsys):
    app = create_app()
    app.config.update(TESTING=True)
    app.instance_path = str(tmp_path / "instance")
    with app.app_context():
        initialize_database()
    phone = "555-0109"
    otp = "482731"
    monkeypatch.setattr(auth, "generate_otp", lambda: otp)

    with app.test_client() as client:
        response = client.post("/login", data={"name": "New Adopter", "phone": phone})

        assert response.status_code == 302
        assert response.headers["Location"].endswith("/verify-otp")
        with client.session_transaction() as session:
            assert session["login_otp"] == otp
            assert session["login_phone"] == phone

        output = capsys.readouterr()
        assert otp not in output.out
        assert phone not in output.out
        assert otp not in output.err
        assert phone not in output.err
        assert "OTP DEBUG" not in output.out + output.err

        invalid = client.post("/verify-otp", data={"otp": "000000"})
        assert invalid.status_code == 200
        assert b"Invalid OTP. Please try again." in invalid.data

        verified = client.post("/verify-otp", data={"otp": otp})
        assert verified.status_code == 302
        assert verified.headers["Location"].endswith("/role-choice")
        with client.session_transaction() as session:
            assert session["user"]["name"] == "New Adopter"
