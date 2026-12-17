"""Authoritative, clearly-labelled property investment calculations."""

from decimal import Decimal

from django.db.models import Sum

from tennants.models import Expense, House, Payment, PropertyValuation, RentCharge, Tenant
from tennants.services.property_access import accessible_buildings

ZERO = Decimal("0.00")
AUTOMATED_CAP_RATE = Decimal("0.08")


def _money(value):
    return value or ZERO


def _percent(numerator, denominator):
    return round(numerator / denominator * 100, 2) if denominator else ZERO


def property_metrics(building):
    houses = House.objects.filter(flat_building=building)
    active_tenants = Tenant.objects.filter(house__flat_building=building, is_active=True)
    charges = RentCharge.objects.filter(tenant__house__flat_building=building)
    payments = Payment.objects.filter(tenant__house__flat_building=building)
    expenses = Expense.objects.filter(
        flat_building=building
    ) | Expense.objects.filter(house__flat_building=building) | Expense.objects.filter(
        tenant__house__flat_building=building
    )
    expenses = expenses.distinct()
    total_due = _money(charges.aggregate(total=Sum("amount_due"))["total"])
    total_collected = _money(payments.aggregate(total=Sum("amount"))["total"])
    total_expenses = _money(expenses.aggregate(total=Sum("amount"))["total"])
    unrecovered = _money(expenses.filter(is_recoverable=True, is_recovered=False).aggregate(total=Sum("amount"))["total"])
    effective_expenses = total_expenses - unrecovered
    current_monthly_rent = sum((tenant.rent for tenant in active_tenants), ZERO)
    annual_gross_income = current_monthly_rent * 12
    annual_expenses = effective_expenses
    annual_noi = annual_gross_income - annual_expenses
    automated_value = (
        (annual_noi / AUTOMATED_CAP_RATE).quantize(Decimal("0.01"))
        if annual_noi > ZERO else None
    )
    valuation = PropertyValuation.objects.filter(building=building).exclude(
        source="Automated estimate"
    ).order_by("-valuation_date", "-created_at").first()
    property_value = valuation.value if valuation else None
    valuation_basis = property_value or automated_value
    return {
        "building": building,
        "total_units": houses.count(),
        "occupied_units": houses.filter(tenants__is_active=True).distinct().count(),
        "active_tenants": active_tenants.count(),
        "current_monthly_rent": current_monthly_rent,
        "total_due": total_due,
        "total_collected": total_collected,
        "total_outstanding": max(total_due - total_collected, ZERO),
        "collection_rate": _percent(total_collected, total_due),
        "total_expenses": total_expenses,
        "unrecovered_expenses": unrecovered,
        "effective_expenses": effective_expenses,
        "annual_gross_income": annual_gross_income,
        "annual_noi": annual_noi,
        "property_value": property_value,
        "automated_value": automated_value,
        "reported_value": valuation_basis,
        "value_is_estimate": property_value is None and automated_value is not None,
        "valuation": valuation,
        "gross_yield": _percent(annual_gross_income, valuation_basis or ZERO),
        "net_yield": _percent(annual_noi, valuation_basis or ZERO),
        "occupancy_rate": _percent(houses.filter(tenants__is_active=True).distinct().count(), houses.count()),
        "assumptions": "Annual gross income is current active monthly rent multiplied by 12; automated value uses an 8% capitalization rate; NOI excludes financing, taxes, capital expenditure, and platform subscription costs.",
    }


def portfolio_metrics(user, building_ids=None):
    buildings = accessible_buildings(user, "finance")
    if building_ids:
        buildings = buildings.filter(pk__in=building_ids)
    rows = [property_metrics(building) for building in buildings.order_by("building_name")]
    totals = {
        "total_units": sum(row["total_units"] for row in rows),
        "occupied_units": sum(row["occupied_units"] for row in rows),
        "current_monthly_rent": sum((row["current_monthly_rent"] for row in rows), ZERO),
        "total_due": sum((row["total_due"] for row in rows), ZERO),
        "total_collected": sum((row["total_collected"] for row in rows), ZERO),
        "total_outstanding": sum((row["total_outstanding"] for row in rows), ZERO),
        "total_expenses": sum((row["total_expenses"] for row in rows), ZERO),
        "annual_gross_income": sum((row["annual_gross_income"] for row in rows), ZERO),
        "annual_noi": sum((row["annual_noi"] for row in rows), ZERO),
        "property_value": sum((row["property_value"] or ZERO for row in rows), ZERO),
        "estimated_property_value": sum((row["automated_value"] or ZERO for row in rows), ZERO),
    }
    totals["collection_rate"] = _percent(totals["total_collected"], totals["total_due"])
    totals["occupancy_rate"] = _percent(totals["occupied_units"], totals["total_units"])
    totals["gross_yield"] = _percent(
        totals["annual_gross_income"], totals["property_value"] or totals["estimated_property_value"]
    )
    totals["net_yield"] = _percent(
        totals["annual_noi"], totals["property_value"] or totals["estimated_property_value"]
    )
    totals["assumptions"] = rows[0]["assumptions"] if rows else "No properties selected."
    return {"rows": rows, "totals": totals}
