"""Create a sample tenant for local development.

Usage (from backend/, with DATABASE_URL set and migrations applied):
    uv run python -m scripts.seed_sample --email demo@example.com

The owner password is read from SEED_OWNER_PASSWORD, or generated and printed once.
Refuses to run when APP_ENV=production.
"""

import argparse
import asyncio
import os
import secrets
import uuid
from decimal import Decimal

from app.auth.passwords import hash_password
from app.auth.service import create_workspace
from app.config import get_settings
from app.crm.normalize import company_key, normalize_phone
from app.db.models import BusinessProfile, Customer, Lead, PriceList, Product, User
from app.db.session import Database

PRODUCTS: list[tuple[str, str, str, list[tuple[int, int | None, str]]]] = [
    ("JAR-20L", "20 L Water Jar", "jar", [(1, 49, "60.00"), (50, None, "52.00")]),
    ("BTL-1L-12", "1 L Bottle (case of 12)", "case", [(1, 19, "180.00"), (20, None, "165.00")]),
    ("BTL-500-24", "500 ml Bottle (case of 24)", "case", [(1, None, "210.00")]),
]
CUSTOMERS = [
    ("Hotel Sunrise", "Asha Patil", "9820011111", "Pune", "hotel"),
    ("Blue Cafe", "Rahul Shah", "9820022222", "Pune", "cafe"),
    ("Sai Offices", "Meera Iyer", "9820033333", "Mumbai", "office"),
]


async def seed(email: str, password: str) -> uuid.UUID:
    settings = get_settings()
    if settings.is_production:
        raise SystemExit("Refusing to seed sample data in production")
    db = Database(settings.DATABASE_URL, null_pool=True)
    user_id, tenant_id = uuid.uuid4(), uuid.uuid4()
    try:
        async with db.transaction(tenant_id=tenant_id, user_id=user_id) as s:
            s.add(
                User(
                    id=user_id,
                    email=email,
                    password_hash=hash_password(password),
                    display_name="Demo Owner",
                )
            )
            await s.flush()
            await create_workspace(
                s,
                tenant_id=tenant_id,
                owner_id=user_id,
                name="Demo Aqua Wholesale",
                industry="packaged_drinking_water",
            )
            profile = await s.get(BusinessProfile, tenant_id)
            assert profile is not None  # noqa: S101 - created just above
            profile.serviceable_pin_codes = ["411001", "411002", "411004", "400001"]
            profile.serviceable_regions = ["Pune", "Mumbai"]
            profile.business_rules = {"min_order_jars": 10, "delivery_days": ["Mon", "Thu"]}
            for sku, name, unit, tiers in PRODUCTS:
                product = Product(tenant_id=tenant_id, sku=sku, name=name, unit=unit)
                s.add(product)
                await s.flush()
                for lo, hi, price in tiers:
                    s.add(
                        PriceList(
                            tenant_id=tenant_id,
                            product_id=product.id,
                            min_quantity=Decimal(lo),
                            max_quantity=Decimal(hi) if hi else None,
                            unit_price=Decimal(price),
                        )
                    )
            for company, contact, phone, city, kind in CUSTOMERS:
                s.add(
                    Customer(
                        tenant_id=tenant_id,
                        company_name=company,
                        contact_name=contact,
                        phone=phone,
                        phone_normalized=normalize_phone(phone),
                        city=city,
                        business_type=kind,
                        source="sample",
                    )
                )
                lead_name = f"{company} (new branch)"
                s.add(
                    Lead(
                        tenant_id=tenant_id,
                        company_name=lead_name,
                        company_key=company_key(lead_name, city),
                        city=city,
                        business_type=kind,
                        source="sample",
                    )
                )
    finally:
        await db.dispose()
    return tenant_id


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--email", default="demo@example.com")
    args = parser.parse_args()
    password = os.environ.get("SEED_OWNER_PASSWORD")
    generated = password is None
    password = password or secrets.token_urlsafe(16)
    tenant_id = asyncio.run(seed(args.email, password))
    print(f"Sample tenant {tenant_id} created. Owner: {args.email}")
    if generated:
        print(f"Generated owner password (shown once): {password}")


if __name__ == "__main__":
    main()
