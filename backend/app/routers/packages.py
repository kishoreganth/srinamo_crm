from decimal import Decimal
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.dependencies import get_current_user, require_admin
from app.models import Booking, DayPackage
from app.validation import PositiveMoney, RequiredText
from app.serialize import row_to_dict

router = APIRouter(prefix="/api/packages", tags=["Day packages"])


class PackageBody(BaseModel):
    name: RequiredText
    pricePerPerson: PositiveMoney
    startsAt: RequiredText
    endsAt: RequiredText
    includes: str = ""
    sortOrder: int = 0
    isActive: bool = True


async def _name_taken(db: AsyncSession, name: str, exclude_id: Optional[str] = None) -> bool:
    stmt = select(DayPackage.id).where(func.lower(DayPackage.name) == name.lower())
    if exclude_id:
        stmt = stmt.where(DayPackage.id != exclude_id)
    return (await db.execute(stmt.limit(1))).first() is not None


@router.post("", dependencies=[Depends(require_admin)])
async def create_package(body: PackageBody, db: AsyncSession = Depends(get_db)):
    name = body.name.strip()
    if await _name_taken(db, name):
        raise HTTPException(409, "A package with this name already exists")
    package = DayPackage(
        name=name,
        pricePerPerson=Decimal(str(body.pricePerPerson)),
        startsAt=body.startsAt.strip(),
        endsAt=body.endsAt.strip(),
        includes=body.includes.strip(),
        sortOrder=body.sortOrder,
        isActive=body.isActive,
    )
    db.add(package)
    await db.commit()
    await db.refresh(package)
    return row_to_dict(package, rels=set())


@router.delete("/{package_id}", dependencies=[Depends(require_admin)])
async def delete_package(package_id: str, db: AsyncSession = Depends(get_db)):
    """Delete an unused package. A package on any booking is hidden instead, so old bills keep their name."""
    package = await db.get(DayPackage, package_id)
    if not package:
        raise HTTPException(404, "Package not found")
    used = (await db.execute(select(Booking.id).where(Booking.packageId == package_id).limit(1))).first()
    if used:
        package.isActive = False
        await db.commit()
        return {"deleted": False, "hidden": True}
    await db.delete(package)
    await db.commit()
    return {"deleted": True, "hidden": False}


@router.get("")
async def list_packages(all: int = Query(0), user=Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Active packages for the booking screen. Settings asks for all=1 to see hidden ones too (admin only)."""
    stmt = select(DayPackage).order_by(DayPackage.sortOrder.asc(), DayPackage.pricePerPerson.asc())
    if not all or getattr(user, "role", None) != "ADMIN":
        stmt = stmt.where(DayPackage.isActive == True)
    result = await db.execute(stmt)
    return [row_to_dict(p, rels=set()) for p in result.scalars().all()]


@router.patch("/{package_id}", dependencies=[Depends(require_admin)])
async def update_package(package_id: str, body: PackageBody, db: AsyncSession = Depends(get_db)):
    package = await db.get(DayPackage, package_id)
    if not package:
        raise HTTPException(404, "Package not found")
    if await _name_taken(db, body.name.strip(), exclude_id=package_id):
        raise HTTPException(409, "A package with this name already exists")
    package.name = body.name.strip()
    package.pricePerPerson = Decimal(str(body.pricePerPerson))
    package.startsAt = body.startsAt.strip()
    package.endsAt = body.endsAt.strip()
    package.includes = body.includes.strip()
    package.sortOrder = body.sortOrder
    package.isActive = body.isActive
    await db.commit()
    await db.refresh(package)
    return row_to_dict(package, rels=set())
