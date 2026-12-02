import json
import os
import sqlite3

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, session, url_for

from routes.auth import create_adopter_notification, get_current_db_user, get_db_connection, get_shelter_hub_template_context, require_session_role
from routes.notification import create_shelter_notification
from utils.security import generate_csrf_token, validate_csrf_token


adoption_bp = Blueprint("adoption", __name__)


def _redirect_after_cancel():
	if request.form.get("return_to") == "find_pet":
		pet_type = request.form.get("pet_type", "")
		return redirect(url_for("auth.find_pet", pet_type=pet_type))
	return redirect(url_for("auth.adoption_requests"))


def _redirect_after_shelter_action():
	if request.form.get("return_to") == "adoption-management":
		return redirect(url_for("adoption.shelter_adoption_management"))
	return redirect(url_for("adoption.shelter_requests"))


def _adopter_adoption_details(profile_json):
	try:
		profile = json.loads(profile_json or "{}")
	except (TypeError, ValueError):
		return []
	if not isinstance(profile, dict):
		return []

	details = []
	for group, fields in (
		("Adoption preferences", (("preferred_breed", "Preferred breed"), ("preferred_age", "Preferred age"), ("preferred_gender", "Preferred pet gender"))),
		("Care and experience", (("residence_type", "Residence"), ("ownership", "Home ownership"), ("has_yard", "Yard access"), ("other_pets", "Other pets"), ("time_available", "Time available"), ("activity_level", "Activity level"), ("experience", "Pet experience"))),
	):
		values = profile.get("adoption_preferences" if group == "Adoption preferences" else "lifestyle", {})
		if not isinstance(values, dict):
			continue
		for key, label in fields:
			value = values.get(key)
			if isinstance(value, (str, int, float)) and str(value).strip():
				details.append({"group": group, "label": label, "value": str(value).strip()})
	return details


def _shelter_request_row(conn, shelter_id, request_id):
	return conn.execute(
		"""
		SELECT ar.id, ar.adopter_id, ar.requested_at, ar.status,
		       p.id AS pet_id, p.name AS pet_name, p.pet_type, p.description AS pet_description,
		       p.image_path, p.status AS pet_status,
	       u.name AS adopter_name, u.email AS adopter_email, u.phone AS adopter_phone,
	       u.profile AS adopter_profile
	FROM adoption_requests AS ar
	JOIN pets AS p ON p.id = ar.pet_id
	JOIN users AS u ON u.id = ar.adopter_id
	WHERE ar.id = ? AND p.shelter_id = ?
	""",
		(request_id, shelter_id),
	).fetchone()


@adoption_bp.route("/pets/<int:pet_id>/adoption-requests", methods=["POST"])
def create_request(pet_id):
	denied = require_session_role("Adopter")
	if denied:
		return denied
	if not validate_csrf_token(request.form.get("csrf_token")):
		abort(400, description="Invalid CSRF token.")

	adopter = get_current_db_user()
	if not adopter:
		abort(403)

	conn = get_db_connection()
	conn.execute("BEGIN IMMEDIATE")
	pet = conn.execute(
		"SELECT id, pet_type, shelter_id, name FROM pets WHERE id = ? AND status = 'Available'",
		(pet_id,),
	).fetchone()
	if not pet:
		conn.close()
		flash("This pet is no longer available for adoption.", "warning")
		return redirect(url_for("auth.find_pet"))

	try:
		cursor = conn.execute(
			"INSERT INTO adoption_requests (adopter_id, pet_id) VALUES (?, ?)",
			(adopter["id"], pet_id),
		)
		create_shelter_notification(
			conn,
			pet["shelter_id"],
			cursor.lastrowid,
			"request_submitted",
			"New adoption request",
			f"A new adoption request was submitted for {pet['name']}.",
		)
		conn.commit()
	except sqlite3.IntegrityError:
		conn.rollback()
		flash("You already have an active request for this pet.", "warning")
	except sqlite3.Error:
		conn.rollback()
		current_app.logger.exception("Unable to submit adoption request")
		flash("Your adoption request could not be submitted. Please try again.", "error")
	else:
		flash("Your adoption request has been submitted successfully!", "success")
		session["adoption_request_success_message"] = "Your adoption request has been submitted successfully!"
	finally:
		conn.close()

	return redirect(url_for("auth.find_pet", pet_type=pet["pet_type"]))


@adoption_bp.route("/adoption-requests/<int:request_id>/cancel", methods=["POST"])
def cancel_request(request_id):
	denied = require_session_role("Adopter")
	if denied:
		return denied
	if not validate_csrf_token(request.form.get("csrf_token")):
		abort(400, description="Invalid CSRF token.")

	adopter = get_current_db_user()
	if not adopter:
		abort(403)

	conn = get_db_connection()
	cursor = None
	try:
		conn.execute("BEGIN IMMEDIATE")
		adoption_request = conn.execute(
			"""
			SELECT ar.id, ar.status, p.shelter_id, p.name AS pet_name
			FROM adoption_requests AS ar
			JOIN pets AS p ON p.id = ar.pet_id
			WHERE ar.id = ? AND ar.adopter_id = ?
			""",
			(request_id, adopter["id"]),
		).fetchone()
		if not adoption_request:
			conn.rollback()
			abort(404)
		if adoption_request["status"] != "Pending":
			conn.rollback()
			flash("Only pending adoption requests can be cancelled.", "warning")
			return _redirect_after_cancel()

		cursor = conn.execute(
			"UPDATE adoption_requests SET status = 'Cancelled' WHERE id = ? AND adopter_id = ? AND status = 'Pending'",
			(request_id, adopter["id"]),
		)
		if cursor.rowcount == 1:
			create_adopter_notification(
				conn,
				adopter["id"],
				"adoption_cancelled",
				f"adoption:cancelled:{request_id}",
				"Adoption request cancelled",
				f"Your adoption request for {adoption_request['pet_name']} was cancelled.",
				request_id,
			)
			create_shelter_notification(
				conn,
				adoption_request["shelter_id"],
				request_id,
				"request_cancelled",
				"Adoption request cancelled",
				f"A pending adoption request for {adoption_request['pet_name']} was cancelled by the adopter.",
			)
		conn.commit()
	except sqlite3.Error:
		conn.rollback()
		current_app.logger.exception("Unable to cancel adoption request")
		flash("The adoption request could not be cancelled. Please try again.", "error")
		return _redirect_after_cancel()
	finally:
		conn.close()

	if cursor and cursor.rowcount:
		flash("Your adoption request has been cancelled.", "success")
	else:
		flash("Only pending adoption requests can be cancelled.", "warning")
	return _redirect_after_cancel()


@adoption_bp.route("/shelter/adoption-requests", methods=["GET", "POST"])
def shelter_requests():
	denied = require_session_role("Pet Shelter")
	if denied:
		return denied

	shelter = get_current_db_user()
	if not shelter:
		abort(403)

	if request.method == "POST":
		if not validate_csrf_token(request.form.get("csrf_token")):
			abort(400, description="Invalid CSRF token.")
		target_status = request.form.get("status", "")
		if target_status not in {"Approved", "Rejected", "Completed"}:
			abort(400)

		conn = None
		competing_requests = 0
		competing_adoptions = []
		try:
			conn = get_db_connection()
			conn.execute("BEGIN IMMEDIATE")
			row = _shelter_request_row(
				conn,
				shelter["id"],
				request.form.get("request_id", type=int),
			)
			if not row:
				conn.rollback()
				abort(404)

			allowed_transition = (
				(row["status"] == "Pending" and target_status in {"Approved", "Rejected"})
				or (row["status"] == "Approved" and target_status == "Completed")
			)
			if not allowed_transition:
				conn.rollback()
				flash("This request has already been processed.", "warning")
				return _redirect_after_shelter_action()

			if target_status == "Approved":
				other_adoption = conn.execute(
					"SELECT 1 FROM adoption_requests WHERE pet_id = ? AND id != ? AND status IN ('Approved', 'Completed') LIMIT 1",
					(row["pet_id"], row["id"]),
				).fetchone()
				if other_adoption:
					conn.rollback()
					flash("Another adoption for this pet is already approved or completed.", "warning")
					return _redirect_after_shelter_action()
				competing_adoptions = conn.execute(
					"""
					SELECT id, adopter_id FROM adoption_requests
					WHERE pet_id = ? AND id != ? AND status = 'Pending'
					""",
					(row["pet_id"], row["id"]),
				).fetchall()
				pet_update = conn.execute(
					"UPDATE pets SET status = 'Unavailable' WHERE id = ? AND shelter_id = ? AND status = 'Available'",
					(row["pet_id"], shelter["id"]),
				)
				if pet_update.rowcount != 1:
					conn.rollback()
					flash("This pet is no longer available for adoption.", "warning")
					return _redirect_after_shelter_action()
			elif target_status == "Completed":
				if row["pet_status"] not in {"Unavailable", "Adopted"}:
					conn.rollback()
					flash("This pet is not reserved for this adoption.", "warning")
					return _redirect_after_shelter_action()
				other_adoption = conn.execute(
					"SELECT 1 FROM adoption_requests WHERE pet_id = ? AND id != ? AND status IN ('Approved', 'Completed') LIMIT 1",
					(row["pet_id"], row["id"]),
				).fetchone()
				if other_adoption:
					conn.rollback()
					flash("Another adoption for this pet is already approved or completed.", "warning")
					return _redirect_after_shelter_action()
				pet_update = conn.execute(
					"UPDATE pets SET status = 'Adopted' WHERE id = ? AND shelter_id = ? AND status IN ('Unavailable', 'Adopted')",
					(row["pet_id"], shelter["id"]),
				)
				if pet_update.rowcount != 1:
					conn.rollback()
					flash("This pet's adoption could not be finalized. Please review its current status.", "warning")
					return _redirect_after_shelter_action()

			request_update = conn.execute(
				"UPDATE adoption_requests SET status = ? WHERE id = ? AND status = ?",
				(target_status, row["id"], row["status"]),
			)
			if request_update.rowcount != 1:
				conn.rollback()
				flash("This request has already been processed.", "warning")
				return _redirect_after_shelter_action()
			event_type = f"adoption_{target_status.lower()}"
			create_adopter_notification(
				conn,
				row["adopter_id"],
				event_type,
				f"adoption:{target_status.lower()}:{row['id']}",
				f"Adoption request {target_status.lower()}",
				f"Your adoption request for {row['pet_name']} was marked {target_status.lower()}.",
				row["id"],
			)
			if target_status == "Completed":
				create_shelter_notification(
					conn,
					shelter["id"],
					row["id"],
					"adoption_completed",
					"Adoption completed",
					f"The adoption of {row['pet_name']} has been marked completed.",
				)

			if target_status == "Approved":
				competing_requests = conn.execute(
					"UPDATE adoption_requests SET status = 'Rejected' WHERE pet_id = ? AND id != ? AND status = 'Pending'",
					(row["pet_id"], row["id"]),
				).rowcount
				for competing in competing_adoptions:
					create_adopter_notification(
						conn,
						competing["adopter_id"],
						"adoption_rejected",
						f"adoption:rejected:{competing['id']}",
						"Adoption request rejected",
						f"Your adoption request for {row['pet_name']} was rejected because another application was approved.",
						competing["id"],
					)
			conn.commit()
		except sqlite3.Error:
			if conn:
				try:
					conn.rollback()
				except sqlite3.Error:
					pass
			current_app.logger.exception("Unable to update shelter adoption request")
			flash("The request could not be updated. Please try again.", "error")
			return _redirect_after_shelter_action()
		finally:
			if conn:
				conn.close()

		flash(f"Adoption request marked {target_status.lower()}.", "success")
		if competing_requests:
			flash(
				"Other pending requests for this pet were rejected because a different application was approved.",
				"warning",
			)
		return _redirect_after_shelter_action()

	conn = get_db_connection()
	try:
		rows = conn.execute(
			"""
			SELECT ar.id, ar.requested_at, ar.status,
			       p.id AS pet_id, p.name AS pet_name, p.image_path, p.pet_type,
			       u.name AS adopter_name
			FROM adoption_requests AS ar
			JOIN pets AS p ON p.id = ar.pet_id
			JOIN users AS u ON u.id = ar.adopter_id
			WHERE p.shelter_id = ?
			ORDER BY ar.id DESC
			""",
			(shelter["id"],),
		).fetchall()
	finally:
		conn.close()

	requests = []
	for row in rows:
		adoption_request = dict(row)
		adoption_request["image_exists"] = os.path.isfile(
			os.path.join(current_app.static_folder, adoption_request["image_path"])
		)
		requests.append(adoption_request)

	return render_template(
		"shelter_adoption_requests.html",
		**get_shelter_hub_template_context("adoption-requests"),
		requests=requests,
		csrf_token=generate_csrf_token(),
	)


@adoption_bp.route("/shelter/adoption-management")
def shelter_adoption_management():
	denied = require_session_role("Pet Shelter")
	if denied:
		return denied
	shelter = get_current_db_user()
	if not shelter:
		abort(403)

	conn = get_db_connection()
	try:
		rows = conn.execute(
			"""
			SELECT ar.id, ar.requested_at, ar.status,
			       p.id AS pet_id, p.name AS pet_name, p.pet_type, p.image_path, p.status AS pet_status,
			       u.name AS adopter_name
			FROM adoption_requests AS ar
			JOIN pets AS p ON p.id = ar.pet_id
			JOIN users AS u ON u.id = ar.adopter_id
			WHERE p.shelter_id = ? AND ar.status IN ('Approved', 'Completed', 'Cancelled')
			ORDER BY ar.id DESC
			""",
			(shelter["id"],),
		).fetchall()
	finally:
		conn.close()

	adoptions = []
	approved_adoptions = []
	completed_adoptions = []
	cancelled_adoptions = []
	for row in rows:
		adoption = dict(row)
		adoption["image_exists"] = os.path.isfile(
			os.path.join(current_app.static_folder, adoption["image_path"])
		)
		adoptions.append(adoption)
		if adoption["status"] == "Approved":
			approved_adoptions.append(adoption)
		elif adoption["status"] == "Completed":
			completed_adoptions.append(adoption)
		elif adoption["status"] == "Cancelled":
			cancelled_adoptions.append(adoption)

	return render_template(
		"shelter_adoption_management.html",
		**get_shelter_hub_template_context("adoption-management"),
		adoptions=adoptions,
		approved_adoptions=approved_adoptions,
		completed_adoptions=completed_adoptions,
		cancelled_adoptions=cancelled_adoptions,
		summary={
			"approved": len(approved_adoptions),
			"completed": len(completed_adoptions),
			"cancelled": len(cancelled_adoptions),
		},
		csrf_token=generate_csrf_token(),
	)


@adoption_bp.route("/shelter/adoption-requests/<int:request_id>")
def shelter_request_detail(request_id):
	denied = require_session_role("Pet Shelter")
	if denied:
		return denied
	shelter = get_current_db_user()
	if not shelter:
		abort(403)

	conn = get_db_connection()
	try:
		row = _shelter_request_row(conn, shelter["id"], request_id)
	finally:
		conn.close()
	if not row:
		abort(404)

	item = dict(row)
	item["image_exists"] = os.path.isfile(
		os.path.join(current_app.static_folder, item["image_path"])
	)
	item["adoption_details"] = _adopter_adoption_details(item.pop("adopter_profile", None))
	return render_template(
		"shelter_adoption_requests.html",
		**get_shelter_hub_template_context("adoption-requests"),
		requests=[],
		request_item=item,
		csrf_token=generate_csrf_token(),
	)
