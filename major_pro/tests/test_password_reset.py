import json
import time

import pytest
from werkzeug.security import check_password_hash, generate_password_hash

from main import create_app
from routes import auth
from routes.auth import get_db_connection, initialize_database


def make_app(tmp_path):
    app = create_app()
    app.config.update(TESTING=True, PASSWORD_RESET_PEPPER="test-password-reset-pepper")
    app.instance_path = str(tmp_path / "instance")
    with app.app_context():
        initialize_database()
    return app


def add_user(app, *, role="Adopter", email="adopter@example.test", phone="5550109"):
    profile = {
        "name": "Recovery User",
        "email": email,
        "mobile": phone,
        "selected_role": role,
        "verification_status": "Pending",
    }
    with app.app_context():
        conn = get_db_connection()
        cursor = conn.execute(
            """
            INSERT INTO users
                (name, normalized_name, phone, email, password_hash, selected_role, profile)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "Recovery User",
                "recovery user",
                phone,
                email,
                generate_password_hash("old-password"),
                role,
                json.dumps(profile),
            ),
        )
        conn.commit()
        user_id = cursor.lastrowid
        conn.close()
    return user_id


def csrf_token(app_client):
    with app_client.session_transaction() as session:
        return session["_csrf_token"]


def request_otp(client, method="email", contact="adopter@example.test"):
    client.get("/forgot-password")
    return client.post(
        "/forgot-password",
        data={
            "csrf_token": csrf_token(client),
            "method": method,
            "contact": contact,
        },
        follow_redirects=False,
    )


def post_otp(client, otp):
    client.get("/verify-password-reset-otp")
    return client.post(
        "/verify-password-reset-otp",
        data={"csrf_token": csrf_token(client), "otp": otp},
        follow_redirects=False,
    )


def post_password(client, password, confirmation):
    client.get("/reset-password")
    return client.post(
        "/reset-password",
        data={
            "csrf_token": csrf_token(client),
            "password": password,
            "confirm_password": confirmation,
        },
        follow_redirects=False,
    )


@pytest.fixture
def delivery(monkeypatch):
    sent = []
    monkeypatch.setattr(auth, "is_password_reset_delivery_configured", lambda _: True)
    monkeypatch.setattr(
        auth,
        "send_password_reset_otp",
        lambda method, destination, otp: sent.append((method, destination, otp)),
    )
    return sent


def test_forgot_password_link_and_page(tmp_path):
    app = make_app(tmp_path)
    with app.test_client() as client:
        login_page = client.get("/password-login")
        assert b"Forgot Password?" in login_page.data
        forgot_page = client.get("/forgot-password")
        assert forgot_page.status_code == 200
        assert b"Choose how you would like to receive your OTP" in forgot_page.data
        assert b"Receive OTP through Email" in forgot_page.data
        assert b"Receive OTP through Mobile Number" in forgot_page.data


@pytest.mark.parametrize(
    ("method", "contact", "role"),
    [
        ("email", "ADOPTER@example.test", "Adopter"),
        ("phone", "555-0109", "Pet Shelter"),
    ],
)
def test_registered_contact_can_request_otp_without_exposing_code(
    tmp_path, delivery, method, contact, role
):
    app = make_app(tmp_path)
    add_user(app, role=role)
    with app.test_client() as client:
        response = request_otp(client, method, contact)
        assert response.status_code == 302
        assert response.headers["Location"].endswith("/verify-password-reset-otp")
        assert len(delivery) == 1
        assert delivery[0][0] == method
        assert delivery[0][2] not in response.data.decode()
        with client.session_transaction() as session:
            assert session["password_reset_id"]
            assert delivery[0][2] not in repr(dict(session))
        verification_page = client.get(response.headers["Location"])
        assert verification_page.status_code == 200
        assert delivery[0][2].encode() not in verification_page.data


def test_profile_only_email_can_request_recovery(tmp_path, delivery):
    app = make_app(tmp_path)
    add_user(app)
    with app.app_context():
        conn = get_db_connection()
        conn.execute("UPDATE users SET email = '' WHERE normalized_name = 'recovery user'")
        conn.commit()
        conn.close()

    with app.test_client() as client:
        response = request_otp(client)
        assert response.status_code == 302
        assert delivery[0][1] == "adopter@example.test"


def test_unregistered_contact_gets_generic_response_without_sending(tmp_path, delivery):
    app = make_app(tmp_path)
    with app.test_client() as client:
        response = request_otp(client, "email", "unknown@example.test")
        assert response.status_code == 302
        assert response.headers["Location"].endswith("/verify-password-reset-otp")
        assert not delivery
        page = client.get(response.headers["Location"])
        assert page.status_code == 200
        assert b"If the details match an account" in page.data


def test_recovery_requires_configured_provider(tmp_path, monkeypatch):
    app = make_app(tmp_path)
    add_user(app)
    monkeypatch.setattr(auth, "is_password_reset_delivery_configured", lambda _: False)
    with app.test_client() as client:
        response = request_otp(client)
        assert response.status_code == 200
        assert b"delivery is not configured" in response.data
        with client.session_transaction() as session:
            assert "password_reset_id" not in session


def test_console_otp_is_shown_only_for_registered_account_in_development(
    tmp_path, monkeypatch, capsys
):
    app = make_app(tmp_path)
    app.debug = True
    add_user(app)
    for key in ("PAWCONNECT_ENV", "PAWCONNECT_DEV_OTP_CONSOLE", "FLASK_ENV"):
        monkeypatch.delenv(key, raising=False)
    for key in (
        "PAWCONNECT_SMTP_HOST",
        "PAWCONNECT_SMTP_FROM",
        "PAWCONNECT_SMTP_USERNAME",
        "PAWCONNECT_SMTP_PASSWORD",
        "PAWCONNECT_TWILIO_ACCOUNT_SID",
        "PAWCONNECT_TWILIO_AUTH_TOKEN",
        "PAWCONNECT_TWILIO_FROM_NUMBER",
    ):
        monkeypatch.delenv(key, raising=False)

    with app.test_client() as client:
        response = request_otp(client)
        assert response.status_code == 302
        terminal_output = capsys.readouterr().out
        assert "PawConnect password-reset OTP generated for development testing." in terminal_output
        otp = terminal_output.split("OTP: ", maxsplit=1)[1].strip()
        assert len(otp) == 6 and otp.isdigit()
        assert "adopter@example.test" not in terminal_output
        assert "5550109" not in terminal_output
        assert otp.encode() not in response.data

        with app.app_context():
            conn = get_db_connection()
            stored_digest = conn.execute(
                "SELECT otp_digest FROM password_reset_otps"
            ).fetchone()["otp_digest"]
            conn.close()
        assert otp not in stored_digest

        verification_response = post_otp(client, otp)
        assert verification_response.headers["Location"].endswith("/reset-password")


def test_app_factory_captures_development_console_settings(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("PAWCONNECT_ENV", "development")
    monkeypatch.delenv("PAWCONNECT_DEV_OTP_CONSOLE", raising=False)
    app = make_app(tmp_path)
    assert app.debug is False
    assert app.config["PAWCONNECT_ENV"] == "development"
    add_user(app)

    with app.test_client() as client:
        response = request_otp(client)
        assert response.status_code == 302
        terminal_output = capsys.readouterr().out
        assert "PawConnect password-reset OTP generated for development testing." in terminal_output
        assert len(terminal_output.split("OTP: ", maxsplit=1)[1].strip()) == 6


def test_missing_provider_configuration_is_reported_without_console_delivery(
    tmp_path, monkeypatch, capsys
):
    for key in ("PAWCONNECT_ENV", "PAWCONNECT_DEV_OTP_CONSOLE", "FLASK_ENV"):
        monkeypatch.delenv(key, raising=False)
    app = make_app(tmp_path)
    add_user(app)
    for key in (
        "PAWCONNECT_SMTP_HOST",
        "PAWCONNECT_SMTP_FROM",
        "PAWCONNECT_TWILIO_ACCOUNT_SID",
        "PAWCONNECT_TWILIO_AUTH_TOKEN",
        "PAWCONNECT_TWILIO_FROM_NUMBER",
    ):
        monkeypatch.delenv(key, raising=False)

    with app.test_client() as client:
        response = request_otp(client)
        assert response.status_code == 200
        assert b"delivery is not configured" in response.data
        assert capsys.readouterr().out == ""

    with app.test_client() as client:
        response = request_otp(client, "email", "unknown@example.test")
        assert response.status_code == 200
        assert b"delivery is not configured" in response.data
        assert capsys.readouterr().out == ""


def test_production_refuses_console_otp_even_when_enabled(
    tmp_path, monkeypatch, capsys
):
    app = make_app(tmp_path)
    app.config["DEBUG"] = True
    add_user(app)
    monkeypatch.setenv("PAWCONNECT_ENV", "production")
    monkeypatch.setenv("PAWCONNECT_DEV_OTP_CONSOLE", "true")
    for key in (
        "PAWCONNECT_SMTP_HOST",
        "PAWCONNECT_SMTP_FROM",
        "PAWCONNECT_TWILIO_ACCOUNT_SID",
        "PAWCONNECT_TWILIO_AUTH_TOKEN",
        "PAWCONNECT_TWILIO_FROM_NUMBER",
    ):
        monkeypatch.delenv(key, raising=False)

    with app.test_client() as client:
        response = request_otp(client)
        assert response.status_code == 200
        assert b"delivery is not configured" in response.data
        assert capsys.readouterr().out == ""


def test_debug_console_recovery_does_not_require_pepper_or_provider(
    tmp_path, monkeypatch, capsys
):
    for key in (
        "PAWCONNECT_ENV",
        "PAWCONNECT_DEV_OTP_CONSOLE",
        "FLASK_ENV",
        "PAWCONNECT_PASSWORD_RESET_PEPPER",
        "PAWCONNECT_SMTP_HOST",
        "PAWCONNECT_SMTP_FROM",
        "PAWCONNECT_TWILIO_ACCOUNT_SID",
        "PAWCONNECT_TWILIO_AUTH_TOKEN",
        "PAWCONNECT_TWILIO_FROM_NUMBER",
    ):
        monkeypatch.delenv(key, raising=False)
    app = create_app()
    app.config.update(TESTING=True, DEBUG=True)
    app.instance_path = str(tmp_path / "instance")
    with app.app_context():
        initialize_database()
    add_user(app)

    with app.test_client() as client:
        response = request_otp(client)
        assert response.status_code == 302
        output = capsys.readouterr().out
        assert "PawConnect password-reset OTP generated for development testing." in output
        otp = output.split("OTP: ", maxsplit=1)[1].strip()
        assert len(otp) == 6 and otp.isdigit()
        assert post_otp(client, otp).headers["Location"].endswith("/reset-password")


@pytest.mark.parametrize("role", ["Admin", "Adopter", "Pet Shelter", "Veterinarian"])
def test_correct_otp_opens_reset_page_and_success_invalidates_otp(tmp_path, delivery, role):
    app = make_app(tmp_path)
    user_id = add_user(app, role=role)
    with app.test_client() as client:
        request_otp(client)
        otp = delivery[0][2]
        verified = post_otp(client, otp)
        assert verified.status_code == 302
        assert verified.headers["Location"].endswith("/reset-password")
        assert client.get("/reset-password").status_code == 200
        reused_before_reset = post_otp(client, otp)
        assert reused_before_reset.status_code == 200
        assert b"invalid or has expired" in reused_before_reset.data
        assert client.get("/reset-password").status_code == 200

        reset_response = post_password(client, "new-secure-password", "new-secure-password")
        assert reset_response.status_code == 302
        assert reset_response.headers["Location"].endswith("/password-login")
        with app.app_context():
            conn = get_db_connection()
            row = conn.execute(
                "SELECT password_hash, selected_role, profile FROM users WHERE id = ?",
                (user_id,),
            ).fetchone()
            assert check_password_hash(row["password_hash"], "new-secure-password")
            assert row["password_hash"] != "new-secure-password"
            assert row["selected_role"] == role
            assert json.loads(row["profile"])["verification_status"] == "Pending"
            assert conn.execute(
                "SELECT COUNT(*) FROM password_reset_otps WHERE user_id = ?",
                (user_id,),
            ).fetchone()[0] == 0
            conn.close()

        with client.session_transaction() as session:
            assert "password_reset_id" not in session
        reused = post_otp(client, otp)
        assert reused.status_code == 302
        assert reused.headers["Location"].endswith("/forgot-password")


def test_incorrect_expired_and_reused_otp_are_rejected(tmp_path, delivery):
    app = make_app(tmp_path)
    add_user(app)
    with app.test_client() as client:
        request_otp(client)
        otp = delivery[0][2]
        wrong = post_otp(client, "000000" if otp != "000000" else "000001")
        assert wrong.status_code == 200
        assert b"Invalid code" in wrong.data

        with client.session_transaction() as session:
            reset_id = session["password_reset_id"]
        with app.app_context():
            conn = get_db_connection()
            conn.execute(
                "UPDATE password_reset_otps SET expires_at = ? WHERE reset_id = ?",
                (int(time.time()) - 1, reset_id),
            )
            conn.commit()
            conn.close()
        expired = post_otp(client, otp)
        assert expired.status_code == 200
        assert b"expired" in expired.data.lower()


def test_excessive_incorrect_attempts_block_valid_otp(tmp_path, delivery):
    app = make_app(tmp_path)
    add_user(app)
    with app.test_client() as client:
        request_otp(client)
        otp = delivery[0][2]
        wrong_code = "000000" if otp != "000000" else "000001"
        for _ in range(auth.PASSWORD_RESET_MAX_ATTEMPTS):
            response = post_otp(client, wrong_code)
        assert b"Invalid code" in response.data
        blocked = post_otp(client, otp)
        assert blocked.status_code == 200
        assert b"invalid or has expired" in blocked.data


def test_resending_invalidates_previous_code(tmp_path, delivery):
    app = make_app(tmp_path)
    add_user(app)
    with app.test_client() as client:
        request_otp(client)
        old_otp = delivery[-1][2]
        with client.session_transaction() as session:
            reset_id = session["password_reset_id"]
        with app.app_context():
            conn = get_db_connection()
            conn.execute(
                "UPDATE password_reset_otps SET last_sent_at = ? WHERE reset_id = ?",
                (int(time.time()) - auth.PASSWORD_RESET_RESEND_COOLDOWN_SECONDS - 1, reset_id),
            )
            conn.commit()
            conn.close()

        client.get("/verify-password-reset-otp")
        response = client.post(
            "/forgot-password/resend",
            data={"csrf_token": csrf_token(client)},
        )
        assert response.status_code == 302
        assert len(delivery) == 2
        assert delivery[-1][2] != old_otp
        rejected = post_otp(client, old_otp)
        assert b"Invalid code" in rejected.data
        accepted = post_otp(client, delivery[-1][2])
        assert accepted.headers["Location"].endswith("/reset-password")


def test_resend_cooldown_and_daily_send_limit(tmp_path, delivery):
    app = make_app(tmp_path)
    user_id = add_user(app)
    with app.test_client() as client:
        request_otp(client)
        with client.session_transaction() as session:
            reset_id = session["password_reset_id"]

        client.get("/verify-password-reset-otp")
        throttled = client.post(
            "/forgot-password/resend",
            data={"csrf_token": csrf_token(client)},
        )
        assert throttled.status_code == 302
        assert len(delivery) == 1

        for expected_count in range(2, auth.PASSWORD_RESET_MAX_SENDS_PER_DAY + 1):
            with app.app_context():
                conn = get_db_connection()
                conn.execute(
                    "UPDATE password_reset_otps SET last_sent_at = ? WHERE reset_id = ?",
                    (
                        int(time.time()) - auth.PASSWORD_RESET_RESEND_COOLDOWN_SECONDS - 1,
                        reset_id,
                    ),
                )
                conn.commit()
                conn.close()
            client.get("/verify-password-reset-otp")
            resent = client.post(
                "/forgot-password/resend",
                data={"csrf_token": csrf_token(client)},
            )
            assert resent.status_code == 302
            assert len(delivery) == expected_count

        with app.app_context():
            conn = get_db_connection()
            conn.execute(
                "UPDATE password_reset_otps SET last_sent_at = ? WHERE reset_id = ?",
                (
                    int(time.time()) - auth.PASSWORD_RESET_RESEND_COOLDOWN_SECONDS - 1,
                    reset_id,
                ),
            )
            conn.commit()
            conn.close()
        client.get("/verify-password-reset-otp")
        limited = client.post(
            "/forgot-password/resend",
            data={"csrf_token": csrf_token(client)},
        )
        assert limited.status_code == 302
        assert len(delivery) == auth.PASSWORD_RESET_MAX_SENDS_PER_DAY

        with app.app_context():
            conn = get_db_connection()
            row = conn.execute(
                "SELECT user_id, send_count FROM password_reset_otps WHERE reset_id = ?",
                (reset_id,),
            ).fetchone()
            assert row["user_id"] == user_id
            assert row["send_count"] == auth.PASSWORD_RESET_MAX_SENDS_PER_DAY
            conn.close()


def test_password_mismatch_and_old_password_login_behavior(tmp_path, delivery):
    app = make_app(tmp_path)
    add_user(app)
    with app.test_client() as client:
        request_otp(client)
        post_otp(client, delivery[0][2])

        mismatch = post_password(client, "new-secure-password", "different-password")
        assert mismatch.status_code == 200
        assert b"passwords do not match" in mismatch.data
        assert client.get("/reset-password").status_code == 200

        reset = post_password(client, "new-secure-password", "new-secure-password")
        assert reset.status_code == 302
        login_new = client.post(
            "/password-login",
            data={"name": "recovery user", "password": "new-secure-password"},
        )
        assert login_new.status_code == 302

    with app.test_client() as client:
        login_old = client.post(
            "/password-login",
            data={"name": "recovery user", "password": "old-password"},
        )
        assert login_old.status_code == 200
        assert b"Invalid name or password" in login_old.data


def test_unverified_user_cannot_access_reset_route(tmp_path):
    app = make_app(tmp_path)
    with app.test_client() as client:
        response = client.get("/reset-password")
        assert response.status_code == 302
        assert response.headers["Location"].endswith("/forgot-password")


def test_invalid_csrf_is_rejected_for_sensitive_recovery_post(tmp_path, delivery):
    app = make_app(tmp_path)
    add_user(app)
    with app.test_client() as client:
        client.get("/forgot-password")
        response = client.post(
            "/forgot-password",
            data={"method": "email", "contact": "adopter@example.test"},
        )
        assert response.status_code == 302
        assert not delivery
