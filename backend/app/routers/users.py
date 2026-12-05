import bcrypt
from fastapi import APIRouter, Depends, HTTPException
from typing import Optional
from pydantic import BaseModel, EmailStr, Field
from enum import Enum
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.database import get_db
from app.models import User
from app.dependencies import require_admin
from app.services.audit import record_audit

# Admin sets every password. Reception cannot change any password, including its own.
Password = Field(min_length=8, max_length=128)
from app.serialize import row_to_dict


class UserRole(str, Enum):
    ADMIN = "ADMIN"
    RECEPTIONIST = "RECEPTIONIST"


class CreateUserRequest(BaseModel):
    name: str
    email: EmailStr
    password: str = Password
    role: UserRole


class UpdateUserRequest(BaseModel):
    name: Optional[str] = None
    email: Optional[EmailStr] = None
    password: Optional[str] = Field(default=None, min_length=8, max_length=128)
    role: Optional[UserRole] = None


class SetPasswordRequest(BaseModel):
    password: str = Password


router = APIRouter(prefix="/api/users", tags=["Users"])


async def _other_active_admins(db: AsyncSession, exclude_id: str) -> int:
    from sqlalchemy import func, select
    q = await db.execute(
        select(func.count()).select_from(User).where(User.role == "ADMIN", User.isActive == True, User.id != exclude_id)
    )
    return int(q.scalar() or 0)


@router.post("", dependencies=[Depends(require_admin)])
async def create_user(body: CreateUserRequest, db: AsyncSession = Depends(get_db)):
    existing = await db.execute(select(User).where(User.email == body.email))
    if existing.scalar_one_or_none():
        raise HTTPException(409, "User with this email already exists")
    password_hash = bcrypt.hashpw(body.password.encode(), bcrypt.gensalt()).decode()
    user = User(name=body.name, email=body.email, passwordHash=password_hash, role=body.role)
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return {"id": user.id, "name": user.name, "email": user.email, "role": user.role, "isActive": user.isActive, "createdAt": user.createdAt.isoformat() if user.createdAt else None}


@router.get("", dependencies=[Depends(require_admin)])
async def get_users(db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(User).order_by(User.createdAt.desc()))
    users = result.scalars().all()
    return [
        {"id": u.id, "name": u.name, "email": u.email, "role": u.role, "isActive": u.isActive, "createdAt": u.createdAt.isoformat() if u.createdAt else None}
        for u in users
    ]


@router.get("/{id}", dependencies=[Depends(require_admin)])
async def get_user(id: str, db: AsyncSession = Depends(get_db)):
    user = await db.get(User, id)
    if not user:
        raise HTTPException(404, "User not found")
    return {"id": user.id, "name": user.name, "email": user.email, "role": user.role, "isActive": user.isActive, "createdAt": user.createdAt.isoformat() if user.createdAt else None, "updatedAt": user.updatedAt.isoformat() if user.updatedAt else None}


def _hash(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


@router.post("/{id}/password")
async def set_password(id: str, body: SetPasswordRequest, admin=Depends(require_admin), db: AsyncSession = Depends(get_db)):
    """Admin sets a new password for any staff account, their own included."""
    user = await db.get(User, id)
    if not user:
        raise HTTPException(404, "User not found")
    user.passwordHash = _hash(body.password)
    await record_audit(db, user_id=admin.id, action="PASSWORD", entity="User", entity_id=user.id, detail=f"Password set for {user.email}")
    await db.commit()
    return {"ok": True}


@router.patch("/{id}/activate")
async def activate_user(id: str, admin=Depends(require_admin), db: AsyncSession = Depends(get_db)):
    user = await db.get(User, id)
    if not user:
        raise HTTPException(404, "User not found")
    user.isActive = True
    await record_audit(db, user_id=admin.id, action="ACTIVATE", entity="User", entity_id=user.id, detail=user.email)
    await db.commit()
    return {"id": user.id, "name": user.name, "email": user.email, "role": user.role, "isActive": user.isActive}


@router.patch("/{id}", dependencies=[Depends(require_admin)])
async def update_user(id: str, body: UpdateUserRequest, db: AsyncSession = Depends(get_db)):
    user = await db.get(User, id)
    if not user:
        raise HTTPException(404, "User not found")
    current_role = user.role.value if hasattr(user.role, "value") else user.role
    new_role = body.role.value if hasattr(body.role, "value") else body.role
    if body.role and current_role == "ADMIN" and new_role != "ADMIN" and await _other_active_admins(db, user.id) == 0:
        raise HTTPException(400, "This is the last active admin. Make someone else an admin first.")
    if body.name:
        user.name = body.name
    if body.email:
        user.email = body.email
    if body.role:
        user.role = body.role
    if body.password:
        user.passwordHash = bcrypt.hashpw(body.password.encode(), bcrypt.gensalt()).decode()
    await db.commit()
    await db.refresh(user)
    return {"id": user.id, "name": user.name, "email": user.email, "role": user.role, "isActive": user.isActive}


@router.patch("/{id}/deactivate")
async def deactivate_user(id: str, user=Depends(require_admin), db: AsyncSession = Depends(get_db)):
    target = await db.get(User, id)
    if not target:
        raise HTTPException(404, "User not found")
    if target.id == user.id:
        raise HTTPException(400, "You cannot deactivate your own account")
    target_role = target.role.value if hasattr(target.role, "value") else target.role
    if target_role == "ADMIN" and await _other_active_admins(db, target.id) == 0:
        raise HTTPException(400, "This is the last active admin. Make someone else an admin first.")
    target.isActive = False
    from app.services.audit import record_audit
    await record_audit(db, user_id=getattr(user, "id", None), action="DEACTIVATE", entity="User", entity_id=target.id, detail=target.email)
    await db.commit()
    await db.refresh(target)
    return row_to_dict(target)
