from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app import crud
from app.api.deps import get_current_active_user, get_current_superuser, get_db
from app.models.user import User
from app.schemas.tag import TagCreate, TagRead

router = APIRouter(prefix="/tags", tags=["tags"])


@router.get("/", response_model=list[TagRead])
async def list_tags(
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_active_user),
):
    return await crud.tag.get_multi(db, limit=200)


@router.post("/", response_model=TagRead, status_code=status.HTTP_201_CREATED)
async def create_tag(
    tag_in: TagCreate,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_active_user),
):
    existing = await crud.tag.get_by_name(db, name=tag_in.name)
    if existing:
        raise HTTPException(status_code=409, detail="Tag with this name already exists")
    return await crud.tag.create(db, obj_in=tag_in)


@router.delete("/{tag_id}", status_code=status.HTTP_204_NO_CONTENT,
               dependencies=[Depends(get_current_superuser)])
async def delete_tag(tag_id: int, db: AsyncSession = Depends(get_db)):
    tag = await crud.tag.get(db, id=tag_id)
    if not tag:
        raise HTTPException(status_code=404, detail="Tag not found")
    await crud.tag.remove(db, id=tag_id)
