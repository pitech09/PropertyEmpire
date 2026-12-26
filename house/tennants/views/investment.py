import csv

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from tennants.forms import PropertyValuationForm
from tennants.models import PropertyValuation
from tennants.services.investment_metrics import portfolio_metrics, property_metrics, AUTOMATED_CAP_RATE
from tennants.services.property_access import accessible_buildings
from tennants.decorators import require_feature
from tennants.services.features import Feature


def _selected_building_ids(request, user):
    allowed = set(accessible_buildings(user, "finance").values_list("pk", flat=True))
    requested = {int(value) for value in request.GET.getlist("building") if value.isdigit()}
    return requested & allowed if requested else None


@require_feature(Feature.INVESTMENT_ANALYTICS)
@login_required
def investment_dashboard(request):
    buildings = accessible_buildings(request.user, "finance")
    selected = _selected_building_ids(request, request.user)
    portfolio = portfolio_metrics(request.user, selected)
    return render(request, "financials/investment_dashboard.html", {
        "buildings": buildings,
        "selected_buildings": selected or set(),
        **portfolio,
    })


@require_feature(Feature.INVESTMENT_ANALYTICS)
@login_required
def valuation_create(request, building_pk):
    building = get_object_or_404(accessible_buildings(request.user, "finance"), pk=building_pk)
    form = PropertyValuationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        valuation = form.save(commit=False)
        valuation.building = building
        valuation.created_by = request.user
        valuation.save()
        messages.success(request, "Property valuation recorded.")
        return redirect("investment_dashboard")
    return render(request, "financials/valuation_form.html", {"form": form, "building": building})


@require_feature(Feature.INVESTMENT_ANALYTICS)
@login_required
@require_POST
def automated_valuation_create(request, building_pk):
    building = get_object_or_404(accessible_buildings(request.user, "finance"), pk=building_pk)
    metrics = property_metrics(building)
    if metrics["automated_value"] is None:
        messages.error(request, "An automated estimate needs positive annual NOI. Add active rent and expense data first.")
        return redirect("investment_dashboard")

    valuation = PropertyValuation.objects.create(
        building=building,
        value=metrics["automated_value"],
        valuation_date=timezone.localdate(),
        source="Automated estimate",
        notes=(
            f"Income-capitalization estimate using annual NOI of M{metrics['annual_noi']:,.2f} "
            f"and an {AUTOMATED_CAP_RATE:.0%} cap rate. Review against local comparables before relying on it."
        ),
        is_verified=False,
        created_by=request.user,
    )
    messages.success(request, f"Automated estimate of M{valuation.value:,.2f} recorded for {building.building_name}.")
    return redirect("investment_dashboard")


@require_feature(Feature.INVESTMENT_ANALYTICS)
@login_required
@require_GET
def export_investment_csv(request):
    portfolio = portfolio_metrics(request.user, _selected_building_ids(request, request.user))
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = 'attachment; filename="property_investment_report.csv"'
    writer = csv.writer(response)
    writer.writerow(["Property", "Units", "Occupied", "Occupancy %", "Monthly Rent", "Collected", "Outstanding", "Expenses", "Annual Gross Income", "Annual NOI", "Property Value", "Gross Yield %", "Net Yield %"])
    for row in portfolio["rows"]:
        writer.writerow([
            row["building"].building_name, row["total_units"], row["occupied_units"], row["occupancy_rate"],
            row["current_monthly_rent"], row["total_collected"], row["total_outstanding"], row["effective_expenses"],
            row["annual_gross_income"], row["annual_noi"], row["reported_value"] or "", row["gross_yield"], row["net_yield"],
        ])
    return response


@require_feature(Feature.INVESTMENT_ANALYTICS)
@login_required
@require_GET
def export_investment_xlsx(request):
    try:
        from openpyxl import Workbook
    except ImportError:
        return HttpResponse("Spreadsheet export requires OpenPyXL.", status=503)
    portfolio = portfolio_metrics(request.user, _selected_building_ids(request, request.user))
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Investment performance"
    headers = ["Property", "Units", "Occupied", "Occupancy %", "Monthly Rent", "Collected", "Outstanding", "Expenses", "Annual Gross Income", "Annual NOI", "Property Value", "Gross Yield %", "Net Yield %"]
    sheet.append(headers)
    for row in portfolio["rows"]:
        sheet.append([
            row["building"].building_name, row["total_units"], row["occupied_units"], row["occupancy_rate"],
            float(row["current_monthly_rent"]), float(row["total_collected"]), float(row["total_outstanding"]), float(row["effective_expenses"]),
            float(row["annual_gross_income"]), float(row["annual_noi"]), float(row["reported_value"] or 0), row["gross_yield"], row["net_yield"],
        ])
    for cell in sheet[1]:
        cell.font = cell.font.copy(bold=True)
    response = HttpResponse(content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = 'attachment; filename="property_investment_report.xlsx"'
    workbook.save(response)
    return response


@require_feature(Feature.INVESTMENT_ANALYTICS)
@login_required
@require_GET
def export_investment_pdf(request):
    try:
        from weasyprint import HTML
    except ImportError:
        return HttpResponse("PDF export requires the WeasyPrint dependency.", status=503)
    portfolio = portfolio_metrics(request.user, _selected_building_ids(request, request.user))
    html = render(request, "financials/investment_report_pdf.html", portfolio).content.decode("utf-8")
    response = HttpResponse(HTML(string=html).write_pdf(), content_type="application/pdf")
    response["Content-Disposition"] = 'attachment; filename="property_investment_report.pdf"'
    return response
