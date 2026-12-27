from django.contrib import admin
from .models import (LandlordProfile, PasswordResetCode, SMSRetryMessage, Tenant, House,
                     Payment, FlatBuilding, RentCharge, Issue, UserRole, Organisation,
                     PaymentRequest, PaymentAttempt,
                     OrganisationMembership, PropertyOwnership, PropertyManagerAssignment,
                     PropertyManagerInvitation, PropertyAuditEvent, LeaseTemplate,
                     PropertyRule, PropertyValuation, Lease, LeaseVersion, LeaseAcknowledgement,
                     LeaseChecklistItem, LeaseRenewal,
                     MaintenanceWorkOrder,
                     MarketplaceListing, SavedOpportunity, InvestmentEnquiry,
                     InstitutionalAccessGrant, MarketInsightSnapshot,
                     SubscriptionPlan, Subscription, SubscriptionChangeRequest, SubscriptionUsage,
                     SubscriptionInvoice, SubscriptionPayment, SubscriptionEvent)
from .models import RentalApplication, ShowingRequest
from django.contrib.auth.models import Group
from rest_framework.authtoken.models import Token
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.contrib.auth.models import User
from django.db import transaction
from django.utils import timezone
import uuid
import logging

from tennants.services.tenant_accounts import create_tenant_login_user, send_tenant_credentials_sms
from tennants.services.sms import TwilioNotificationService
from tennants.services.subscriptions import mark_invoice_paid
from tennants.forms import SubscriptionPlanAdminForm

admin.site.site_header = 'House Administration'
logger = logging.getLogger(__name__)


class LandlordProfileInline(admin.StackedInline):
    model = LandlordProfile
    can_delete = False
    extra = 0


admin.site.unregister(User)


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    inlines = (LandlordProfileInline,)


@admin.register(Tenant)
class TenantAdmin(admin.ModelAdmin):

    list_display = ('user','full_name', 'email', 'phone', 'house', 'rent', 'security_deposit', 'balance','building_name')
    ordering = ('full_name',)
    readonly_fields = ('rent', 'security_deposit', 'balance','user')

    def deposit_amount(self, obj):
        return obj.security_deposit
    deposit_amount.short_description = 'Security Deposit'

    def building_name(self, obj):
        return obj.building_name
    building_name.short_description = 'Building Name'

    def rent_amount(self, obj):
        return obj.rent
    rent_amount.short_description = 'Monthly Rent'


    def save_model(self, request, obj, form, change):
        password = None
        if not change and obj.user_id is None:
            obj.user, password = create_tenant_login_user(
                obj.full_name,
                email=obj.email,
                phone=obj.phone,
                id_number=obj.id_number,
            )
            obj._skip_welcome_sms = True

        super().save_model(request, obj, form, change)

        if password:
            login_url = request.build_absolute_uri("/login/")
            transaction.on_commit(
                lambda: send_tenant_credentials_sms(obj, password, login_url=login_url)
            )

@admin.register(House)
class HouseAdmin(admin.ModelAdmin):
    list_display = ('house_number', 'flat_building', 'house_size', 'house_rent_amount', 'deposit_amount', 'occupation')
    readonly_fields = ( 'occupation',)
    list_filter = ('flat_building', 'occupation')
    search_fields = ('house_number', 'flat_building__building_name')


    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)

@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = ('tenant', 'payment_method','paid_at', 'rent_charge', 'payment_reference',"amount")
    readonly_fields = ('amount', 'balance',)

    def house(self, obj):
        return obj.tenant.house.house_number if obj.tenant and obj.tenant.house else None

    def balance(self, obj):
        return obj.balance
    balance.short_description = 'Balance'

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)


@admin.register(PaymentRequest)
class PaymentRequestAdmin(admin.ModelAdmin):
    list_display = ('tenant', 'amount', 'payment_method', 'payment_provider', 'status', 'created_at')
    list_filter = ('status', 'payment_method', 'payment_provider')
    search_fields = ('tenant__full_name', 'payment_reference')


@admin.register(PaymentAttempt)
class PaymentAttemptAdmin(admin.ModelAdmin):
    list_display = ('payment_request', 'provider', 'amount', 'status', 'external_reference', 'created_at')
    list_filter = ('provider', 'status')
    search_fields = ('external_reference', 'payment_request__tenant__full_name')
    readonly_fields = ('idempotency_key', 'created_at', 'updated_at', 'completed_at')


@admin.register(RentalApplication)
class RentalApplicationAdmin(admin.ModelAdmin):
    list_display = ('reference', 'full_name', 'house', 'status', 'submitted_at', 'reviewed_by')
    list_filter = ('status',)
    search_fields = ('reference', 'full_name', 'email', 'phone')


@admin.register(ShowingRequest)
class ShowingRequestAdmin(admin.ModelAdmin):
    list_display = ('full_name', 'email', 'phone', 'house', 'application', 'requested_for', 'status', 'reviewed_by')
    list_filter = ('status',)
    search_fields = ('full_name', 'email', 'phone', 'house__house_number', 'application__reference')

@admin.register(FlatBuilding)
class FlatBuildingAdmin(admin.ModelAdmin):
    list_display = ('user','building_name', 'address', 'number_of_houses', 'how_many_occupied', 'vacant_houses','tenant_count')
    search_fields = ('biulding_name', 'address')
    readonly_fields = ('how_many_occupied', 'vacant_houses')

    def how_many_occupied(self, obj):
        return obj.how_many_occupied
    how_many_occupied.short_description = 'Occupied Houses'

    def tenant_count(self, obj):
        return obj.tenant_count()
    tenant_count.short_description = 'Number of Tenants'


    def vacant_houses(self, obj):
        return obj.vacant_houses
    vacant_houses.short_description = 'Vacant Houses'

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)

@admin.register(RentCharge)
class RentChargeAdmin(admin.ModelAdmin):
    list_display = ('tenant', 'year', 'is_paid', 'month', 'amount_due')
    list_filter = ('month', 'year')
    ordering = ('-year',)
    search_fields = ('tenant__full_name',)

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)


@admin.register(Issue)
class IssueAdmin(admin.ModelAdmin):
    list_display = ("title", "tenant", "house", "building", "status", "created_at")
    list_filter = ("status", "priority", "category", "is_emergency", "tenant__house__flat_building")
    search_fields = (
        "title",
        "description",
        "tenant__full_name",
        "tenant__house__house_number",
        "tenant__house__flat_building__building_name",
    )
    readonly_fields = ("tenant", "title", "description", "created_at")
    list_select_related = ("tenant", "tenant__house", "tenant__house__flat_building")
    ordering = ("-created_at",)

    def house(self, obj):
        return obj.tenant.house if obj.tenant and obj.tenant.house else "-"

    def building(self, obj):
        if obj.tenant and obj.tenant.house and obj.tenant.house.flat_building:
            return obj.tenant.house.flat_building.building_name
        return "-"


@admin.register(MaintenanceWorkOrder)
class MaintenanceWorkOrderAdmin(admin.ModelAdmin):
    list_display = ("issue", "worker", "status", "scheduled_for", "approved_amount", "actual_amount")
    list_filter = ("status",)
    search_fields = ("issue__title", "worker__full_name", "vendor_reference")


@admin.register(LandlordProfile)
class LandlordProfileAdmin(admin.ModelAdmin):
    list_display = ("user", "phone", "sms_notifications", "updated_at")
    search_fields = ("user__username", "user__email", "phone")
    list_filter = ("sms_notifications",)


@admin.register(PasswordResetCode)
class PasswordResetCodeAdmin(admin.ModelAdmin):
    list_display = ("user", "code", "created_at", "expires_at", "used_at")
    readonly_fields = ("user", "code", "created_at", "expires_at", "used_at")
    search_fields = ("user__username", "code")


@admin.register(SMSRetryMessage)
class SMSRetryMessageAdmin(admin.ModelAdmin):
    list_display = ("to_number", "provider", "status", "attempts", "max_attempts", "next_attempt_at", "updated_at")
    list_filter = ("status", "provider")
    search_fields = ("to_number", "message", "last_error")
    readonly_fields = ("created_at", "updated_at")


@admin.register(UserRole, OrganisationMembership, PropertyOwnership,
                PropertyManagerAssignment, PropertyManagerInvitation, PropertyAuditEvent)
class PhaseOneAccessAdmin(admin.ModelAdmin):
    list_display = ("__str__",)


@admin.register(Organisation)
class OrganisationAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "created_by", "is_active", "created_at")
    search_fields = ("name", "slug", "created_by__username")


@admin.register(LeaseTemplate, PropertyRule, PropertyValuation, Lease, LeaseVersion, LeaseAcknowledgement)
class LeaseAdmin(admin.ModelAdmin):
    list_display = ("__str__",)


@admin.register(LeaseChecklistItem, LeaseRenewal)
class LeaseLifecycleAdmin(admin.ModelAdmin):
    list_display = ("__str__", "status")
    list_filter = ("status",)


@admin.register(MarketplaceListing, SavedOpportunity, InvestmentEnquiry)
class MarketplaceAdmin(admin.ModelAdmin):
    list_display = ("__str__",)


@admin.register(InstitutionalAccessGrant, MarketInsightSnapshot)
class InsightsAdmin(admin.ModelAdmin):
    list_display = ("__str__",)


@admin.register(Subscription, SubscriptionChangeRequest, SubscriptionUsage)
class SubscriptionAdmin(admin.ModelAdmin):
    list_display = ("__str__",)


@admin.register(SubscriptionPlan)
class SubscriptionPlanAdmin(admin.ModelAdmin):
    form = SubscriptionPlanAdminForm
    list_display = ("name", "category", "price", "billing_cycle", "is_active")
    list_filter = ("category", "billing_cycle", "is_active")
    search_fields = ("name", "slug")


@admin.register(SubscriptionInvoice)
class SubscriptionInvoiceAdmin(admin.ModelAdmin):
    list_display = ("invoice_number", "subscription", "amount_due", "amount_paid", "status", "due_date")
    list_filter = ("status", "currency")
    search_fields = ("invoice_number", "subscription__subscriber__username", "subscription__organisation__name")
    readonly_fields = ("created_at", "updated_at")
    actions = ("mark_subscription_invoices_paid",)

    @admin.action(description="Mark selected subscription invoices as paid")
    def mark_subscription_invoices_paid(self, request, queryset):
        settled = 0
        for invoice in queryset.select_related("subscription", "subscription__plan"):
            with transaction.atomic():
                locked = SubscriptionInvoice.objects.select_for_update().select_related(
                    "subscription", "subscription__plan"
                ).get(pk=invoice.pk)
                if locked.status == "paid":
                    continue
                reference = f"ADMIN-{locked.pk}-{uuid.uuid4().hex[:16]}"
                payment = SubscriptionPayment.objects.create(
                    invoice=locked,
                    amount=locked.balance_due,
                    currency=locked.currency,
                    provider="bank",
                    idempotency_key=f"admin-{locked.pk}-{uuid.uuid4().hex}"[:64],
                    provider_reference=reference,
                    status="settled",
                    settled_at=timezone.now(),
                    raw_response={"source": "admin_action", "approved_by_id": request.user.pk},
                )
                mark_invoice_paid(locked, payment)
            settled += 1
            subscriber = locked.subscription.subscriber
            profile = getattr(subscriber, "landlord_profile", None) if subscriber else None
            if profile and profile.sms_notifications and profile.phone:
                try:
                    TwilioNotificationService().send_sms(
                        profile.phone,
                        f"Payment of M{payment.amount:,.2f} for {locked.subscription.plan.name} received. "
                        f"Your subscription is active. Ref: {reference}. — PropertyEmpire",
                    )
                except Exception:
                    logger.exception("Subscription payment SMS failed", extra={"payment_pk": payment.pk})
        self.message_user(request, f"{settled} subscription invoice(s) marked as paid.")


@admin.register(SubscriptionPayment)
class SubscriptionPaymentAdmin(admin.ModelAdmin):
    list_display = ("invoice", "provider", "amount", "status", "provider_reference", "created_at")
    list_filter = ("provider", "status", "currency")
    search_fields = ("idempotency_key", "provider_reference", "invoice__invoice_number")
    readonly_fields = ("created_at", "settled_at", "raw_response")


@admin.register(SubscriptionEvent)
class SubscriptionEventAdmin(admin.ModelAdmin):
    list_display = ("subscription", "event_type", "from_status", "to_status", "created_at")
    list_filter = ("event_type", "to_status")
    search_fields = ("subscription__subscriber__username", "subscription__organisation__name", "note")
    readonly_fields = ("created_at",)
