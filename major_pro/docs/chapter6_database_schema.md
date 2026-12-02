# CHAPTER – 6
# DATABASE DESIGN AND ITS DATABASE TABLES

This chapter documents the tables and columns found in the SQLite database at
`instance/users.db`. The live schema was inspected using SQLite's
`sqlite_master` metadata and the `PRAGMA table_info` and
`PRAGMA foreign_key_list` commands. Only schema metadata was read; no database
records were queried.

Key notation: **PK** means primary key; **FK → table.column** identifies a
foreign key and its referenced column; **—** means that the field is neither a
primary key nor a foreign key. SQLite types below are the declared types
reported by the live database.

## 6.1 users

**Purpose:** Stores the core account identity and role information for adopters,
shelters, and veterinarians. Profile-specific details are stored in the
`profile` field as JSON text where applicable.

| Field Name | Data Type | Key | Description |
|---|---|---|---|
| `id` | INTEGER | PK | Unique account identifier. |
| `name` | TEXT | — | Account name. |
| `normalized_name` | TEXT | — | Normalized account name used for matching; unique in the schema. |
| `phone` | TEXT | — | Optional phone field. |
| `email` | TEXT | — | Optional email field. |
| `password_hash` | TEXT | — | Optional stored password-hash field; this report contains no hash values. |
| `selected_role` | TEXT | — | Role selected for the account. |
| `profile` | TEXT | — | Optional JSON text containing profile details; its JSON keys are not separate SQLite columns. |

## 6.2 pets

**Purpose:** Stores information about pets available in the system and links a
pet to its shelter account.

| Field Name | Data Type | Key | Description |
|---|---|---|---|
| `id` | INTEGER | PK | Unique pet identifier. |
| `shelter_id` | INTEGER | FK → `users.id` | Account identifier for the shelter responsible for the pet. |
| `name` | TEXT | — | Pet name. |
| `pet_type` | TEXT | — | Pet category, constrained by the schema to supported types. |
| `description` | TEXT | — | Pet description. |
| `image_path` | TEXT | — | Path or reference to the pet image. |
| `status` | TEXT | — | Pet availability/adoption status. |
| `created_at` | TEXT | — | Date and time the pet record was created. |

## 6.3 adoption_requests

**Purpose:** Records an adopter's request to adopt a particular pet and tracks
the request status.

| Field Name | Data Type | Key | Description |
|---|---|---|---|
| `id` | INTEGER | PK | Unique adoption-request identifier. |
| `adopter_id` | INTEGER | FK → `users.id` | Account identifier of the adopter who submitted the request. |
| `pet_id` | INTEGER | FK → `pets.id` | Identifier of the pet involved in the request. |
| `requested_at` | TEXT | — | Date and time the request was submitted. |
| `status` | TEXT | — | Current adoption-request status. |

## 6.4 appointments

**Purpose:** Stores appointments between adopters, their pets, and
veterinarians, including scheduling and consultation details.

| Field Name | Data Type | Key | Description |
|---|---|---|---|
| `id` | INTEGER | PK | Unique appointment identifier. |
| `adopter_id` | INTEGER | FK → `users.id` | Account identifier of the adopter. |
| `pet_id` | INTEGER | FK → `pets.id` | Identifier of the pet attending the appointment. |
| `veterinarian_id` | INTEGER | FK → `users.id` | Account identifier of the assigned veterinarian. |
| `appointment_date` | TEXT | — | Scheduled appointment date. |
| `appointment_time` | TEXT | — | Scheduled appointment time. |
| `reason` | TEXT | — | Reason for the appointment. |
| `notes` | TEXT | — | Appointment notes. |
| `status` | TEXT | — | Appointment status. |
| `created_at` | TEXT | — | Date and time the appointment record was created. |
| `service_type` | TEXT | — | Optional veterinary service type. |
| `consultation_mode` | TEXT | — | Optional consultation mode. |

## 6.5 notifications

**Purpose:** Stores notifications for shelter, adopter, and veterinarian
accounts, optionally associated with an adoption request or appointment.

| Field Name | Data Type | Key | Description |
|---|---|---|---|
| `id` | INTEGER | PK | Unique notification identifier. |
| `shelter_id` | INTEGER | FK → `users.id` | Optional recipient shelter account. |
| `adopter_id` | INTEGER | FK → `users.id` | Optional recipient adopter account. |
| `veterinarian_id` | INTEGER | FK → `users.id` | Optional recipient veterinarian account. |
| `adoption_request_id` | INTEGER | FK → `adoption_requests.id` | Optional related adoption request. |
| `appointment_id` | INTEGER | FK → `appointments.id` | Optional related appointment. |
| `event_type` | TEXT | — | Category of event that generated the notification. |
| `event_key` | TEXT | — | Unique key identifying the notification event. |
| `title` | TEXT | — | Notification heading. |
| `message` | TEXT | — | Notification message. |
| `created_at` | TEXT | — | Date and time the notification was created. |
| `is_read` | INTEGER | — | Read-state flag (0 or 1). |

## 6.6 care_tasks

**Purpose:** Stores scheduled care tasks for an adopter and a pet, including
task category, timing, notes, and completion status.

| Field Name | Data Type | Key | Description |
|---|---|---|---|
| `id` | INTEGER | PK | Unique care-task identifier. |
| `adopter_id` | INTEGER | FK → `users.id` | Account identifier of the adopter responsible for the task. |
| `pet_id` | INTEGER | FK → `pets.id` | Identifier of the pet for which care is scheduled. |
| `title` | TEXT | — | Care-task title. |
| `category` | TEXT | — | Care-task category. |
| `task_date` | TEXT | — | Scheduled task date. |
| `task_time` | TEXT | — | Scheduled task time. |
| `notes` | TEXT | — | Additional task notes. |
| `status` | TEXT | — | Task completion status. |
| `created_at` | TEXT | — | Date and time the task record was created. |

## 6.7 medical_records

**Purpose:** Stores veterinary consultation and treatment history for a pet,
including diagnosis and any follow-up date.

| Field Name | Data Type | Key | Description |
|---|---|---|---|
| `id` | INTEGER | PK | Unique medical-record identifier. |
| `pet_id` | INTEGER | FK → `pets.id` | Identifier of the pet receiving care. |
| `veterinarian_id` | INTEGER | FK → `users.id` | Account identifier of the veterinarian associated with the record. |
| `consultation_date` | TEXT | — | Date of the consultation. |
| `reason` | TEXT | — | Reason for the consultation. |
| `diagnosis` | TEXT | — | Diagnosis recorded for the pet. |
| `treatment` | TEXT | — | Treatment provided or prescribed. |
| `notes` | TEXT | — | Additional medical notes. |
| `follow_up_date` | TEXT | — | Optional follow-up date. |
| `created_at` | TEXT | — | Date and time the record was created. |
| `updated_at` | TEXT | — | Date and time the record was last updated. |

## 6.8 vaccination_records

**Purpose:** Stores vaccination history and next-due information for pets,
along with the associated veterinarian.

| Field Name | Data Type | Key | Description |
|---|---|---|---|
| `id` | INTEGER | PK | Unique vaccination-record identifier. |
| `pet_id` | INTEGER | FK → `pets.id` | Identifier of the vaccinated pet. |
| `veterinarian_id` | INTEGER | FK → `users.id` | Account identifier of the veterinarian associated with the record. |
| `vaccine_name` | TEXT | — | Name of the vaccine. |
| `vaccination_date` | TEXT | — | Date the vaccination was administered. |
| `next_due_date` | TEXT | — | Optional date for the next vaccination. |
| `batch_number` | TEXT | — | Optional vaccine batch number. |
| `dosage_notes` | TEXT | — | Dosage-related notes. |
| `notes` | TEXT | — | Additional vaccination notes. |
| `created_at` | TEXT | — | Date and time the record was created. |
| `updated_at` | TEXT | — | Date and time the record was last updated. |

## Schema and code observations

- The inspected database contains **8 application tables**. SQLite internal
  tables are not included in this count.
- The Flask application defines its SQLite schema directly in
  `routes/auth.py`; it uses SQLite statements rather than Flask-SQLAlchemy
  model classes. `database/schema.sql` is also present as a schema definition.
- The application initialization code defines a `deleted_login_identifiers`
  table, but that table does **not** exist in the inspected `users.db`; it is
  therefore not included among the live database tables above. The
  initialization validator also requires it, so this database differs from
  the schema currently expected by the application.
- Some live nullability constraints differ from the current
  `routes/auth.py` table definitions: `pets.shelter_id`,
  `appointments.veterinarian_id`, `medical_records.veterinarian_id`, and
  `vaccination_records.veterinarian_id` are `NOT NULL` in the live database,
  while the current Python initializer defines those references as nullable.
  The live `database/schema.sql` defines these references as required. This
  report records the live database, not a proposed or migrated schema.
- Profile-specific details are not all separate relational columns. The
  `users.profile` column has SQLite type `TEXT` and application code parses
  and serializes it as JSON. JSON keys contained in that field are data within
  one column, not table fields.
- Pet, adoption, appointment, notification, care-task, medical, and
  vaccination information is represented by the separate tables listed
  above; no records or private field values are included in this report.
- The project contains explicit migration routines in `routes/auth.py`
  (`migrate_database` and its legacy-schema helpers); no separate migrations
  directory was present during inspection. No migration was run.

## Summary

The inspected `instance/users.db` contains **8 application tables**:
`users`, `pets`, `adoption_requests`, `appointments`, `notifications`,
`care_tasks`, `medical_records`, and `vaccination_records`.

Important relationships are: `pets` references `users` for its shelter;
`adoption_requests` references both `users` (adopter) and `pets`;
`appointments` references `users` (adopter and veterinarian) and `pets`;
`notifications` can reference `users` (recipient), `adoption_requests`, and
`appointments`; `care_tasks` references `users` (adopter) and `pets`; and
`medical_records` and `vaccination_records` each reference both `pets` and
`users` (veterinarian). The `users` table has no foreign keys.
