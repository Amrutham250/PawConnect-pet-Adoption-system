import hmac
import secrets

from flask import session


def generate_csrf_token() -> str:
	token = session.get("_csrf_token")
	if not token:
		token = secrets.token_urlsafe(32)
		session["_csrf_token"] = token
	return token


def validate_csrf_token(token: str | None) -> bool:
	expected = session.get("_csrf_token")
	return bool(expected and token and hmac.compare_digest(expected, token))
