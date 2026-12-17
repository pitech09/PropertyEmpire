from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.core.exceptions import ValidationError

from tennants.forms import RentalApplicationForm, ShowingRequestForm
from tennants.models import House, RentalApplication, ShowingRequest
from tennants.services.property_access import accessible_buildings, can_access_building
from tennants.services.leasing import convert_application_to_lease
from tennants.services.tenant_accounts import send_tenant_credentials_sms


def rental_application_create(request, house_pk):
    house = get_object_or_404(
        House.objects.select_related("flat_building").prefetch_related("tenants"),
        pk=house_pk,
    )
    if house.occupation or house.tenants.filter(is_active=True).exists():
        return HttpResponseForbidden("This property is no longer available.")
    form = RentalApplicationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        application = form.save(commit=False)
        application.house = house
        if request.user.is_authenticated:
            application.applicant_user = request.user
        try:
            application.save()
        except (IntegrityError, ValidationError):
            form.add_error(
                "email",
                "You already have an active application for this property."
            )
        else:
            return render(
                request,
                "leasing/application_submitted.html",
                {"application": application, "house": house},
            )
    return render(request, "leasing/application_form.html", {"form": form, "house": house})


def showing_request_create(request, house_pk):
    house = get_object_or_404(House, pk=house_pk)
    if house.occupation or house.tenants.filter(is_active=True).exists():
        return HttpResponseForbidden("This property is no longer available.")
    form = ShowingRequestForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        showing = form.save(commit=False)
        showing.house = house
        showing.save()
        return render(
            request,
            "leasing/showing_submitted.html",
            {"showing": showing, "house": house},
        )
    return render(request, "leasing/showing_form.html", {"form": form, "house": house})


@login_required
def rental_application_list(request):
    applications = RentalApplication.objects.filter(
        house__flat_building__in=accessible_buildings(request.user, "tenants")
    ).select_related("house", "house__flat_building").prefetch_related("showings")
    return render(request, "leasing/application_list.html", {"applications": applications})


@login_required
def showing_request_list(request):
    showings = ShowingRequest.objects.filter(
        house__flat_building__in=accessible_buildings(request.user, "tenants")
    ).select_related("house", "house__flat_building", "application").order_by("requested_for")
    return render(request, "leasing/showing_list.html", {"showings": showings})


@login_required
def rental_application_review(request, pk):
    application = get_object_or_404(
        RentalApplication.objects.select_related("house", "house__flat_building"), pk=pk
    )
    if not can_access_building(request.user, application.house.flat_building, "tenants"):
        return HttpResponseForbidden("You are not authorised to review this application.")
    if request.method == "POST":
        status = request.POST.get("status")
        if status not in {"under_review", "approved", "rejected"}:
            messages.error(request, "Choose a valid application decision.")
        else:
            application.status = status
            application.decision_note = request.POST.get("decision_note", "").strip()
            application.reviewed_by = request.user
            application.reviewed_at = timezone.now()
            application.save(update_fields=["status", "decision_note", "reviewed_by", "reviewed_at"])
            messages.success(request, "Application review saved.")
    return render(
        request,
        "leasing/application_detail.html",
        {"application": application, "showings": application.showings.all()},
    )


@login_required
def showing_request_review(request, pk):
    showing = get_object_or_404(
        ShowingRequest.objects.select_related(
            "house", "house__flat_building", "application", "application__house"
        ),
        pk=pk,
    )
    if not can_access_building(
        request.user, showing.house.flat_building, "tenants"
    ):
        return HttpResponseForbidden("You are not authorised to review this showing.")
    if request.method == "POST":
        status = request.POST.get("status")
        if status not in {"confirmed", "completed", "cancelled"}:
            messages.error(request, "Choose a valid showing status.")
        else:
            showing.status = status
            showing.notes = request.POST.get("notes", "").strip()
            showing.reviewed_by = request.user
            showing.save(update_fields=["status", "notes", "reviewed_by", "updated_at"])
            messages.success(request, "Showing status updated.")
    if showing.application_id:
        return redirect("rental_application_review", pk=showing.application_id)
    return redirect("showing_request_list")


@login_required
def rental_application_convert(request, pk):
    if request.method != "POST":
        return HttpResponseForbidden("Conversion must use POST.")
    application = get_object_or_404(
        RentalApplication.objects.select_related("house", "house__flat_building"), pk=pk
    )
    if not can_access_building(request.user, application.house.flat_building, "leases"):
        return HttpResponseForbidden("You are not authorised to convert this application.")
    id_number = request.POST.get("id_number", "").strip()
    if not id_number:
        messages.error(request, "Enter the tenant's ID number before converting this application.")
        return redirect("rental_application_review", pk=pk)
    try:
        with transaction.atomic():
            tenant, lease, password = convert_application_to_lease(
                application, request.user, id_number=id_number
            )
            transaction.on_commit(
                lambda: send_tenant_credentials_sms(
                    tenant, password, login_url=request.build_absolute_uri(reverse("login"))
                )
            )
    except (ValidationError, IntegrityError) as exc:
        messages.error(request, str(exc))
        return redirect("rental_application_review", pk=pk)
    messages.success(request, f"Application converted. Draft lease {lease.reference} was created.")
    return redirect("lease_detail", pk=lease.pk)
