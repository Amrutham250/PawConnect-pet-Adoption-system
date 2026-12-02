import base64
import os
import smtplib
import urllib.error
import urllib.parse
import urllib.request
from email.message import EmailMessage

from flask import current_app, has_app_context


class PasswordResetDeliveryError(Exception):
    pass


def is_password_reset_console_enabled() -> bool:
    if not has_app_context():
        return False

    environments = (
        current_app.config.get("PAWCONNECT_ENV", ""),
        os.environ.get("PAWCONNECT_ENV", ""),
        os.environ.get("FLASK_ENV", ""),
        str(current_app.config.get("ENV", "")),
    )
    normalized_environments = {
        environment.strip().casefold()
        for environment in environments
        if environment.strip()
    }
    if "production" in normalized_environments or "prod" in normalized_environments:
        return False

    return current_app.debug or bool(
        normalized_environments.intersection({"development", "dev", "local"})
    )


def is_password_reset_delivery_configured(method: str) -> bool:
    if is_password_reset_console_enabled():
        return True
    if method == "email":
        smtp_host = os.environ.get("PAWCONNECT_SMTP_HOST", "").strip()
        sender = os.environ.get("PAWCONNECT_SMTP_FROM", "").strip()
        username = os.environ.get("PAWCONNECT_SMTP_USERNAME", "").strip()
        password = os.environ.get("PAWCONNECT_SMTP_PASSWORD", "")
        return bool(smtp_host and sender and (bool(username) == bool(password)))
    if method == "phone":
        return all(
            os.environ.get(key, "").strip()
            for key in (
                "PAWCONNECT_TWILIO_ACCOUNT_SID",
                "PAWCONNECT_TWILIO_AUTH_TOKEN",
                "PAWCONNECT_TWILIO_FROM_NUMBER",
            )
        )
    return False


def send_password_reset_otp(method: str, destination: str, otp: str) -> None:
    if is_password_reset_console_enabled():
        print(
            "PawConnect password-reset OTP generated for development testing.",
            flush=True,
        )
        print(f"OTP: {otp}", flush=True)
    elif method == "email":
        _send_email(destination, otp)
    elif method == "phone":
        _send_sms(destination, otp)
    else:
        raise PasswordResetDeliveryError("Unsupported password recovery delivery method.")


def _send_email(destination: str, otp: str) -> None:
    if not is_password_reset_delivery_configured("email"):
        raise PasswordResetDeliveryError("Email delivery is not configured.")

    message = EmailMessage()
    message["Subject"] = "PawConnect password reset code"
    message["From"] = os.environ["PAWCONNECT_SMTP_FROM"].strip()
    message["To"] = destination
    message.set_content(
        f"Your PawConnect password reset code is {otp}. "
        "It expires in five minutes. If you did not request this, ignore this message."
    )

    try:
        host = os.environ["PAWCONNECT_SMTP_HOST"].strip()
        port = int(os.environ.get("PAWCONNECT_SMTP_PORT", "587"))
        username = os.environ.get("PAWCONNECT_SMTP_USERNAME", "").strip()
        password = os.environ.get("PAWCONNECT_SMTP_PASSWORD", "")
        use_ssl = os.environ.get("PAWCONNECT_SMTP_USE_SSL", "").strip().casefold() in {
            "1",
            "true",
            "yes",
        }
        smtp_class = smtplib.SMTP_SSL if use_ssl else smtplib.SMTP
        with smtp_class(host, port, timeout=10) as smtp:
            if not use_ssl:
                smtp.starttls()
            if username:
                smtp.login(username, password)
            smtp.send_message(message)
    except (OSError, smtplib.SMTPException, ValueError) as error:
        raise PasswordResetDeliveryError("Email delivery failed.") from error


def _send_sms(destination: str, otp: str) -> None:
    if not is_password_reset_delivery_configured("phone"):
        raise PasswordResetDeliveryError("SMS delivery is not configured.")

    account_sid = os.environ["PAWCONNECT_TWILIO_ACCOUNT_SID"].strip()
    auth_token = os.environ["PAWCONNECT_TWILIO_AUTH_TOKEN"]
    sender = os.environ["PAWCONNECT_TWILIO_FROM_NUMBER"].strip()
    if not account_sid.isalnum():
        raise PasswordResetDeliveryError("SMS delivery configuration is invalid.")

    url = f"https://api.twilio.com/2010-04-01/Accounts/{account_sid}/Messages.json"
    payload = urllib.parse.urlencode(
        {
            "From": sender,
            "To": destination,
            "Body": (
                f"Your PawConnect password reset code is {otp}. "
                "It expires in five minutes."
            ),
        }
    ).encode("utf-8")
    credentials = base64.b64encode(f"{account_sid}:{auth_token}".encode("utf-8")).decode("ascii")
    request = urllib.request.Request(
        url,
        data=payload,
        headers={
            "Authorization": f"Basic {credentials}",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            if not 200 <= response.status < 300:
                raise PasswordResetDeliveryError("SMS delivery failed.")
    except (urllib.error.URLError, OSError, ValueError) as error:
        raise PasswordResetDeliveryError("SMS delivery failed.") from error
