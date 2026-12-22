import secrets
import hashlib
from typing import Literal
from pydantic import BaseModel, Field, SecretStr
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import func, select, update
from ..reservations import lock_writes
from sqlalchemy.orm import Session

from .. import config
from ..database import get_db
from ..models import TesterAccess, CommuterProfile, DriverProfile, OtpCode, Role, User
from ..schemas import LoginIn, OtpRequest, RegisterIn
from ..security import (require_role, bearer, current_user, generate_otp, hash_otp, issue_token, normalise_phone,
                        revoke_session, verify_otp_hash)

router = APIRouter(prefix="/api/auth", tags=["auth"])


def user_dto(u: User) -> dict:
    onboarded = u.onboarding_complete
    if u.role == Role.driver:
        onboarded = onboarded and u.driver_profile.city == "Noida"
    if u.role == Role.commuter:
        onboarded = onboarded and u.commuter_profile.city == "Noida"
    return {"id": u.id, "full_name": u.full_name, "phone": u.phone, "email": u.email, "role": u.role.value,
            "onboarding_complete": onboarded, "is_demo": u.is_demo}


class Invitation(BaseModel):
    account: str = Field(max_length=20)
    key: SecretStr = Field(max_length=256)


@router.post("/invitation")
def invitation(body: Invitation, db: Session = Depends(get_db)):
    if not config.CLOUD_DEMO:
        raise HTTPException(404, "Unavailable")
    from ..demo import POOL_RIDERS
    accounts = {name: (Role.commuter, f"+91900000030{i}")
                for i, (name, *_) in enumerate(POOL_RIDERS, 1)}
    accounts.update(driver=(Role.driver, "+919000000401"), admin=(Role.admin, normalise_phone(config.ADMIN_PHONE)))
    role, phone = accounts.get(body.account, (Role.commuter, ""))
    supplied = body.key.get_secret_value().encode()
    if not secrets.compare_digest(supplied, config.DEMO_KEYS[role.value].encode()) or not phone:
        raise HTTPException(401, "Invalid invitation.")
    user = db.scalar(select(User).where(User.phone == phone, User.role == role, User.is_active.is_(True),
                                       User.is_demo == (role != Role.admin)))
    if not user:
        raise HTTPException(401, "Invalid invitation.")
    token, exp = issue_token(db, user)
    return {"token": token, "expires_at": exp.isoformat(), "user": user_dto(user)}


@router.post("/request-otp")
def request_otp(body: OtpRequest, db: Session = Depends(get_db)):
    if config.HOSTED or not config.OTP_TEST_MODE:
        raise HTTPException(503, "SMS delivery is not configured.")
    phone = normalise_phone(body.phone)
    lock_writes(db)
    exists = db.scalar(select(User.id).where(User.phone == phone)) is not None
    if body.purpose == "register" and exists:
        raise HTTPException(409, "This number already has an account. Sign in instead.")
    if body.purpose == "login" and not exists:
        raise HTTPException(404, "No account found for this number. Create one first.")
    window = datetime.now(timezone.utc) - timedelta(minutes=10)
    recent = db.scalar(select(func.count(OtpCode.id)).where(OtpCode.phone == phone, OtpCode.created_at > window))
    if recent >= 5:
        raise HTTPException(429, "Too many codes requested. Wait a few minutes and try again.")
    db.execute(update(OtpCode).where(OtpCode.phone==phone, OtpCode.purpose==body.purpose,
                                     OtpCode.consumed.is_(False)).values(consumed=True))
    code = generate_otp()
    db.add(OtpCode(phone=phone, code_hash=hash_otp(phone, code), purpose=body.purpose,
                   expires_at=datetime.now(timezone.utc) + timedelta(minutes=config.OTP_TTL_MINUTES)))
    db.commit()
    resp = {"sent": True, "phone": phone, "expires_in_seconds": config.OTP_TTL_MINUTES * 60,
            "test_mode": config.OTP_TEST_MODE}
    if config.OTP_TEST_MODE and not config.HOSTED:
        # TEST MODE ONLY: no SMS provider is configured, so the code is returned here. Clearly labelled in the UI.
        resp["test_otp"] = code
        resp["notice"] = "TEST OTP: no SMS provider is configured. This code is shown only in test mode."
    # Real mode: hand `code` to the SMS provider here. It is never returned.
    return resp


def _consume_otp(db: Session, phone: str, code: str, purpose: str) -> None:
    otp = db.scalar(select(OtpCode).where(OtpCode.phone == phone, OtpCode.purpose == purpose,
                                          OtpCode.consumed.is_(False)).order_by(OtpCode.created_at.desc()))
    if not otp:
        raise HTTPException(400, "Request a new code first.")
    expires = otp.expires_at if otp.expires_at.tzinfo else otp.expires_at.replace(tzinfo=timezone.utc)
    if expires < datetime.now(timezone.utc):
        raise HTTPException(400, "This code has expired. Request a new one.")
    if otp.attempts >= config.OTP_MAX_ATTEMPTS:
        raise HTTPException(429, "Too many wrong attempts. Request a new code.")
    otp.attempts += 1
    if not verify_otp_hash(phone, code, otp.code_hash):
        db.commit()
        raise HTTPException(400, "That code is not correct.")
    otp.consumed = True


@router.post("/register")
def register(body: RegisterIn, db: Session = Depends(get_db)):
    phone = normalise_phone(body.phone)
    lock_writes(db)
    if db.scalar(select(User.id).where(User.phone == phone)):
        raise HTTPException(409, "This number already has an account. Sign in instead.")
    if body.email and db.scalar(select(User.id).where(User.email == body.email)):
        raise HTTPException(409, "This email is already used by another account.")
    _consume_otp(db, phone, body.otp, "register")
    role = Role(body.role)
    user = User(phone=phone, email=body.email, full_name=body.full_name.strip(), role=role, phone_verified=True,
                last_login_at=datetime.now(timezone.utc))
    db.add(user)
    db.flush()
    if role == Role.commuter:
        db.add(CommuterProfile(user_id=user.id, city="Noida"))
    else:
        db.add(DriverProfile(user_id=user.id, city="Noida"))
    db.commit()
    token, exp = issue_token(db, user)
    return {"token": token, "expires_at": exp.isoformat(), "user": user_dto(user)}


@router.post("/login")
def login(body: LoginIn, db: Session = Depends(get_db)):
    phone = normalise_phone(body.phone)
    lock_writes(db)
    user = db.scalar(select(User).where(User.phone == phone))
    if not user:
        raise HTTPException(404, "No account found for this number. Create one first.")
    if not user.is_active:
        raise HTTPException(403, "This account is suspended. Contact support.")
    _consume_otp(db, phone, body.otp, "login")
    user.last_login_at = datetime.now(timezone.utc)
    db.commit()
    token, exp = issue_token(db, user)
    return {"token": token, "expires_at": exp.isoformat(), "user": user_dto(user)}


@router.post("/logout")
def logout(creds: HTTPAuthorizationCredentials | None = Depends(bearer), db: Session = Depends(get_db),
           _: User = Depends(current_user)):
    revoke_session(db, creds.credentials)
    return {"ok": True}


@router.get("/me")
def me(user: User = Depends(current_user)):
    return user_dto(user)


class Grant(BaseModel):
    phone: str = Field(max_length=24)
    role: Literal["commuter", "driver"]


class Credentials(BaseModel):
    phone: str = Field(max_length=24)
    password: SecretStr = Field(min_length=12, max_length=128)


class Redemption(Grant, Credentials):
    full_name: str = Field(min_length=2, max_length=120)
    invitation: SecretStr = Field(max_length=96)


def _digest(code):
    return hashlib.sha256(code.encode()).hexdigest()


def _password(value, salt):
    digest = hashlib.pbkdf2_hmac("sha256", value.get_secret_value().encode(), salt.encode(), 600_000)
    return salt + ":" + digest.hex()


@router.post("/invites")
def invite(body: Grant, admin=Depends(require_role(Role.admin)), db=Depends(get_db)):
    phone = normalise_phone(body.phone)
    lock_writes(db)
    if db.scalar(select(User.id).where(User.phone == phone)):
        raise HTTPException(409, "This number already has an account.")
    grant = db.get(TesterAccess, phone) or TesterAccess(phone=phone)
    code = secrets.token_urlsafe(32)
    grant.role, grant.issuer = Role(body.role), admin.id
    grant.invitation_hash = _digest(code)
    grant.expires_at = datetime.now(timezone.utc) + timedelta(hours=24)
    db.add(grant)
    db.commit()
    return {"invitation": code, "expires_at": grant.expires_at}


@router.post("/redeem")
def redeem(body: Redemption, db=Depends(get_db)):
    phone = normalise_phone(body.phone)
    name = body.full_name.strip()
    if len(name) < 2 or len(body.password.get_secret_value().strip()) < 12:
        raise HTTPException(422, "Enter a name and a password of at least 12 characters.")
    code = _digest(body.invitation.get_secret_value().strip())

    def validate():
        grant = db.get(TesterAccess, phone)
        if (not grant or grant.role.value != body.role or grant.user_id or
                not secrets.compare_digest(grant.invitation_hash or "", code) or
                (grant.expires_at if grant.expires_at.tzinfo else grant.expires_at.replace(tzinfo=timezone.utc)) <= datetime.now(timezone.utc) or
                not db.get(User, grant.issuer).is_active):
            raise HTTPException(403, "Invitation invalid, expired or already used.")
        return grant

    validate()
    db.rollback()
    hashed = _password(body.password, secrets.token_hex(16))
    lock_writes(db)
    grant = validate()
    if db.scalar(select(User.id).where(User.phone == phone)):
        raise HTTPException(409, "This number is already registered.")
    user = User(phone=phone, full_name=name, role=grant.role, phone_verified=False,
                is_demo=False, last_login_at=datetime.now(timezone.utc))
    db.add(user)
    db.flush()
    profile = DriverProfile if grant.role == Role.driver else CommuterProfile
    db.add(profile(user_id=user.id, city="Noida"))
    grant.user_id, grant.password_hash, grant.invitation_hash = user.id, hashed, None
    token, exp = issue_token(db, user)
    return {"token": token, "expires_at": exp.isoformat(), "user": user_dto(user)}


@router.post("/password")
def password_login(body: Credentials, db=Depends(get_db)):
    phone = normalise_phone(body.phone)
    grant = db.get(TesterAccess, phone)
    stored = grant.password_hash if grant and grant.password_hash else ""
    db.rollback()
    candidate = _password(body.password, stored.partition(":")[0] or "0"*32)
    if not secrets.compare_digest(candidate, stored):
        raise HTTPException(401, "Incorrect phone or password.")
    user = db.get(User, grant.user_id)
    if not user or user.role != grant.role or user.role == Role.admin or user.phone != phone or user.is_demo or not user.is_active:
        raise HTTPException(401, "Account unavailable.")
    user.last_login_at = datetime.now(timezone.utc)
    token, exp = issue_token(db, user)
    return {"token": token, "expires_at": exp.isoformat(), "user": user_dto(user)}
