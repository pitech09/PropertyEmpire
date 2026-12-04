from collections import defaultdict
from datetime import date
from decimal import Decimal

from django.db.models import Avg, Count, Max, Min, Q, Sum

from tennants.models import InstitutionalAccessGrant, MarketInsightSnapshot, MarketplaceListing


def has_institutional_access(user, export=False):
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    grants = InstitutionalAccessGrant.objects.filter(user=user, is_active=True)
    if export:
        grants = grants.filter(can_export_reports=True)
    else:
        grants = grants.filter(can_view_insights=True)
    return any(grant.is_current for grant in grants)


def aggregate_market_insights(*, location="", property_type="", reporting_period=None):
    reporting_period = reporting_period or date.today()
    listings = MarketplaceListing.objects.filter(status="published").select_related("building")
    if location:
        listings = listings.filter(building__address__icontains=location)
    if property_type:
        listings = listings.filter(property_type=property_type)

    groups = defaultdict(list)
    for listing in listings:
        groups[(listing.building.address, listing.property_type)].append(listing)

    results = []
    for (group_location, group_type), group in sorted(groups.items()):
        rental_prices = [listing.rental_price for listing in group if listing.rental_price is not None]
        results.append({
            "location": group_location,
            "property_type": group_type,
            "listing_count": len(group),
            "available_unit_count": sum(listing.number_of_units for listing in group),
            "average_rental_price": (sum(rental_prices, Decimal("0")) / len(rental_prices)).quantize(Decimal("0.01")) if rental_prices else None,
            "minimum_rental_price": min(rental_prices) if rental_prices else None,
            "maximum_rental_price": max(rental_prices) if rental_prices else None,
            "source_listing_ids": [listing.pk for listing in group],
            "reporting_period": reporting_period,
            "coverage_note": "Based on published PropertyEmpire marketplace listings; not a complete market census.",
        })
    return results


def create_market_snapshot(*, generated_by, location="", property_type="", reporting_period=None):
    if not generated_by.is_superuser:
        raise PermissionError("Only platform administrators may create market snapshots.")
    snapshot_date = reporting_period or date.today()
    rows = aggregate_market_insights(location=location, property_type=property_type, reporting_period=snapshot_date)
    snapshots = []
    for row in rows:
        snapshot, _created = MarketInsightSnapshot.objects.update_or_create(
            reporting_period=snapshot_date,
            location=row["location"],
            property_type=row["property_type"],
            defaults={
                "listing_count": row["listing_count"],
                "available_unit_count": row["available_unit_count"],
                "average_rental_price": row["average_rental_price"],
                "minimum_rental_price": row["minimum_rental_price"],
                "maximum_rental_price": row["maximum_rental_price"],
                "source_listing_ids": row["source_listing_ids"],
                "coverage_note": row["coverage_note"],
                "generated_by": generated_by,
            },
        )
        snapshots.append(snapshot)
    return snapshots
