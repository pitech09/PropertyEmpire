import csv

from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, HttpResponseForbidden
from django.shortcuts import render

from tennants.models import MarketplaceListing
from tennants.services.market_insights import aggregate_market_insights, has_institutional_access


def _filters(request):
    return {
        "location": request.GET.get("location", "").strip(),
        "property_type": request.GET.get("property_type", "").strip(),
    }


@login_required
def institutional_dashboard(request):
    if not has_institutional_access(request.user):
        return HttpResponseForbidden("Institutional insight access has not been granted to this account.")
    filters = _filters(request)
    rows = aggregate_market_insights(**filters)
    return render(request, "insights/institutional_dashboard.html", {
        "rows": rows,
        "filters": filters,
        "property_types": MarketplaceListing.PROPERTY_TYPES,
        "coverage_note": "These indicators describe published PropertyEmpire marketplace listings only. They are not a complete census of the Lesotho property market.",
    })


@login_required
def institutional_report_csv(request):
    if not has_institutional_access(request.user, export=True):
        return HttpResponseForbidden("Export access has not been granted to this account.")
    rows = aggregate_market_insights(**_filters(request))
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = 'attachment; filename="propertyempire_market_insights.csv"'
    writer = csv.writer(response)
    writer.writerow(["Location", "Property type", "Listings", "Available units", "Average rental price", "Minimum rental price", "Maximum rental price"])
    for row in rows:
        writer.writerow([
            row["location"], row["property_type"], row["listing_count"], row["available_unit_count"],
            row["average_rental_price"], row["minimum_rental_price"], row["maximum_rental_price"],
        ])
    return response
