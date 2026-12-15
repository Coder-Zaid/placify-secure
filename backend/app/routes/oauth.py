"""
Google & Microsoft OAuth 2.0 Authentication Routes for Students and Teachers.
Uses Python stdlib urllib/json so no extra external dependencies are required.
"""

import datetime
import json
import os
import secrets
import urllib.error
import urllib.parse
import urllib.request
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Header, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from auth_utils import create_access_token, hash_password, verify_access_token
from database import get_db
from models import DBInstructor

router = APIRouter(prefix="/auth/oauth", tags=["oauth"])


def _get_frontend_url() -> str:
    return os.getenv("FRONTEND_URL", "http://localhost:5173").rstrip("/")


def _get_backend_url(request: Request) -> str:
    env_url = os.getenv("BACKEND_URL", "").strip().rstrip("/")
    if env_url:
        return env_url
    return str(request.base_url).rstrip("/")


def _http_post_form(url: str, data: dict) -> dict:
    encoded = urllib.parse.urlencode(data).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=encoded,
        headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _http_get_json(url: str, headers: dict) -> dict:
    req = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _safe_redirect_path(redirect_path: str) -> str:
    if not redirect_path or not redirect_path.startswith("/") or redirect_path.startswith("//"):
        return "/instructor/login"
    return redirect_path


@router.get("/providers")
async def get_oauth_providers():
    """Report which OAuth providers have client credentials configured."""
    return {
        "google": bool(os.getenv("GOOGLE_CLIENT_ID") and os.getenv("GOOGLE_CLIENT_SECRET")),
        "microsoft": bool(os.getenv("MICROSOFT_CLIENT_ID") and os.getenv("MICROSOFT_CLIENT_SECRET")),
    }


@router.get("/session")
async def verify_oauth_session(authorization: Optional[str] = Header(default=None)):
    """Verify an OAuth-issued token and return verified user identity claims."""
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Missing Bearer token.")
    token = authorization.split(" ", 1)[1].strip()
    claims = verify_access_token(token)
    return {
        "authenticated": True,
        "role": claims.get("role"),
        "name": claims.get("name"),
        "email": claims.get("email"),
        "provider": claims.get("provider"),
    }


def _issue_identity_redirect(
    db: Session,
    email: str,
    name: str,
    provider: str,
    role: str,
    redirect_path: str,
) -> RedirectResponse:
    frontend_url = _get_frontend_url()
    clean_email = email.strip().lower()
    clean_name = (name or clean_email.split("@")[0]).strip()

    if role == "student":
        token = create_access_token(
            {
                "sub": f"student:{clean_email}",
                "email": clean_email,
                "name": clean_name,
                "role": "student",
                "provider": provider,
            }
        )
        sep = "&" if "?" in redirect_path else "?"
        return RedirectResponse(f"{frontend_url}{redirect_path}{sep}oauth_token={urllib.parse.quote(token)}")

    # Instructor / Teacher login flow
    admin_email = os.getenv("ADMIN_EMAIL", "admin@woxsen.edu.in").strip().lower()
    if clean_email == admin_email:
        token = create_access_token(
            {
                "sub": "admin",
                "email": clean_email,
                "name": clean_name,
                "role": "admin",
                "provider": provider,
            }
        )
        return RedirectResponse(f"{frontend_url}/instructor/login?oauth_token={urllib.parse.quote(token)}")

    instructor = db.query(DBInstructor).filter(DBInstructor.email == clean_email).first()
    if not instructor:
        instructor = DBInstructor(
            name=clean_name,
            email=clean_email,
            password_hash=hash_password(secrets.token_urlsafe(32)),
            role="instructor",
            is_approved=False,
            created_at=datetime.datetime.utcnow(),
        )
        db.add(instructor)
        db.commit()
        db.refresh(instructor)
        return RedirectResponse(
            f"{frontend_url}/instructor/login?oauth_error=pending_approval&email={urllib.parse.quote(clean_email)}"
        )

    if not instructor.is_approved:
        return RedirectResponse(
            f"{frontend_url}/instructor/login?oauth_error=pending_approval&email={urllib.parse.quote(clean_email)}"
        )

    token = create_access_token(
        {
            "sub": str(instructor.id),
            "email": instructor.email,
            "name": instructor.name,
            "role": instructor.role,
            "provider": provider,
        }
    )
    return RedirectResponse(f"{frontend_url}/instructor/login?oauth_token={urllib.parse.quote(token)}")


# ---------------------------------------------------------------------------
# GOOGLE OAUTH 2.0
# ---------------------------------------------------------------------------

@router.get("/google/login")
async def google_login(
    request: Request,
    role: str = "instructor",
    redirect_path: str = "/instructor/login",
):
    client_id = os.getenv("GOOGLE_CLIENT_ID")
    client_secret = os.getenv("GOOGLE_CLIENT_SECRET")
    if not client_id or not client_secret:
        raise HTTPException(
            status_code=503,
            detail="Google OAuth is not configured. Set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET.",
        )

    safe_role = "student" if role == "student" else "instructor"
    safe_path = _safe_redirect_path(redirect_path)
    state = create_access_token({"role": safe_role, "redirect_path": safe_path, "nonce": secrets.token_hex(8)}, expires_in=600)
    callback_url = f"{_get_backend_url(request)}/auth/oauth/google/callback"

    params = urllib.parse.urlencode(
        {
            "client_id": client_id,
            "redirect_uri": callback_url,
            "response_type": "code",
            "scope": "openid email profile",
            "state": state,
            "access_type": "online",
            "prompt": "select_account",
        }
    )
    return RedirectResponse(f"https://accounts.google.com/o/oauth2/v2/auth?{params}")


@router.get("/google/callback")
async def google_callback(
    request: Request,
    code: Optional[str] = None,
    state: Optional[str] = None,
    error: Optional[str] = None,
    db: Session = Depends(get_db),
):
    frontend_url = _get_frontend_url()
    if error or not code or not state:
        return RedirectResponse(f"{frontend_url}/instructor/login?oauth_error={urllib.parse.quote(error or 'cancelled')}")

    state_claims = verify_access_token(state)
    role = state_claims.get("role", "instructor")
    redirect_path = _safe_redirect_path(state_claims.get("redirect_path", "/instructor/login"))

    client_id = os.getenv("GOOGLE_CLIENT_ID")
    client_secret = os.getenv("GOOGLE_CLIENT_SECRET")
    callback_url = f"{_get_backend_url(request)}/auth/oauth/google/callback"

    try:
        token_data = _http_post_form(
            "https://oauth2.googleapis.com/token",
            {
                "code": code,
                "client_id": client_id,
                "client_secret": client_secret,
                "redirect_uri": callback_url,
                "grant_type": "authorization_code",
            },
        )
        access_token = token_data.get("access_token")
        if not access_token:
            raise ValueError("Missing Google access_token")

        userinfo = _http_get_json(
            "https://www.googleapis.com/oauth2/v3/userinfo",
            {"Authorization": f"Bearer {access_token}"},
        )
        email = userinfo.get("email")
        name = userinfo.get("name") or email
        if not email:
            raise ValueError("Google account did not return an email address")

        return _issue_identity_redirect(db, email, name, "google", role, redirect_path)
    except Exception as exc:
        target = redirect_path if role == "student" else "/instructor/login"
        sep = "&" if "?" in target else "?"
        return RedirectResponse(f"{frontend_url}{target}{sep}oauth_error={urllib.parse.quote(str(exc))}")


# ---------------------------------------------------------------------------
# MICROSOFT ENTRA ID / OAUTH 2.0
# ---------------------------------------------------------------------------

@router.get("/microsoft/login")
async def microsoft_login(
    request: Request,
    role: str = "instructor",
    redirect_path: str = "/instructor/login",
):
    client_id = os.getenv("MICROSOFT_CLIENT_ID")
    client_secret = os.getenv("MICROSOFT_CLIENT_SECRET")
    tenant_id = os.getenv("MICROSOFT_TENANT_ID", "common").strip() or "common"
    if not client_id or not client_secret:
        raise HTTPException(
            status_code=503,
            detail="Microsoft OAuth is not configured. Set MICROSOFT_CLIENT_ID and MICROSOFT_CLIENT_SECRET.",
        )

    safe_role = "student" if role == "student" else "instructor"
    safe_path = _safe_redirect_path(redirect_path)
    state = create_access_token({"role": safe_role, "redirect_path": safe_path, "nonce": secrets.token_hex(8)}, expires_in=600)
    callback_url = f"{_get_backend_url(request)}/auth/oauth/microsoft/callback"

    params = urllib.parse.urlencode(
        {
            "client_id": client_id,
            "response_type": "code",
            "redirect_uri": callback_url,
            "response_mode": "query",
            "scope": "openid email profile User.Read",
            "state": state,
            "prompt": "select_account",
        }
    )
    return RedirectResponse(f"https://login.microsoftonline.com/{tenant_id}/oauth2/v2.0/authorize?{params}")


@router.get("/microsoft/callback")
async def microsoft_callback(
    request: Request,
    code: Optional[str] = None,
    state: Optional[str] = None,
    error: Optional[str] = None,
    db: Session = Depends(get_db),
):
    frontend_url = _get_frontend_url()
    if error or not code or not state:
        return RedirectResponse(f"{frontend_url}/instructor/login?oauth_error={urllib.parse.quote(error or 'cancelled')}")

    state_claims = verify_access_token(state)
    role = state_claims.get("role", "instructor")
    redirect_path = _safe_redirect_path(state_claims.get("redirect_path", "/instructor/login"))

    client_id = os.getenv("MICROSOFT_CLIENT_ID")
    client_secret = os.getenv("MICROSOFT_CLIENT_SECRET")
    tenant_id = os.getenv("MICROSOFT_TENANT_ID", "common").strip() or "common"
    callback_url = f"{_get_backend_url(request)}/auth/oauth/microsoft/callback"

    try:
        token_data = _http_post_form(
            f"https://login.microsoftonline.com/{tenant_id}/oauth2/v2.0/token",
            {
                "client_id": client_id,
                "client_secret": client_secret,
                "code": code,
                "redirect_uri": callback_url,
                "grant_type": "authorization_code",
                "scope": "openid email profile User.Read",
            },
        )
        access_token = token_data.get("access_token")
        if not access_token:
            raise ValueError("Missing Microsoft access_token")

        profile = _http_get_json(
            "https://graph.microsoft.com/v1.0/me",
            {"Authorization": f"Bearer {access_token}"},
        )
        email = profile.get("mail") or profile.get("userPrincipalName")
        name = profile.get("displayName") or email
        if not email:
            raise ValueError("Microsoft account did not return an email address")

        return _issue_identity_redirect(db, email, name, "microsoft", role, redirect_path)
    except Exception as exc:
        target = redirect_path if role == "student" else "/instructor/login"
        sep = "&" if "?" in target else "?"
        return RedirectResponse(f"{frontend_url}{target}{sep}oauth_error={urllib.parse.quote(str(exc))}")
