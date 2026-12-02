import sqlite3

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, url_for

from routes.auth import get_current_db_user, get_db_connection, get_shelter_hub_template_context, require_session_role
from utils.security import generate_csrf_token, validate_csrf_token


notification_bp = Blueprint("notification", __name__)

NOTIFICATION_EVENTS = {
	"request_submitted",
	"request_cancelled",
	"adoption_completed",
}


def create_shelter_notification(conn, shelter_id, adoption_request_id, event_type, title, message):
	if event_type not in NOTIFICATION_EVENTS:
		raise ValueError("Unsupported shelter notification event")
	conn.execute(
		"""
		INSERT OR IGNORE INTO notifications
		    (shelter_id, adoption_request_id, event_type, event_key, title, message)
		VALUES (?, ?, ?, ?, ?, ?)
		""",
		(
			shelter_id,
			adoption_request_id,
			event_type,
			f"{event_type}:{adoption_request_id}",
			title,
			message,
		),
	)


def _authorized_shelter():
	denied = require_session_role("Pet Shelter")
	if denied:
		return None, denied
	shelter = get_current_db_user()
	if not shelter:
		abort(403)
	return shelter, None


def _authorized_veterinarian():
	denied = require_session_role("Veterinarian")
	if denied:
		return None, denied
	veterinarian = get_current_db_user()
	if not veterinarian:
		abort(403)
	return veterinarian, None


@notification_bp.route("/veterinarian/notifications")
def veterinarian_notifications():
	veterinarian, denied = _authorized_veterinarian()
	if denied:
		return denied

	conn = get_db_connection()
	try:
		rows = conn.execute(
			"""
			SELECT n.id, n.title, n.message, n.event_type, n.created_at, n.is_read,
			       a.id AS appointment_id, p.name AS pet_name
			FROM notifications AS n
			LEFT JOIN appointments AS a
			  ON a.id = n.appointment_id AND a.veterinarian_id = n.veterinarian_id
			LEFT JOIN pets AS p ON p.id = a.pet_id
			WHERE n.veterinarian_id = ?
			ORDER BY n.created_at DESC, n.id DESC
			""",
			(veterinarian["id"],),
		).fetchall()
	finally:
		conn.close()

	notifications = []
	for row in rows:
		item = dict(row)
		item["action_url"] = None
		if item["appointment_id"]:
			item["action_url"] = url_for(
				"auth.veterinarian_appointment_detail",
				appointment_id=item["appointment_id"],
			)
		notifications.append(item)
	return render_template(
		"veterinarian_notifications.html",
		user={"name": veterinarian["name"]},
		notifications=notifications,
		unread_count=sum(not item["is_read"] for item in notifications),
		csrf_token=generate_csrf_token(),
	)


@notification_bp.route("/veterinarian/notifications/<int:notification_id>/read", methods=["POST"])
def mark_veterinarian_notification_read(notification_id):
	veterinarian, denied = _authorized_veterinarian()
	if denied:
		return denied
	if not validate_csrf_token(request.form.get("csrf_token")):
		abort(400, description="Invalid CSRF token.")

	conn = get_db_connection()
	try:
		cursor = conn.execute(
			"UPDATE notifications SET is_read = 1 WHERE id = ? AND veterinarian_id = ?",
			(notification_id, veterinarian["id"]),
		)
		if cursor.rowcount != 1:
			conn.rollback()
			abort(404)
		conn.commit()
	except sqlite3.Error:
		conn.rollback()
		current_app.logger.exception("Unable to mark veterinarian notification as read")
		abort(500)
	finally:
		conn.close()
	return redirect(url_for("notification.veterinarian_notifications"))


@notification_bp.route("/veterinarian/notifications/read-all", methods=["POST"])
def mark_all_veterinarian_notifications_read():
	veterinarian, denied = _authorized_veterinarian()
	if denied:
		return denied
	if not validate_csrf_token(request.form.get("csrf_token")):
		abort(400, description="Invalid CSRF token.")

	conn = get_db_connection()
	try:
		conn.execute(
			"UPDATE notifications SET is_read = 1 WHERE veterinarian_id = ? AND is_read = 0",
			(veterinarian["id"],),
		)
		conn.commit()
	except sqlite3.Error:
		conn.rollback()
		current_app.logger.exception("Unable to mark veterinarian notifications as read")
		abort(500)
	finally:
		conn.close()
	return redirect(url_for("notification.veterinarian_notifications"))


@notification_bp.route("/shelter/notifications")
def shelter_notifications():
	shelter, denied = _authorized_shelter()
	if denied:
		return denied

	conn = get_db_connection()
	try:
		rows = conn.execute(
			"""
			SELECT n.id, n.title, n.message, n.event_type, n.created_at, n.is_read,
			       ar.id AS request_id, p.shelter_id AS record_shelter_id
			FROM notifications AS n
			LEFT JOIN adoption_requests AS ar ON ar.id = n.adoption_request_id
			LEFT JOIN pets AS p ON p.id = ar.pet_id
			WHERE n.shelter_id = ?
			ORDER BY n.created_at DESC, n.id DESC
			""",
			(shelter["id"],),
		).fetchall()
	finally:
		conn.close()

	notifications = []
	for row in rows:
		item = dict(row)
		item["action_url"] = None
		if item["request_id"] and item["record_shelter_id"] == shelter["id"]:
			item["action_url"] = url_for(
				"adoption.shelter_request_detail",
				request_id=item["request_id"],
			)
		notifications.append(item)
	return render_template(
		"shelter_notifications.html",
		**get_shelter_hub_template_context("notifications"),
		notifications=notifications,
		unread_count=sum(not item["is_read"] for item in notifications),
		csrf_token=generate_csrf_token(),
	)


@notification_bp.route("/shelter/notifications/<int:notification_id>/read", methods=["POST"])
def mark_shelter_notification_read(notification_id):
	shelter, denied = _authorized_shelter()
	if denied:
		return denied
	if not validate_csrf_token(request.form.get("csrf_token")):
		abort(400, description="Invalid CSRF token.")

	conn = get_db_connection()
	try:
		cursor = conn.execute(
			"UPDATE notifications SET is_read = 1 WHERE id = ? AND shelter_id = ?",
			(notification_id, shelter["id"]),
		)
		if cursor.rowcount != 1:
			abort(404)
		conn.commit()
	except sqlite3.Error:
		conn.rollback()
		current_app.logger.exception("Unable to mark shelter notification as read")
		flash("The notification could not be updated. Please try again.", "error")
	finally:
		conn.close()
	return redirect(url_for("notification.shelter_notifications"))


@notification_bp.route("/shelter/notifications/read-all", methods=["POST"])
def mark_all_shelter_notifications_read():
	shelter, denied = _authorized_shelter()
	if denied:
		return denied
	if not validate_csrf_token(request.form.get("csrf_token")):
		abort(400, description="Invalid CSRF token.")

	conn = get_db_connection()
	try:
		cursor = conn.execute(
			"UPDATE notifications SET is_read = 1 WHERE shelter_id = ? AND is_read = 0",
			(shelter["id"],),
		)
		conn.commit()
	except sqlite3.Error:
		conn.rollback()
		current_app.logger.exception("Unable to mark shelter notifications as read")
		flash("Notifications could not be updated. Please try again.", "error")
	else:
		flash(f"{cursor.rowcount} notification(s) marked as read.", "success")
	finally:
		conn.close()
	return redirect(url_for("notification.shelter_notifications"))
