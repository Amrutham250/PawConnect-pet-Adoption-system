from urllib.parse import urlsplit, urlunsplit

import os
import click
from flask import Flask, redirect, render_template, request, session, url_for
from routes.auth import (
    ADOPTER_HUB_NAV,
    VETERINARIAN_HUB_NAV,
    auth_bp,
    get_current_db_user,
    get_db_connection,
    initialize_database,
    migrate_database,
)
from routes.pet import pet_bp
from routes.adoption import adoption_bp
from routes.notification import notification_bp
from utils.backup import backup_cli


def create_app():
    app = Flask(__name__, template_folder="templates", static_folder="static")
    app.secret_key = "change-this-secret-key"
    app.config["PAWCONNECT_ENV"] = os.environ.get("PAWCONNECT_ENV", "").strip().casefold()
    app.register_blueprint(auth_bp)
    app.register_blueprint(pet_bp)
    app.register_blueprint(adoption_bp)
    app.register_blueprint(notification_bp)
    app.cli.add_command(backup_cli)

    @app.before_request
    def invalidate_removed_account_sessions():
        user = session.get("user")
        profile = session.get("profile")
        profile = profile if isinstance(profile, dict) else {}
        session_role = str(
            session.get("selected_role") or profile.get("selected_role") or ""
        ).strip().casefold()
        if (
            not isinstance(user, dict)
            or session.get("is_admin")
            or session.get("registration_pending")
            or session_role not in {"pet shelter", "veterinarian"}
            or not isinstance(session.get("account_id"), int)
            or (request.endpoint or "").startswith("auth.admin_")
        ):
            return None

        account_id = session.get("account_id")
        conn = get_db_connection()
        try:
            row = conn.execute(
                "SELECT id, name, selected_role FROM users WHERE id = ?",
                (account_id,),
            ).fetchone()
        finally:
            conn.close()

        if (
            not row
            or str(row["name"]).strip().casefold()
            != str(user.get("name") or "").strip().casefold()
        ):
            session.clear()
            return redirect(url_for("auth.login"))

        if row["id"] != account_id:
            session.clear()
            return redirect(url_for("auth.login"))
        return None

    @app.cli.command("init-db")
    def init_db_command():
        """Create a fresh PawConnect database or validate the current schema."""
        path = initialize_database()
        click.echo(f"Database initialized or verified: {path}")

    @app.cli.command("migrate-db")
    @click.option(
        "--backup-path",
        required=True,
        type=click.Path(path_type=str),
        help="New path where a verified pre-migration SQLite backup will be created.",
    )
    def migrate_db_command(backup_path):
        """Back up and explicitly migrate an existing PawConnect database."""
        backup = migrate_database(backup_path)
        click.echo(f"Migration complete. Verified backup: {backup}")

    @app.route("/")
    def home():
        return render_template("welcome.html")

    @app.route("/home")
    def home_page():
        return render_template("home.html")

    @app.context_processor
    def back_navigation_context():
        profile = session.get("profile") or {}
        role = (session.get("selected_role") or profile.get("selected_role") or "").strip().casefold()
        if session.get("is_admin") or role == "admin":
            fallback_url = url_for("auth.admin_dashboard")
        elif role == "pet shelter":
            fallback_url = url_for("auth.shelter_dashboard")
        elif role == "adopter":
            fallback_url = url_for("auth.my_pet_hub")
        elif role == "veterinarian":
            fallback_url = url_for("auth.veterinarian_dashboard")
        else:
            fallback_url = None

        back_url = fallback_url
        referrer = request.referrer
        if fallback_url and referrer:
            previous = urlsplit(referrer)
            current = urlsplit(request.host_url)
            previous_path = previous.path or "/"
            excluded_paths = {
                "/",
                "/login",
                "/admin-login",
                "/password-login",
                "/verify-otp",
                "/dashboard",
                "/role-choice",
                "/create-profile",
                "/address-details",
                "/adoption-info",
                "/lifestyle-info",
                "/adoption-guidelines",
                "/verification",
                "/shelter-registration",
                "/select-companion",
            }
            same_origin = (
                previous.scheme.casefold() == current.scheme.casefold()
                and previous.netloc.casefold() == current.netloc.casefold()
            )
            same_page = (
                previous_path == request.path
                and previous.query == request.query_string.decode("utf-8")
            )
            is_auth_flow = previous_path in excluded_paths or previous_path.startswith("/select-role/")
            safe_path = (
                previous_path.startswith("/")
                and not previous_path.startswith("//")
                and "\\" not in previous_path
                and not any(ord(character) < 32 for character in previous_path)
            )
            if same_origin and safe_path and not same_page and not is_auth_flow and not previous_path.startswith("/static/"):
                back_url = urlunsplit(("", "", previous_path, previous.query, previous.fragment))

        adopter_pages = {
            "auth.my_pet_hub": "dashboard",
            "auth.find_pet": "find-pet",
            "auth.adoption_requests": "adoption-requests",
            "auth.my_pets": "my-pets",
            "auth.pet_health": "pet-health",
            "auth.appointments": "appointments",
            "auth.care_planner": "care-planner",
            "auth.notifications": "notifications",
            "auth.my_profile": "my-profile",
        }
        is_adopter_page = bool(
            session.get("user")
            and role == "adopter"
            and request.endpoint in adopter_pages
        )
        adopter_nav_items = [
            {
                **item,
                "url": url_for(item["endpoint"]),
            }
            for item in ADOPTER_HUB_NAV
        ]
        veterinarian_pages = {
            "auth.veterinarian_dashboard": "dashboard",
            "auth.veterinarian_appointments": "appointments",
            "auth.veterinarian_appointment_detail": "appointments",
            "auth.veterinarian_medical_records": "medical-records",
            "auth.edit_veterinarian_medical_record": "medical-records",
            "auth.veterinarian_vaccination_records": "vaccination-records",
            "auth.edit_veterinarian_vaccination_record": "vaccination-records",
            "notification.veterinarian_notifications": "notifications",
            "auth.veterinarian_profile": "my-profile",
            "auth.veterinarian_hub_module": (request.view_args or {}).get("module"),
        }
        is_veterinarian_page = bool(
            session.get("user")
            and role == "veterinarian"
            and request.endpoint in veterinarian_pages
        )
        veterinarian_nav_items = [
            {
                **item,
                "url": url_for(item["endpoint"])
                if item.get("endpoint")
                else url_for("auth.veterinarian_hub_module", module=item["module"]),
            }
            for item in VETERINARIAN_HUB_NAV
        ]
        adopter_unread_notification_count = 0
        veterinarian_unread_notification_count = 0
        if session.get("user") and role == "adopter":
            db_user = get_current_db_user()
            if db_user and (db_user.get("selected_role") or "").casefold() == "adopter":
                conn = get_db_connection()
                try:
                    adopter_unread_notification_count = conn.execute(
                        "SELECT COUNT(*) FROM notifications WHERE adopter_id = ? AND is_read = 0",
                        (db_user["id"],),
                    ).fetchone()[0]
                finally:
                    conn.close()
        elif session.get("user") and role == "veterinarian":
            db_user = get_current_db_user()
            if db_user and (db_user.get("selected_role") or "").casefold() == "veterinarian":
                conn = get_db_connection()
                try:
                    veterinarian_unread_notification_count = conn.execute(
                        "SELECT COUNT(*) FROM notifications WHERE veterinarian_id = ? AND is_read = 0",
                        (db_user["id"],),
                    ).fetchone()[0]
                finally:
                    conn.close()
        return {
            "back_url": back_url,
            "show_adopter_sidebar": is_adopter_page,
            "adopter_nav_items": adopter_nav_items,
            "active_adopter_page": adopter_pages.get(request.endpoint),
            "adopter_unread_notification_count": adopter_unread_notification_count,
            "veterinarian_unread_notification_count": veterinarian_unread_notification_count,
            "show_veterinarian_sidebar": is_veterinarian_page,
            "veterinarian_nav_items": veterinarian_nav_items,
            "active_veterinarian_page": veterinarian_pages.get(request.endpoint),
        }

    return app


if __name__ == "__main__":
    app = create_app()
    app.run(debug=True)
