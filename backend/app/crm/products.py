"""Product catalogue, variants and quantity price tiers."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import func, or_, select, true
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import record
from app.auth.identity import Identity
from app.common.pagination import MAX_LIMIT, page, paginate
from app.common.patch import PatchModel
from app.common.search import contains_pattern
from app.db.models import PriceList, Product, ProductVariant
from app.db.session import Database
from app.deps import get_db, require

router = APIRouter(prefix="/v1/products", tags=["products"])


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ProductCreate(_In):
    sku: str | None = Field(default=None, max_length=64)
    name: str = Field(min_length=2, max_length=160)
    description: str | None = Field(default=None, max_length=4000)
    unit: str = Field(default="piece", min_length=1, max_length=32)
    attributes: dict[str, Any] = Field(default_factory=dict)


class ProductPatch(PatchModel):
    not_nullable = ("name", "unit", "attributes", "active")
    sku: str | None = Field(default=None, max_length=64)
    name: str | None = Field(default=None, min_length=2, max_length=160)
    description: str | None = Field(default=None, max_length=4000)
    unit: str | None = Field(default=None, min_length=1, max_length=32)
    attributes: dict[str, Any] | None = None
    active: bool | None = None


class ProductOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    sku: str | None
    name: str
    description: str | None
    unit: str
    active: bool
    attributes: dict[str, Any]
    created_at: datetime
    updated_at: datetime


class ProductPage(BaseModel):
    items: list[ProductOut]
    next_cursor: str | None


class VariantCreate(_In):
    sku: str | None = Field(default=None, max_length=64)
    name: str = Field(min_length=1, max_length=160)
    attributes: dict[str, Any] = Field(default_factory=dict)


class VariantPatch(PatchModel):
    not_nullable = ("name", "attributes", "active")
    sku: str | None = Field(default=None, max_length=64)
    name: str | None = Field(default=None, min_length=1, max_length=160)
    attributes: dict[str, Any] | None = None
    active: bool | None = None


class VariantOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    product_id: uuid.UUID
    sku: str | None
    name: str
    attributes: dict[str, Any]
    active: bool


class PriceCreate(_In):
    variant_id: uuid.UUID | None = None
    min_quantity: Decimal = Field(default=Decimal(1), gt=0, max_digits=14, decimal_places=3)
    max_quantity: Decimal | None = Field(default=None, gt=0, max_digits=14, decimal_places=3)
    unit_price: Decimal = Field(ge=0, max_digits=14, decimal_places=2)
    currency: str = Field(default="INR", pattern=r"^[A-Z]{3}$")
    valid_from: datetime | None = None
    valid_until: datetime | None = None

    @model_validator(mode="after")
    def _ranges(self) -> "PriceCreate":
        if self.max_quantity is not None and self.max_quantity < self.min_quantity:
            raise ValueError("max_quantity must be >= min_quantity")
        if self.valid_from and self.valid_until and self.valid_until <= self.valid_from:
            raise ValueError("valid_until must be after valid_from")
        return self


class PriceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    product_id: uuid.UUID
    variant_id: uuid.UUID | None
    min_quantity: Decimal
    max_quantity: Decimal | None
    unit_price: Decimal
    currency: str
    valid_from: datetime | None
    valid_until: datetime | None


class PriceList_(BaseModel):
    items: list[PriceOut]


class VariantList(BaseModel):
    items: list[VariantOut]


async def _get_product(session: AsyncSession, product_id: uuid.UUID) -> Product:
    # RLS limits this to the caller's tenant; another tenant's id looks like "not found".
    product = await session.get(Product, product_id)
    if product is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Product not found")
    return product


def _sku_conflict() -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, "SKU or name already used in this workspace")


@router.get("", response_model=ProductPage)
async def list_products(
    q: str | None = Query(default=None, max_length=120),
    active_only: bool = True,
    limit: int = Query(default=20, ge=1, le=MAX_LIMIT),
    cursor: str | None = None,
    identity: Identity = Depends(require("crm:read")),
    db: Database = Depends(get_db),
) -> ProductPage:
    stmt = select(Product)
    if active_only:
        stmt = stmt.where(Product.active.is_(True))
    if q:
        like = contains_pattern(q)
        stmt = stmt.where(
            or_(Product.name.ilike(like, escape="\\"), Product.sku.ilike(like, escape="\\"))
        )
    async with db.for_identity(identity) as session:
        rows = list((await session.scalars(paginate(stmt, Product, cursor, limit))).all())
    items, nxt = page(rows, limit)
    return ProductPage(items=[ProductOut.model_validate(r) for r in items], next_cursor=nxt)


@router.post("", response_model=ProductOut, status_code=status.HTTP_201_CREATED)
async def create_product(
    data: ProductCreate,
    identity: Identity = Depends(require("products:write")),
    db: Database = Depends(get_db),
) -> Product:
    try:
        async with db.for_identity(identity) as session:
            product = Product(tenant_id=identity.tenant_id, **data.model_dump())
            session.add(product)
            await session.flush()
            await record(
                session, identity, "product.create", resource_type="product", resource_id=product.id
            )
            await session.refresh(product)
    except IntegrityError:
        raise _sku_conflict() from None
    return product


@router.get("/{product_id}", response_model=ProductOut)
async def get_product(
    product_id: uuid.UUID,
    identity: Identity = Depends(require("crm:read")),
    db: Database = Depends(get_db),
) -> Product:
    async with db.for_identity(identity) as session:
        return await _get_product(session, product_id)


@router.patch("/{product_id}", response_model=ProductOut)
async def patch_product(
    product_id: uuid.UUID,
    data: ProductPatch,
    identity: Identity = Depends(require("products:write")),
    db: Database = Depends(get_db),
) -> Product:
    try:
        async with db.for_identity(identity) as session:
            product = await _get_product(session, product_id)
            changes = data.model_dump(exclude_unset=True)
            for key, value in changes.items():
                setattr(product, key, value)
            await session.flush()
            await record(
                session,
                identity,
                "product.update",
                resource_type="product",
                resource_id=product_id,
                metadata={"fields": sorted(changes)},
            )
            await session.refresh(product)
    except IntegrityError:
        raise _sku_conflict() from None
    return product


@router.delete("/{product_id}", status_code=status.HTTP_204_NO_CONTENT)
async def archive_product(
    product_id: uuid.UUID,
    identity: Identity = Depends(require("products:write")),
    db: Database = Depends(get_db),
) -> Response:
    async with db.for_identity(identity) as session:
        product = await _get_product(session, product_id)
        product.active = False
        await record(
            session, identity, "product.archive", resource_type="product", resource_id=product_id
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---------------------------------------------------------------- variants


@router.get("/{product_id}/variants", response_model=VariantList)
async def list_variants(
    product_id: uuid.UUID,
    identity: Identity = Depends(require("crm:read")),
    db: Database = Depends(get_db),
) -> VariantList:
    async with db.for_identity(identity) as session:
        await _get_product(session, product_id)
        rows = (
            await session.scalars(
                select(ProductVariant)
                .where(ProductVariant.product_id == product_id)
                .order_by(ProductVariant.name)
            )
        ).all()
    return VariantList(items=[VariantOut.model_validate(r) for r in rows])


@router.post(
    "/{product_id}/variants", response_model=VariantOut, status_code=status.HTTP_201_CREATED
)
async def create_variant(
    product_id: uuid.UUID,
    data: VariantCreate,
    identity: Identity = Depends(require("products:write")),
    db: Database = Depends(get_db),
) -> ProductVariant:
    try:
        async with db.for_identity(identity) as session:
            await _get_product(session, product_id)
            variant = ProductVariant(
                tenant_id=identity.tenant_id, product_id=product_id, **data.model_dump()
            )
            session.add(variant)
            await session.flush()
            await record(
                session,
                identity,
                "product_variant.create",
                resource_type="product_variant",
                resource_id=variant.id,
            )
    except IntegrityError:
        raise _sku_conflict() from None
    return variant


@router.patch("/{product_id}/variants/{variant_id}", response_model=VariantOut)
async def patch_variant(
    product_id: uuid.UUID,
    variant_id: uuid.UUID,
    data: VariantPatch,
    identity: Identity = Depends(require("products:write")),
    db: Database = Depends(get_db),
) -> ProductVariant:
    try:
        async with db.for_identity(identity) as session:
            variant = await session.get(ProductVariant, variant_id)
            if variant is None or variant.product_id != product_id:
                raise HTTPException(status.HTTP_404_NOT_FOUND, "Variant not found")
            for key, value in data.model_dump(exclude_unset=True).items():
                setattr(variant, key, value)
            await session.flush()
            await record(
                session,
                identity,
                "product_variant.update",
                resource_type="product_variant",
                resource_id=variant_id,
            )
    except IntegrityError:
        raise _sku_conflict() from None
    return variant


# ---------------------------------------------------------------- price tiers


@router.get("/{product_id}/prices", response_model=PriceList_)
async def list_prices(
    product_id: uuid.UUID,
    identity: Identity = Depends(require("crm:read")),
    db: Database = Depends(get_db),
) -> PriceList_:
    async with db.for_identity(identity) as session:
        await _get_product(session, product_id)
        rows = (
            await session.scalars(
                select(PriceList)
                .where(PriceList.product_id == product_id)
                .order_by(PriceList.variant_id.nulls_first(), PriceList.min_quantity)
            )
        ).all()
    return PriceList_(items=[PriceOut.model_validate(r) for r in rows])


@router.post("/{product_id}/prices", response_model=PriceOut, status_code=status.HTTP_201_CREATED)
async def create_price(
    product_id: uuid.UUID,
    data: PriceCreate,
    identity: Identity = Depends(require("products:write")),
    db: Database = Depends(get_db),
) -> PriceList:
    async with db.for_identity(identity) as session:
        await _get_product(session, product_id)
        if data.variant_id is not None:
            variant = await session.get(ProductVariant, data.variant_id)
            if variant is None or variant.product_id != product_id:
                raise HTTPException(status.HTTP_404_NOT_FOUND, "Variant not found")
        # Tiers for the same product/variant/currency must not overlap in quantity while
        # their validity periods also overlap. Periods are half-open: [valid_from, valid_until).
        upper = data.max_quantity
        dates_overlap = [
            true()
            if data.valid_until is None
            else or_(PriceList.valid_from.is_(None), PriceList.valid_from < data.valid_until),
            true()
            if data.valid_from is None
            else or_(PriceList.valid_until.is_(None), PriceList.valid_until > data.valid_from),
        ]
        overlap = await session.scalar(
            select(func.count())
            .select_from(PriceList)
            .where(
                PriceList.product_id == product_id,
                PriceList.variant_id.is_(None)
                if data.variant_id is None
                else PriceList.variant_id == data.variant_id,
                PriceList.currency == data.currency,
                or_(PriceList.max_quantity.is_(None), PriceList.max_quantity >= data.min_quantity),
                true() if upper is None else PriceList.min_quantity <= upper,
                *dates_overlap,
            )
        )
        if overlap:
            raise HTTPException(
                status.HTTP_409_CONFLICT, "Quantity range overlaps an existing price tier"
            )
        price = PriceList(tenant_id=identity.tenant_id, product_id=product_id, **data.model_dump())
        session.add(price)
        await session.flush()
        await record(
            session, identity, "price.create", resource_type="price_list", resource_id=price.id
        )
    return price


@router.delete("/{product_id}/prices/{price_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_price(
    product_id: uuid.UUID,
    price_id: uuid.UUID,
    identity: Identity = Depends(require("products:write")),
    db: Database = Depends(get_db),
) -> Response:
    async with db.for_identity(identity) as session:
        price = await session.get(PriceList, price_id)
        if price is None or price.product_id != product_id:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Price not found")
        await session.delete(price)
        await record(
            session, identity, "price.delete", resource_type="price_list", resource_id=price_id
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
