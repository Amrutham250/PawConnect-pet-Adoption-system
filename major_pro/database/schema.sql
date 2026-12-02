CREATE TABLE IF NOT EXISTS users (
	id INTEGER PRIMARY KEY,
	name TEXT NOT NULL,
	normalized_name TEXT NOT NULL UNIQUE,
	phone TEXT,
	email TEXT,
	password_hash TEXT,
	selected_role TEXT,
	profile TEXT
);

CREATE TABLE IF NOT EXISTS pets (
	id INTEGER PRIMARY KEY AUTOINCREMENT,
	shelter_id INTEGER NOT NULL REFERENCES users(id),
	name TEXT NOT NULL,
	pet_type TEXT NOT NULL CHECK (pet_type IN ('dog', 'cat', 'fish', 'turtle')),
	description TEXT NOT NULL,
	image_path TEXT NOT NULL,
	status TEXT NOT NULL DEFAULT 'Available'
		CHECK (status IN ('Available', 'Adopted', 'Unavailable')),
	created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS adoption_requests (
	id INTEGER PRIMARY KEY AUTOINCREMENT,
	adopter_id INTEGER NOT NULL REFERENCES users(id),
	pet_id INTEGER NOT NULL REFERENCES pets(id),
	requested_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
	status TEXT NOT NULL DEFAULT 'Pending'
		CHECK (status IN ('Pending', 'Approved', 'Rejected', 'Cancelled', 'Completed'))
);

CREATE UNIQUE INDEX IF NOT EXISTS one_active_adoption_request_per_pet
	ON adoption_requests (adopter_id, pet_id)
	WHERE status IN ('Pending', 'Approved');

CREATE TABLE IF NOT EXISTS notifications (
	id INTEGER PRIMARY KEY AUTOINCREMENT,
	shelter_id INTEGER REFERENCES users(id),
	adopter_id INTEGER REFERENCES users(id),
	veterinarian_id INTEGER REFERENCES users(id),
	adoption_request_id INTEGER REFERENCES adoption_requests(id),
	appointment_id INTEGER REFERENCES appointments(id),
	event_type TEXT NOT NULL,
	event_key TEXT NOT NULL UNIQUE,
	title TEXT NOT NULL,
	message TEXT NOT NULL,
	created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
	is_read INTEGER NOT NULL DEFAULT 0 CHECK (is_read IN (0, 1)),
	CHECK ((shelter_id IS NOT NULL AND adopter_id IS NULL AND veterinarian_id IS NULL)
		OR (shelter_id IS NULL AND adopter_id IS NOT NULL AND veterinarian_id IS NULL)
		OR (shelter_id IS NULL AND adopter_id IS NULL AND veterinarian_id IS NOT NULL))
);

CREATE INDEX IF NOT EXISTS notifications_by_shelter_created
	ON notifications (shelter_id, created_at DESC, id DESC);

CREATE INDEX IF NOT EXISTS notifications_by_adopter_created
	ON notifications (adopter_id, created_at DESC, id DESC);

CREATE INDEX IF NOT EXISTS notifications_by_veterinarian_created
	ON notifications (veterinarian_id, created_at DESC, id DESC);

CREATE TABLE IF NOT EXISTS appointments (
	id INTEGER PRIMARY KEY AUTOINCREMENT,
	adopter_id INTEGER NOT NULL REFERENCES users(id),
	pet_id INTEGER NOT NULL REFERENCES pets(id),
	veterinarian_id INTEGER NOT NULL REFERENCES users(id),
	appointment_date TEXT NOT NULL,
	appointment_time TEXT NOT NULL,
	reason TEXT NOT NULL,
	service_type TEXT,
	consultation_mode TEXT,
	notes TEXT NOT NULL DEFAULT '',
	status TEXT NOT NULL DEFAULT 'Scheduled'
		CHECK (status IN ('Scheduled', 'Completed', 'Cancelled')),
	created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS appointments_by_adopter_date
	ON appointments (adopter_id, appointment_date, appointment_time);

CREATE INDEX IF NOT EXISTS appointments_by_veterinarian_date
	ON appointments (veterinarian_id, appointment_date, appointment_time);

CREATE TABLE IF NOT EXISTS care_tasks (
	id INTEGER PRIMARY KEY AUTOINCREMENT,
	adopter_id INTEGER NOT NULL REFERENCES users(id),
	pet_id INTEGER NOT NULL REFERENCES pets(id),
	title TEXT NOT NULL,
	category TEXT NOT NULL CHECK (category IN ('Feeding', 'Grooming', 'Exercise/Walk', 'Medication', 'Veterinary Care', 'Other')),
	task_date TEXT NOT NULL,
	task_time TEXT NOT NULL,
	notes TEXT NOT NULL DEFAULT '',
	status TEXT NOT NULL DEFAULT 'Pending' CHECK (status IN ('Pending', 'Completed')),
	created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS care_tasks_by_adopter_date
	ON care_tasks (adopter_id, task_date, task_time, id);

CREATE TABLE IF NOT EXISTS medical_records (
	id INTEGER PRIMARY KEY AUTOINCREMENT,
	pet_id INTEGER NOT NULL REFERENCES pets(id),
	veterinarian_id INTEGER NOT NULL REFERENCES users(id),
	consultation_date TEXT NOT NULL,
	reason TEXT NOT NULL,
	diagnosis TEXT NOT NULL,
	treatment TEXT NOT NULL DEFAULT '',
	notes TEXT NOT NULL DEFAULT '',
	follow_up_date TEXT,
	created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
	updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS medical_records_by_pet_date
	ON medical_records (pet_id, consultation_date DESC, id DESC);

CREATE TABLE IF NOT EXISTS vaccination_records (
	id INTEGER PRIMARY KEY AUTOINCREMENT,
	pet_id INTEGER NOT NULL REFERENCES pets(id),
	veterinarian_id INTEGER NOT NULL REFERENCES users(id),
	vaccine_name TEXT NOT NULL,
	vaccination_date TEXT NOT NULL,
	next_due_date TEXT,
	batch_number TEXT,
	dosage_notes TEXT NOT NULL DEFAULT '',
	notes TEXT NOT NULL DEFAULT '',
	created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
	updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS vaccination_records_by_pet_date
	ON vaccination_records (pet_id, vaccination_date DESC, id DESC);
