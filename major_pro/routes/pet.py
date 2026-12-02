import os
import sqlite3
import uuid

from flask import Blueprint, abort, current_app, flash, redirect, render_template, request, url_for
from werkzeug.utils import secure_filename

from routes.auth import (
	PREFERRED_PET_TYPES,
	get_current_db_user,
	get_db_connection,
	get_shelter_hub_template_context,
	require_session_role,
)
from utils.security import generate_csrf_token, validate_csrf_token


pet_bp = Blueprint("pet", __name__)
ALLOWED_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
PET_STATUSES = ("Available", "Unavailable")


def _authorized_shelter():
	denied = require_session_role("Pet Shelter")
	if denied:
		return None, denied

	shelter = get_current_db_user()
	if not shelter:
		abort(403)
	return shelter, None


def _safe_rollback(conn):
	if conn:
		try:
			conn.rollback()
		except sqlite3.Error:
			pass


def _get_owned_pet(shelter_id, pet_id):
	conn = None
	try:
		conn = get_db_connection()
		row = conn.execute(
			"SELECT * FROM pets WHERE id = ? AND shelter_id = ?",
			(pet_id, shelter_id),
		).fetchone()
	except sqlite3.Error:
		current_app.logger.exception("Unable to load shelter pet listing")
		flash("Pet details could not be loaded. Please try again.", "error")
		return None
	finally:
		if conn:
			conn.close()
	if not row:
		abort(404)
	return dict(row)


def _render_manage_pets(shelter, edit_pet=None, form_values=None, show_add_form=False):
	conn = None
	try:
		conn = get_db_connection()
		rows = conn.execute(
			"SELECT * FROM pets WHERE shelter_id = ? ORDER BY id DESC",
			(shelter["id"],),
		).fetchall()
	except sqlite3.Error:
		current_app.logger.exception("Unable to load shelter pet listings")
		flash("Pet listings could not be loaded. Please try again.", "error")
		rows = []
	finally:
		if conn:
			conn.close()

	pets = [dict(row) for row in rows]
	for pet in pets:
		pet["image_exists"] = os.path.isfile(
			os.path.join(current_app.static_folder, pet["image_path"])
		)
	if edit_pet:
		edit_pet["image_exists"] = os.path.isfile(
			os.path.join(current_app.static_folder, edit_pet["image_path"])
		)
	if form_values is None:
		form_values = {
			"name": edit_pet["name"] if edit_pet else "",
			"pet_type": edit_pet["pet_type"] if edit_pet else "",
			"description": edit_pet["description"] if edit_pet else "",
			"status": edit_pet["status"] if edit_pet else "Available",
		}
	status_options = (
		(edit_pet["status"],)
		if edit_pet and edit_pet["status"] != "Available"
		else PET_STATUSES
	)
	return render_template(
		"shelter_pets.html",
		**get_shelter_hub_template_context("manage-pets"),
		pets=pets,
		pet_types=PREFERRED_PET_TYPES,
		status_options=status_options,
		edit_pet=edit_pet,
		form_values=form_values,
		show_add_form=show_add_form,
		csrf_token=generate_csrf_token(),
	)


def _pet_form_values():
	return {
		"name": request.form.get("name", "").strip(),
		"pet_type": request.form.get("pet_type", "").strip().lower(),
		"description": request.form.get("description", "").strip(),
		"status": request.form.get("status", "Available").strip(),
	}


def _validate_pet_form(values, current_status=None):
	errors = []
	valid_types = {item["name"] for item in PREFERRED_PET_TYPES}
	if not values["name"] or len(values["name"]) > 100:
		errors.append("Enter a pet name of no more than 100 characters.")
	if values["pet_type"] not in valid_types:
		errors.append("Select a supported pet type.")
	if not values["description"] or len(values["description"]) > 2000:
		errors.append("Enter a description of no more than 2000 characters.")
	allowed_statuses = (
		{current_status}
		if current_status and current_status != "Available"
		else set(PET_STATUSES)
	)
	if values["status"] not in allowed_statuses:
		errors.append("This pet's adoption status cannot be changed to that value here.")
	return errors


def _validate_photo(upload, required):
	if not upload or not upload.filename:
		return "Upload a photo of this pet." if required else None
	filename = secure_filename(upload.filename)
	extension = os.path.splitext(filename)[1].lower()
	if not filename or extension not in ALLOWED_IMAGE_EXTENSIONS:
		return "Choose a JPG, PNG, WEBP, or GIF photo."
	return None


def _save_pet_photo(upload):
	filename = secure_filename(upload.filename)
	extension = os.path.splitext(filename)[1].lower()
	stored_filename = f"pet_{uuid.uuid4().hex}{extension}"
	upload_dir = os.path.join(current_app.static_folder, "uploads")
	os.makedirs(upload_dir, exist_ok=True)
	path = os.path.join(upload_dir, stored_filename)
	try:
		upload.save(path)
	except OSError:
		if os.path.exists(path):
			os.remove(path)
		raise
	return f"uploads/{stored_filename}"


def _remove_pet_photo(image_path):
	if not image_path or not image_path.startswith("uploads/pet_"):
		return
	filename = os.path.basename(image_path)
	if not filename.startswith("pet_"):
		return
	path = os.path.join(current_app.static_folder, "uploads", filename)
	try:
		conn = get_db_connection()
		try:
			referenced = conn.execute(
				"SELECT 1 FROM pets WHERE image_path = ? LIMIT 1",
				(image_path,),
			).fetchone()
		finally:
			conn.close()
		if not referenced and os.path.isfile(path):
			os.remove(path)
	except (OSError, sqlite3.Error):
		current_app.logger.warning("Unable to remove pet photo %s", filename)


@pet_bp.route("/shelter/pets", methods=["GET", "POST"])
def manage_pets():
	shelter, denied = _authorized_shelter()
	if denied:
		return denied

	if request.method == "POST":
		if not validate_csrf_token(request.form.get("csrf_token")):
			abort(400, description="Invalid CSRF token.")
		values = _pet_form_values()
		errors = _validate_pet_form(values)
		uploaded_photo = request.files.get("photo")
		photo_error = _validate_photo(uploaded_photo, required=True)
		if photo_error:
			errors.append(photo_error)
		if errors:
			for error in errors:
				flash(error, "error")
			return _render_manage_pets(shelter, form_values=values, show_add_form=True)

		image_path = None
		conn = None
		try:
			image_path = _save_pet_photo(uploaded_photo)
			conn = get_db_connection()
			conn.execute(
				"""
				INSERT INTO pets (shelter_id, name, pet_type, description, image_path, status)
				VALUES (?, ?, ?, ?, ?, ?)
				""",
				(shelter["id"], values["name"], values["pet_type"], values["description"], image_path, values["status"]),
			)
			conn.commit()
		except (OSError, sqlite3.Error):
			_safe_rollback(conn)
			current_app.logger.exception("Unable to create shelter pet listing")
			_remove_pet_photo(image_path)
			flash("The pet listing could not be saved. Please try again.", "error")
			return _render_manage_pets(shelter, form_values=values, show_add_form=True)
		finally:
			if conn:
				conn.close()

		flash("Pet listing created successfully.", "success")
		return redirect(url_for("pet.manage_pets"))

	return _render_manage_pets(shelter, show_add_form=request.args.get("add") == "1")


@pet_bp.route("/shelter/pets/<int:pet_id>/edit", methods=["GET", "POST"])
def edit_pet(pet_id):
	shelter, denied = _authorized_shelter()
	if denied:
		return denied
	pet = _get_owned_pet(shelter["id"], pet_id)
	if pet is None:
		return redirect(url_for("pet.manage_pets"))

	if request.method == "POST":
		if not validate_csrf_token(request.form.get("csrf_token")):
			abort(400, description="Invalid CSRF token.")
		values = _pet_form_values()
		errors = _validate_pet_form(values, pet["status"])
		uploaded_photo = request.files.get("photo")
		photo_error = _validate_photo(uploaded_photo, required=False)
		if photo_error:
			errors.append(photo_error)
		if errors:
			for error in errors:
				flash(error, "error")
			return _render_manage_pets(shelter, edit_pet=pet, form_values=values)

		image_path = pet["image_path"]
		new_image_path = None
		conn = None
		try:
			if uploaded_photo and uploaded_photo.filename:
				new_image_path = _save_pet_photo(uploaded_photo)
				image_path = new_image_path
			conn = get_db_connection()
			cursor = conn.execute(
				"""
				UPDATE pets
				SET name = ?, pet_type = ?, description = ?, status = ?, image_path = ?
				WHERE id = ? AND shelter_id = ? AND status = ?
				""",
				(values["name"], values["pet_type"], values["description"], values["status"], image_path, pet_id, shelter["id"], pet["status"]),
			)
			if cursor.rowcount != 1:
				conn.rollback()
				current_pet = conn.execute(
					"SELECT 1 FROM pets WHERE id = ? AND shelter_id = ?",
					(pet_id, shelter["id"]),
				).fetchone()
				_remove_pet_photo(new_image_path)
				if not current_pet:
					abort(404)
				flash("This pet changed while the form was open. Reload and try again.", "warning")
				return redirect(url_for("pet.edit_pet", pet_id=pet_id))
			conn.commit()
		except (OSError, sqlite3.Error):
			_safe_rollback(conn)
			current_app.logger.exception("Unable to update shelter pet listing")
			_remove_pet_photo(new_image_path)
			flash("The pet listing could not be updated. Please try again.", "error")
			return _render_manage_pets(shelter, edit_pet=pet, form_values=values)
		finally:
			if conn:
				conn.close()

		if new_image_path:
			_remove_pet_photo(pet["image_path"])
		flash("Pet listing updated successfully.", "success")
		return redirect(url_for("pet.manage_pets"))

	return _render_manage_pets(shelter, edit_pet=pet)


@pet_bp.route("/shelter/pets/<int:pet_id>/delete", methods=["POST"])
def delete_pet(pet_id):
	shelter, denied = _authorized_shelter()
	if denied:
		return denied
	if not validate_csrf_token(request.form.get("csrf_token")):
		abort(400, description="Invalid CSRF token.")

	conn = None
	image_path = None
	try:
		conn = get_db_connection()
		conn.execute("BEGIN IMMEDIATE")
		pet = conn.execute(
			"SELECT image_path FROM pets WHERE id = ? AND shelter_id = ?",
			(pet_id, shelter["id"]),
		).fetchone()
		if not pet:
			conn.rollback()
			abort(404)
		adoption_record = conn.execute(
			"SELECT 1 FROM adoption_requests WHERE pet_id = ? LIMIT 1",
			(pet_id,),
		).fetchone()
		if adoption_record:
			conn.rollback()
			flash("This pet has adoption records and cannot be deleted. Mark it unavailable instead.", "warning")
			return redirect(url_for("pet.manage_pets"))
		image_path = pet["image_path"]
		conn.execute(
			"DELETE FROM pets WHERE id = ? AND shelter_id = ?",
			(pet_id, shelter["id"]),
		)
		conn.commit()
	except sqlite3.Error:
		_safe_rollback(conn)
		current_app.logger.exception("Unable to delete shelter pet listing")
		flash("The pet listing could not be deleted. Please try again.", "error")
		return redirect(url_for("pet.manage_pets"))
	finally:
		if conn:
			conn.close()

	_remove_pet_photo(image_path)
	flash("Pet listing deleted.", "success")
	return redirect(url_for("pet.manage_pets"))
