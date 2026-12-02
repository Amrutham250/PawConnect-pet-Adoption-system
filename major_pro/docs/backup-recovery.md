# PawConnect backup and recovery

Backups contain a SQLite-consistent copy of `instance/users.db`, files under
`instance/uploads`, `static/uploads`, and (when present) `static/images/pets`,
plus a SHA-256 manifest. Backups are timestamped directories created beneath
the destination you provide. Choose a destination outside the project and all
upload directories, preferably on a separate drive or protected storage.

Create a backup:

```powershell
flask --app main backup create --destination "D:\PawConnectBackups"
```

The command verifies SQLite integrity and file checksums. It exits with an
error and records warnings in the manifest if database-referenced files are
missing or any managed file cannot be copied. Do not rely on an incomplete
backup.

Restore a verified backup:

```powershell
flask --app main backup restore "D:\PawConnectBackups\pawconnect-<timestamp>"
```

Restoration refuses to overwrite existing files unless explicitly confirmed.
Stop the Flask application before restoring. To confirm an overwrite, create a
separate safety backup first and pass:

```powershell
flask --app main backup restore "D:\PawConnectBackups\pawconnect-<timestamp>" --confirm-overwrite
```

The safety backup is created under the user's local application-data directory
by default. To choose another external destination:

```powershell
flask --app main backup restore "D:\PawConnectBackups\pawconnect-<timestamp>" --confirm-overwrite --safety-backup-destination "E:\PawConnectSafety"
```

Restore validates the manifest, every file size and checksum, and SQLite
integrity before writing. It overlays files from the backup and does not remove
other files already present in the application.

## Admin shelter and veterinarian deletion

Before deleting an Admin-selected shelter or veterinarian, PawConnect creates
and validates a complete timestamped database-and-files backup in the default
external backup directory. If the backup is incomplete or fails validation,
the account deletion is refused. Account deletion runs transactionally and
permanently removes the account, authentication credentials, account-specific
notifications, registration information, and exclusive profile uploads.

History needed by adopters is retained without the deleted account's identity.
Shelter-owned pets are detached from the shelter and any still-available pets
become unavailable; open adoption requests are cancelled with an adopter
notification. Veterinarian appointments and medical/vaccination records are
detached from the veterinarian; scheduled appointments are cancelled with an
adopter notification. Adopter request, pet, appointment, medical, and
vaccination history remains available where appropriate. Exclusive pet images
are retained when an adopter's pet history still references them.

The explicit schema migration makes shelter and veterinarian history
relationships nullable while preserving existing rows. It requires a verified
database backup before applying changes.

The deletion feature stores keyed digests of removed login identifiers in
`deleted_login_identifiers` so those details cannot be used to start another
OTP or password login. This table contains no account row or recoverable
identifier values. The table is created within the account-deletion transaction
only after the required backup has been verified. It is also included in the
explicit schema initializer for fresh databases. An existing database can be
upgraded deliberately with the standard backup-gated migration:

```powershell
flask --app main migrate-db --backup-path "D:\PawConnectBackups\pawconnect-pre-deletion-migration.db"
```

The command refuses to overwrite an existing backup path. Verify the backup
and migration output before enabling account deletion for real accounts.
