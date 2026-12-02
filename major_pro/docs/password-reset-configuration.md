# Password recovery delivery configuration

In local development, password recovery prints the OTP to the Flask terminal;
no separate console flag or email/SMS provider is required. The application
never puts OTPs in browser responses or application logs.

## Local college demonstrations

Start Flask from the project root using the existing command:

```powershell
.\.venv\Scripts\python.exe main.py
```

The `main.py` entry point runs Flask with debug enabled, which activates local
console OTP delivery. A WSGI/production app with debug disabled does not enable
console delivery. Set `PAWCONNECT_ENV=production` in production deployments to
explicitly prevent console OTP delivery even if debug is accidentally enabled.

The six-digit password-reset OTP is printed to the terminal running Flask, but
only after the submitted contact matches a registered password account. The
terminal message does not include the account's contact information. Do not
enable this mode in production; production environments refuse console OTP
delivery even if the console flag is accidentally set.

Console delivery can also be explicitly disabled by running the app with debug
disabled. If neither local debug mode nor a delivery provider is configured,
password recovery is unavailable and the site displays a configuration error.

## Email (SMTP)

Set these environment variables for SMTP delivery:

- `PAWCONNECT_SMTP_HOST` — SMTP server host.
- `PAWCONNECT_SMTP_PORT` — SMTP port (defaults to `587`).
- `PAWCONNECT_SMTP_FROM` — sender address.
- `PAWCONNECT_SMTP_USERNAME` and `PAWCONNECT_SMTP_PASSWORD` — both set for
  authenticated SMTP, or both omitted for a trusted relay.
- `PAWCONNECT_SMTP_USE_SSL` — set to `true` for implicit TLS (commonly port
  `465`). Otherwise the application uses STARTTLS.

## SMS (Twilio)

Set these environment variables for Twilio SMS delivery:

- `PAWCONNECT_TWILIO_ACCOUNT_SID`
- `PAWCONNECT_TWILIO_AUTH_TOKEN`
- `PAWCONNECT_TWILIO_FROM_NUMBER`

The Twilio account must be allowed to send to the registered destination
(including any trial-account recipient verification requirements).

## Deployment notes

Keep all provider credentials out of source control and configure them in the
deployment environment. `PAWCONNECT_PASSWORD_RESET_PEPPER` can optionally be
set to a strong, random value shared by all application workers; when unset,
the password-reset OTP digest uses the Flask secret key.

OTP codes expire after five minutes, allow at most five incorrect attempts,
and are limited to one send per minute and five sends per account in 24 hours.
Automated tests mock the delivery function and never contact SMTP or Twilio.
