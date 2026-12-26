from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from tennants.forms import InvestmentEnquiryForm, MarketplaceListingForm
from tennants.models import InvestmentEnquiry, MarketplaceListing, SavedOpportunity
from tennants.services.investment_metrics import property_metrics
from tennants.services.property_access import accessible_buildings, can_access_building, ensure_role, record_property_event
from tennants.decorators import require_feature
from tennants.services.features import Feature


def marketplace_list(request):
    listings = MarketplaceListing.objects.filter(status="published").select_related("building", "publisher")
    query = request.GET.get("q", "").strip()
    listing_type = request.GET.get("listing_type", "").strip()
    property_type = request.GET.get("property_type", "").strip()
    location = request.GET.get("location", "").strip()
    max_price = request.GET.get("max_price", "").strip()
    if query:
        listings = listings.filter(Q(title__icontains=query) | Q(description__icontains=query) | Q(building__address__icontains=query))
    if listing_type:
        listings = listings.filter(listing_type=listing_type)
    if property_type:
        listings = listings.filter(property_type=property_type)
    if location:
        listings = listings.filter(building__address__icontains=location)
    if max_price:
        try:
            listings = listings.filter(Q(asking_price__lte=max_price) | Q(rental_price__lte=max_price))
        except (TypeError, ValueError):
            pass
    saved_ids = set()
    if request.user.is_authenticated:
        saved_ids = set(SavedOpportunity.objects.filter(user=request.user, listing__in=listings).values_list("listing_id", flat=True))
    return render(request, "marketplace/list.html", {
        "listings": listings,
        "saved_ids": saved_ids,
        "query": query,
        "listing_type": listing_type,
        "property_type": property_type,
        "location": location,
        "max_price": max_price,
        "listing_types": MarketplaceListing.LISTING_TYPES,
        "property_types": MarketplaceListing.PROPERTY_TYPES,
    })


def marketplace_detail(request, pk):
    listing = get_object_or_404(
        MarketplaceListing.objects.select_related("building", "publisher"),
        pk=pk,
        status="published",
    )
    metrics = None
    if listing.include_investment_metrics:
        metrics = property_metrics(listing.building)
    saved = request.user.is_authenticated and SavedOpportunity.objects.filter(user=request.user, listing=listing).exists()
    return render(request, "marketplace/detail.html", {"listing": listing, "metrics": metrics, "saved": saved})


@require_feature(Feature.MARKETPLACE_PUBLISH)
@login_required
def listing_create(request):
    buildings = accessible_buildings(request.user, "property")
    form = MarketplaceListingForm(request.POST or None, buildings=buildings)
    if request.method == "POST" and form.is_valid():
        listing = form.save(commit=False)
        if not can_access_building(request.user, listing.building, "property"):
            return HttpResponseForbidden("You are not authorised to publish this property.")
        listing.publisher = request.user
        listing.status = "pending"
        listing.save()
        ensure_role(request.user, "investor")
        record_property_event(request.user, "marketplace_listing_submitted", listing.building, listing_id=listing.pk)
        messages.success(request, "Listing submitted for moderation.")
        return redirect("marketplace_my_listings")
    return render(request, "marketplace/listing_form.html", {"form": form, "title": "Publish marketplace listing"})


@login_required
def marketplace_my_listings(request):
    listings = MarketplaceListing.objects.filter(publisher=request.user).select_related("building")
    enquiries = InvestmentEnquiry.objects.filter(listing__publisher=request.user).select_related("listing", "investor")
    return render(request, "marketplace/my_listings.html", {"listings": listings, "enquiries": enquiries})


@login_required
def toggle_saved_opportunity(request, pk):
    listing = get_object_or_404(MarketplaceListing, pk=pk, status="published")
    if request.method != "POST":
        return redirect("marketplace_detail", pk=pk)
    saved, created = SavedOpportunity.objects.get_or_create(user=request.user, listing=listing)
    if not created:
        saved.delete()
        messages.info(request, "Opportunity removed from saved opportunities.")
    else:
        ensure_role(request.user, "investor")
        messages.success(request, "Opportunity saved.")
    return redirect("marketplace_detail", pk=pk)


@login_required
def saved_opportunities(request):
    saved = SavedOpportunity.objects.filter(user=request.user).select_related("listing", "listing__building")
    return render(request, "marketplace/saved.html", {"saved": saved})


@login_required
def investment_enquiry_create(request, pk):
    listing = get_object_or_404(MarketplaceListing, pk=pk, status="published")
    form = InvestmentEnquiryForm(request.POST or None, initial={"contact_email": request.user.email})
    if request.method == "POST" and form.is_valid():
        enquiry = form.save(commit=False)
        enquiry.listing = listing
        enquiry.investor = request.user
        enquiry.save()
        ensure_role(request.user, "investor")
        record_property_event(request.user, "marketplace_enquiry_created", listing.building, listing_id=listing.pk, enquiry_id=enquiry.pk)
        messages.success(request, "Your enquiry was sent to the listing publisher.")
        return redirect("marketplace_detail", pk=pk)
    return render(request, "marketplace/enquiry_form.html", {"form": form, "listing": listing})


@login_required
def investment_enquiry_respond(request, pk):
    enquiry = get_object_or_404(InvestmentEnquiry.objects.select_related("listing__building"), pk=pk)
    if not can_access_building(request.user, enquiry.listing.building, "property"):
        return HttpResponseForbidden("You are not authorised to respond to this enquiry.")
    if request.method == "POST":
        response = request.POST.get("response", "").strip()
        if response:
            enquiry.response = response
            enquiry.status = "responded"
            enquiry.responded_at = timezone.now()
            enquiry.save(update_fields=["response", "status", "responded_at", "updated_at"])
            messages.success(request, "Enquiry response saved.")
    return redirect("marketplace_my_listings")


@login_required
def authorised_investment_report(request, pk):
    listing = get_object_or_404(MarketplaceListing, pk=pk, status="published")
    if not listing.include_investment_metrics or not can_access_building(request.user, listing.building, "finance"):
        return HttpResponseForbidden("This investment report is not available to your account.")
    return render(request, "marketplace/investment_report.html", {
        "listing": listing,
        "metrics": property_metrics(listing.building),
    })
