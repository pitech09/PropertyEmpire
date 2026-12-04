from django.db import models, transaction
from django.contrib.auth.models import User
from datetime import datetime
from django.utils import timezone
from phonenumber_field.modelfields import PhoneNumberField
from django.core.exceptions import ValidationError
from django.db.models import Sum
import logging
import uuid

logger = logging.getLogger(__name__)

# ------------------------------
# FlatBuilding Model
# ------------------------------
class FlatBuilding(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, blank=True, null=True)
    building_name = models.CharField(max_length=50)
    address = models.CharField(max_length=50)
    number_of_houses = models.IntegerField(default=0, db_index=True)

    @property
    def how_many_occupied(self):
        return self.get_occupied_count()

    @property
    def vacant_houses(self):
        return self.get_vacant_count()

    
    def tenant_count(self):
        return self.houses.filter(tenants__is_active=True).distinct().count()

    def clean(self):
        if self.number_of_houses < 0:
            raise ValidationError("Number of houses must be non-negative")
        if not self.building_name:
            raise ValidationError("Building name is required")
        if self.pk and self.number_of_houses < self.houses.count():
            raise ValidationError(
                "Number of houses cannot be lower than the houses already in this building."
            )

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.houses.filter(models.Q(occupation=True) | models.Q(tenants__is_active=True)).exists():
            raise ValidationError("Cannot delete a flat building with occupied houses.")
        super().delete(*args, **kwargs)

    def get_occupied_count(self):
        occupied = self.houses.filter(occupation=True).count()
        return occupied

    def get_vacant_count(self):
        return self.number_of_houses - self.get_occupied_count()

    def __str__(self):
        return self.building_name


# ------------------------------
# House Model
# ------------------------------
class House(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, blank=True, null=True, db_index=True)
    flat_building = models.ForeignKey(FlatBuilding, related_name='houses', on_delete=models.CASCADE, db_index=True)
    house_number = models.CharField(max_length=5, db_index=True)
    house_size = models.CharField(max_length=100, default='1 bedroom')
    house_rent_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0, db_index=True)
    deposit_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0, db_index=True)
    occupation = models.BooleanField(default=False)
    image = models.ImageField(upload_to="houses/", blank=True, null=True, help_text="House photo for marketplace and records")
    #Tenant = models.ForeignKey(Tenant, related_name='tenants', on_delete=models.CASCADE, db_index=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['flat_building', 'house_number'], name='unique_house_per_building')
        ]
    
    def auto_change_occupation(self):   
        is_occupied = self.tenants.filter(is_active=True).exists()
        if self.occupation != is_occupied:
            self.occupation = is_occupied
            self.save()

    def clean(self):
        if not self.flat_building_id:
            raise ValidationError("House must be associated with a flat building")
        if self.house_rent_amount < 0 or self.deposit_amount < 0:
            raise ValidationError("Rent and deposit must be non-negative")
        if (
            self.user_id is not None
            and self.flat_building.user_id is not None
            and self.user_id != self.flat_building.user_id
        ):
            raise ValidationError("House owner must match the building owner")
        if self.flat_building.houses.exclude(pk=self.pk).filter(house_number=self.house_number).exists():
            raise ValidationError(f"House number {self.house_number} already exists in {self.flat_building.building_name}")
        # ensure number of houses in building is not exceeded
        if self._state.adding:  # only on create
            current_house_count = self.flat_building.houses.count()
            if current_house_count >= self.flat_building.number_of_houses:
                raise ValidationError(f"Cannot add more houses to {self.flat_building.building_name}. Limit reached.")
        

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.occupation or self.tenants.filter(is_active=True).exists():
            raise ValidationError("Cannot delete an occupied house.")
        super().delete(*args, **kwargs)

    def __str__(self):
        return f"{self.flat_building.building_name} - House {self.house_number}"


# ------------------------------
# HouseImage Model (up to 5 pictures per house)
# ------------------------------
class HouseImage(models.Model):
    MAX_IMAGES = 3
    ALLOWED_EXTENSIONS = {'jpg', 'jpeg', 'png', 'gif', 'webp'}
    MAX_FILE_SIZE_MB = 5

    house = models.ForeignKey(House, on_delete=models.CASCADE, related_name="images")
    image = models.ImageField(upload_to="houses/gallery/")
    caption = models.CharField(max_length=160, blank=True)
    sort_order = models.PositiveSmallIntegerField(default=0, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("sort_order", "id")

    def clean(self):
        if self.house_id and self.house.images.exclude(pk=self.pk).count() >= self.MAX_IMAGES:
            raise ValidationError(f"A house may have at most {self.MAX_IMAGES} images.")

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return self.caption or f"Image for {self.house}"


# ------------------------------
# Tenant Model
# ------------------------------
class Tenant(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, blank=True, null=True, db_index=True)
    full_name = models.CharField(max_length=50, db_index=True)
    email = models.EmailField(unique=True, db_index=True)
    phone = PhoneNumberField(unique=True, db_index=True)
    id_number = models.CharField(max_length=10, null=True, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    rent_due_date = models.DateField(default=datetime.now)
    house = models.ForeignKey(House, on_delete=models.CASCADE, related_name='tenants', blank=True, null=True, db_index=True)
    is_active = models.BooleanField(default=True, db_index=True)
    sms_notifications = models.BooleanField(default=True, db_index=True)
    last_notification_sent = models.DateTimeField(blank=True, null=True)
    reminder_days_before = models.IntegerField(default=3, db_index=True)
    last_reminder_sent = models.DateTimeField(blank=True, null=True)
    

    @property
    def building_name(self):
        return self.house.flat_building.building_name if self.house and self.house.flat_building else None

    @property
    def building_address(self):
        return self.house.flat_building.address if self.house and self.house.flat_building else None

    @property
    def rent(self):
        return self.house.house_rent_amount if self.house else 0

    @property
    def security_deposit(self):
        return self.house.deposit_amount if self.house else 0

    @property
    def balance(self):
        total_due = self.rent_charges.aggregate(total=Sum('amount_due'))['total'] or 0
        total_paid = self.payments.aggregate(total=Sum('amount'))['total'] or 0
        return total_due - total_paid

    def clean(self):
        if self.house and self.house.tenants.exclude(pk=self.pk).filter(is_active=True).exists():
            raise ValidationError(f"House {self.house} is already occupied by another tenant.")
        if not self.full_name:
            raise ValidationError("Tenant full name is required")
        if not self.phone:
            raise ValidationError("Phone number is required")
        if self.id_number and Tenant.objects.exclude(pk=self.pk).filter(id_number=self.id_number).exists():
            raise ValidationError(f"ID number {self.id_number} is already in use")

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return self.full_name


class LandlordProfile(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="landlord_profile")
    phone = PhoneNumberField(unique=True, db_index=True)
    sms_notifications = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.user.get_full_name() or self.user.username} - {self.phone}"


class LeaseTemplate(models.Model):
    PROPERTY_TYPES = [
        ("residential", "Residential"),
        ("commercial", "Commercial"),
        ("student", "Student accommodation"),
    ]
    owner_user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="lease_templates")
    name = models.CharField(max_length=160)
    property_type = models.CharField(max_length=20, choices=PROPERTY_TYPES, default="residential")
    rules = models.JSONField(default=list, blank=True)
    clauses = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("name", "-updated_at")

    def __str__(self):
        return self.name


class PropertyRule(models.Model):
    building = models.ForeignKey(FlatBuilding, on_delete=models.CASCADE, related_name="property_rules")
    name = models.CharField(max_length=120)
    description = models.TextField()
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="property_rules_created")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("name", "id")

    def __str__(self):
        return f"{self.building} - {self.name}"


class PropertyValuation(models.Model):
    building = models.ForeignKey(FlatBuilding, on_delete=models.CASCADE, related_name="valuations")
    value = models.DecimalField(max_digits=14, decimal_places=2)
    valuation_date = models.DateField()
    source = models.CharField(max_length=160, blank=True)
    notes = models.TextField(blank=True)
    is_verified = models.BooleanField(default=False)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="property_valuations_created")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-valuation_date", "-created_at")

    def clean(self):
        if self.value is not None and self.value <= 0:
            raise ValidationError({"value": "Property value must be greater than zero."})

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.building} - M{self.value} ({self.valuation_date})"


class MarketplaceListing(models.Model):
    LISTING_TYPES = [
        ("sale", "Property for sale"),
        ("rent", "Property for rent"),
        ("commercial", "Commercial opportunity"),
        ("residential_investment", "Residential investment"),
        ("land", "Land or development opportunity"),
    ]
    PROPERTY_TYPES = [
        ("residential", "Residential"),
        ("commercial", "Commercial"),
        ("industrial", "Industrial"),
        ("student", "Student accommodation"),
        ("mixed_use", "Mixed use"),
        ("land", "Land"),
    ]
    STATUS_CHOICES = [
        ("draft", "Draft"),
        ("pending", "Pending moderation"),
        ("published", "Published"),
        ("archived", "Archived"),
    ]
    building = models.ForeignKey(
        FlatBuilding, on_delete=models.PROTECT, related_name="marketplace_listings"
    )
    publisher = models.ForeignKey(User, on_delete=models.PROTECT, related_name="marketplace_listings")
    listing_type = models.CharField(max_length=30, choices=LISTING_TYPES)
    property_type = models.CharField(max_length=20, choices=PROPERTY_TYPES, default="residential")
    title = models.CharField(max_length=180)
    description = models.TextField()
    asking_price = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    rental_price = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    number_of_units = models.PositiveIntegerField(default=0)
    amenities = models.JSONField(default=list, blank=True)
    contact_email = models.EmailField(blank=True)
    contact_phone = models.CharField(max_length=64, blank=True)
    include_investment_metrics = models.BooleanField(default=False)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="draft", db_index=True)
    is_verified = models.BooleanField(default=False)
    published_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-published_at", "-created_at")

    def clean(self):
        if self.asking_price is not None and self.asking_price <= 0:
            raise ValidationError({"asking_price": "Asking price must be greater than zero."})
        if self.rental_price is not None and self.rental_price <= 0:
            raise ValidationError({"rental_price": "Rental price must be greater than zero."})
        if self.number_of_units < 0:
            raise ValidationError({"number_of_units": "Number of units cannot be negative."})

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return self.title


class SavedOpportunity(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="saved_opportunities")
    listing = models.ForeignKey(MarketplaceListing, on_delete=models.CASCADE, related_name="saved_by")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("user", "listing"), name="unique_saved_opportunity"),
        ]
        ordering = ("-created_at",)


class InvestmentEnquiry(models.Model):
    STATUS_CHOICES = [
        ("open", "Open"),
        ("responded", "Responded"),
        ("closed", "Closed"),
    ]
    listing = models.ForeignKey(MarketplaceListing, on_delete=models.CASCADE, related_name="enquiries")
    investor = models.ForeignKey(User, on_delete=models.PROTECT, related_name="investment_enquiries")
    message = models.TextField()
    contact_email = models.EmailField()
    contact_phone = models.CharField(max_length=64, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="open", db_index=True)
    response = models.TextField(blank=True)
    responded_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at",)


class InstitutionalAccessGrant(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="institutional_access_grants")
    organisation = models.ForeignKey(
        "Organisation", on_delete=models.SET_NULL, null=True, blank=True, related_name="institutional_grants"
    )
    can_view_insights = models.BooleanField(default=True)
    can_export_reports = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    granted_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="institutional_grants_issued")
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-created_at",)

    @property
    def is_current(self):
        return self.is_active and (self.expires_at is None or self.expires_at >= timezone.now())


class MarketInsightSnapshot(models.Model):
    reporting_period = models.DateField(db_index=True)
    location = models.CharField(max_length=160, blank=True, db_index=True)
    property_type = models.CharField(max_length=20, blank=True, db_index=True)
    listing_count = models.PositiveIntegerField(default=0)
    available_unit_count = models.PositiveIntegerField(default=0)
    average_rental_price = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    minimum_rental_price = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    maximum_rental_price = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    source_listing_ids = models.JSONField(default=list, blank=True)
    coverage_note = models.TextField(
        default="Based on published PropertyEmpire marketplace listings; not a complete market census."
    )
    generated_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="market_insight_snapshots")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-reporting_period", "location", "property_type")
        constraints = [
            models.UniqueConstraint(
                fields=("reporting_period", "location", "property_type"),
                name="unique_market_insight_period_scope",
            ),
        ]


class SubscriptionPlan(models.Model):
    CATEGORY_CHOICES = [
        ("individual", "Individual landlord"),
        ("professional", "Professional manager"),
        ("enterprise", "Enterprise"),
        ("marketplace", "Marketplace"),
        ("institutional", "Institutional"),
    ]
    BILLING_CYCLES = [
        ("monthly", "Monthly"),
        ("quarterly", "Quarterly"),
        ("annual", "Annual"),
        ("custom", "Custom"),
    ]
    name = models.CharField(max_length=120)
    slug = models.SlugField(max_length=140, unique=True)
    category = models.CharField(max_length=20, choices=CATEGORY_CHOICES)
    price = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True)
    billing_cycle = models.CharField(max_length=20, choices=BILLING_CYCLES, default="monthly")
    property_limit = models.PositiveIntegerField(null=True, blank=True)
    user_limit = models.PositiveIntegerField(null=True, blank=True)
    features = models.JSONField(default=list, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("category", "name")

    def clean(self):
        if self.price is not None and self.price < 0:
            raise ValidationError({"price": "Plan price cannot be negative."})

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class Subscription(models.Model):
    STATUS_CHOICES = [
        ("pending", "Pending activation"),
        ("trialing", "Trialing"),
        ("active", "Active"),
        ("past_due", "Past due"),
        ("cancelled", "Cancelled"),
    ]
    plan = models.ForeignKey(SubscriptionPlan, on_delete=models.PROTECT, related_name="subscriptions")
    subscriber = models.ForeignKey(User, on_delete=models.CASCADE, null=True, blank=True, related_name="subscriptions")
    organisation = models.ForeignKey(
        "Organisation", on_delete=models.CASCADE, null=True, blank=True, related_name="subscriptions"
    )
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="pending", db_index=True)
    starts_at = models.DateTimeField(null=True, blank=True)
    ends_at = models.DateTimeField(null=True, blank=True)
    external_reference = models.CharField(max_length=160, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at",)

    def clean(self):
        if bool(self.subscriber_id) == bool(self.organisation_id):
            raise ValidationError("A subscription must belong to exactly one user or organisation.")
        if self.ends_at and self.starts_at and self.ends_at < self.starts_at:
            raise ValidationError("Subscription end cannot precede its start.")

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    @property
    def is_current(self):
        return self.status in {"trialing", "active"} and (self.ends_at is None or self.ends_at >= timezone.now())


class SubscriptionChangeRequest(models.Model):
    STATUS_CHOICES = [
        ("pending", "Pending review"),
        ("approved", "Approved"),
        ("declined", "Declined"),
    ]
    subscription = models.ForeignKey(Subscription, on_delete=models.CASCADE, related_name="change_requests")
    requested_plan = models.ForeignKey(SubscriptionPlan, on_delete=models.PROTECT, related_name="change_requests")
    requested_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="subscription_change_requests")
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="pending", db_index=True)
    note = models.TextField(blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class SubscriptionUsage(models.Model):
    subscription = models.ForeignKey(Subscription, on_delete=models.CASCADE, related_name="usage_records")
    period_start = models.DateField()
    period_end = models.DateField()
    properties_count = models.PositiveIntegerField(default=0)
    users_count = models.PositiveIntegerField(default=0)
    marketplace_listings_count = models.PositiveIntegerField(default=0)
    recorded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("subscription", "period_start", "period_end"), name="unique_subscription_usage_period"),
        ]


class Lease(models.Model):
    STATUS_CHOICES = [
        ("draft", "Draft"),
        ("issued", "Issued for review"),
        ("accepted", "Accepted"),
        ("rejected", "Rejected"),
        ("expired", "Expired"),
    ]
    PAYMENT_METHODS = [
        ("cash", "Cash"),
        ("mobile_money", "Mobile money"),
        ("bank_transfer", "Bank transfer"),
        ("cheque", "Cheque"),
    ]
    reference = models.CharField(max_length=32, unique=True, editable=False)
    house = models.ForeignKey(House, on_delete=models.PROTECT, related_name="leases")
    tenant = models.ForeignKey(Tenant, on_delete=models.PROTECT, related_name="leases")
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="leases_created")
    template = models.ForeignKey(LeaseTemplate, on_delete=models.SET_NULL, null=True, blank=True, related_name="leases")
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="draft", db_index=True)
    commencement_date = models.DateField()
    termination_date = models.DateField()
    monthly_rent = models.DecimalField(max_digits=12, decimal_places=2)
    security_deposit = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    payment_due_day = models.PositiveSmallIntegerField(default=1)
    payment_methods = models.JSONField(default=list, blank=True)
    late_payment_terms = models.TextField(blank=True)
    utilities_terms = models.TextField(blank=True)
    additional_charges = models.TextField(blank=True)
    renewal_terms = models.TextField(blank=True)
    notice_period = models.CharField(max_length=120, blank=True)
    early_termination_terms = models.TextField(blank=True)
    rules_snapshot = models.JSONField(default=list, blank=True)
    custom_clauses = models.TextField(blank=True)
    issued_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-updated_at",)

    def clean(self):
        if self.termination_date and self.commencement_date and self.termination_date < self.commencement_date:
            raise ValidationError("Lease termination date cannot precede commencement date.")
        if self.monthly_rent is not None and self.monthly_rent <= 0:
            raise ValidationError({"monthly_rent": "Monthly rent must be greater than zero."})
        if self.security_deposit is not None and self.security_deposit < 0:
            raise ValidationError({"security_deposit": "Security deposit cannot be negative."})
        if self.payment_due_day < 1 or self.payment_due_day > 31:
            raise ValidationError({"payment_due_day": "Payment due day must be between 1 and 31."})
        if self.house_id and self.tenant_id and self.tenant.house_id != self.house_id:
            raise ValidationError("Lease tenant must currently be assigned to the lease house.")

    def save(self, *args, **kwargs):
        if not self.reference:
            self.reference = f"PE-{timezone.now():%Y%m%d}-{uuid.uuid4().hex[:8].upper()}"
        self.full_clean()
        super().save(*args, **kwargs)

    @property
    def latest_version(self):
        return self.versions.order_by("-version_number").first()

    def __str__(self):
        return self.reference


class LeaseVersion(models.Model):
    lease = models.ForeignKey(Lease, on_delete=models.CASCADE, related_name="versions")
    version_number = models.PositiveIntegerField()
    snapshot = models.JSONField(default=dict)
    pdf = models.FileField(upload_to="leases/%Y/%m/")
    content_hash = models.CharField(max_length=64)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="lease_versions_created")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-version_number",)
        constraints = [
            models.UniqueConstraint(fields=("lease", "version_number"), name="unique_lease_version_number"),
        ]

    def __str__(self):
        return f"{self.lease.reference} v{self.version_number}"


class LeaseAcknowledgement(models.Model):
    STATUS_CHOICES = [
        ("pending", "Pending review"),
        ("accepted", "Accepted"),
        ("rejected", "Rejected"),
    ]
    lease_version = models.ForeignKey(LeaseVersion, on_delete=models.CASCADE, related_name="acknowledgements")
    tenant = models.ForeignKey(Tenant, on_delete=models.PROTECT, related_name="lease_acknowledgements")
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="pending", db_index=True)
    note = models.TextField(blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("lease_version", "tenant"), name="unique_lease_acknowledgement"),
        ]

    def clean(self):
        if self.lease_version_id and self.tenant_id and self.lease_version.lease.tenant_id != self.tenant_id:
            raise ValidationError("Acknowledgement tenant must match the lease tenant.")

    def __str__(self):
        return f"{self.lease_version} - {self.tenant} ({self.status})"


class UserRole(models.Model):
    ROLE_CHOICES = [
        ("owner", "Property owner"),
        ("manager", "Property manager"),
        ("tenant", "Tenant"),
        ("investor", "Investor"),
        ("institutional", "Institutional user"),
    ]
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="property_roles")
    role = models.CharField(max_length=20, choices=ROLE_CHOICES)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("user", "role"), name="unique_user_property_role"),
        ]

    def __str__(self):
        return f"{self.user} - {self.get_role_display()}"


class Organisation(models.Model):
    name = models.CharField(max_length=160)
    slug = models.SlugField(max_length=180, unique=True)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="created_organisations")
    created_at = models.DateTimeField(auto_now_add=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ("name",)

    def __str__(self):
        return self.name


class OrganisationMembership(models.Model):
    ROLE_CHOICES = [
        ("owner", "Organisation owner"),
        ("admin", "Organisation administrator"),
        ("manager", "Property manager"),
        ("member", "Member"),
    ]
    organisation = models.ForeignKey(Organisation, on_delete=models.CASCADE, related_name="memberships")
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="organisation_memberships")
    role = models.CharField(max_length=20, choices=ROLE_CHOICES, default="member")
    is_active = models.BooleanField(default=True)
    joined_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("organisation", "user"), name="unique_organisation_membership"),
        ]

    def __str__(self):
        return f"{self.user} - {self.organisation}"


class PropertyOwnership(models.Model):
    building = models.OneToOneField(
        FlatBuilding, on_delete=models.CASCADE, related_name="ownership_record"
    )
    owner_user = models.ForeignKey(
        User, on_delete=models.PROTECT, null=True, blank=True, related_name="owned_properties"
    )
    organisation = models.ForeignKey(
        Organisation, on_delete=models.PROTECT, null=True, blank=True, related_name="owned_properties"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    def clean(self):
        if bool(self.owner_user_id) == bool(self.organisation_id):
            raise ValidationError("A property must have exactly one individual or organisation owner.")

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    @property
    def owner(self):
        return self.owner_user or self.organisation

    def __str__(self):
        return f"{self.building} - {self.owner}"


class PropertyManagerAssignment(models.Model):
    STATUS_CHOICES = [
        ("pending", "Pending invitation"),
        ("accepted", "Accepted"),
        ("declined", "Declined"),
        ("revoked", "Revoked"),
    ]
    building = models.ForeignKey(FlatBuilding, on_delete=models.CASCADE, related_name="manager_assignments")
    manager = models.ForeignKey(User, on_delete=models.PROTECT, related_name="property_assignments")
    invited_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="sent_property_assignments")
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="pending", db_index=True)
    can_manage_property = models.BooleanField(default=True)
    can_manage_tenants = models.BooleanField(default=False)
    can_manage_leases = models.BooleanField(default=False)
    can_manage_finance = models.BooleanField(default=False)
    can_manage_expenses = models.BooleanField(default=False)
    can_manage_maintenance = models.BooleanField(default=False)
    can_view_reports = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    accepted_at = models.DateTimeField(null=True, blank=True)
    revoked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=("building", "manager"), name="unique_property_manager_assignment"),
        ]

    def __str__(self):
        return f"{self.manager} - {self.building} ({self.status})"


class PropertyManagerInvitation(models.Model):
    STATUS_CHOICES = [
        ("pending", "Pending"),
        ("accepted", "Accepted"),
        ("declined", "Declined"),
        ("expired", "Expired"),
        ("cancelled", "Cancelled"),
    ]
    building = models.ForeignKey(FlatBuilding, on_delete=models.CASCADE, related_name="manager_invitations")
    invited_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="manager_invitations_sent")
    invited_user = models.ForeignKey(User, on_delete=models.PROTECT, null=True, blank=True, related_name="manager_invitations_received")
    invited_email = models.EmailField()
    token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="pending", db_index=True)
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)
    responded_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-created_at",)

    @property
    def is_open(self):
        return self.status == "pending" and self.expires_at >= timezone.now()

    def __str__(self):
        return f"{self.invited_email} - {self.building} ({self.status})"


class PropertyAuditEvent(models.Model):
    actor = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="property_audit_events")
    building = models.ForeignKey(FlatBuilding, on_delete=models.SET_NULL, null=True, blank=True, related_name="audit_events")
    action = models.CharField(max_length=80)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-created_at",)

    def __str__(self):
        return f"{self.action} ({self.created_at:%Y-%m-%d %H:%M})"


class PasswordResetCode(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="sms_password_reset_codes")
    code = models.CharField(max_length=6, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(db_index=True)
    used_at = models.DateTimeField(blank=True, null=True)

    class Meta:
        ordering = ("-created_at",)

    @property
    def is_valid(self):
        return self.used_at is None and self.expires_at >= timezone.now()

    def mark_used(self):
        self.used_at = timezone.now()
        self.save(update_fields=["used_at"])


class SMSRetryMessage(models.Model):
    STATUS_CHOICES = [
        ("pending", "Pending"),
        ("sent", "Sent"),
        ("failed", "Failed"),
    ]

    to_number = models.CharField(max_length=128, db_index=True)
    message = models.TextField()
    provider = models.CharField(max_length=32, default="textbee")
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="pending", db_index=True)
    attempts = models.PositiveIntegerField(default=0)
    max_attempts = models.PositiveIntegerField(default=5)
    next_attempt_at = models.DateTimeField(db_index=True)
    last_error = models.TextField(blank=True)
    external_id = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("next_attempt_at", "created_at")

    def __str__(self):
        return f"{self.to_number} - {self.status} ({self.attempts}/{self.max_attempts})"

# ------------------------------
# RentCharge Model (Obligation)
# ------------------------------
class RentCharge(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, blank=True, null=True, db_index=True)
    MONTH_CHOICES = [
        (1, 'January'), (2, 'February'), (3, 'March'), (4, 'April'),
        (5, 'May'), (6, 'June'), (7, 'July'), (8, 'August'),
        (9, 'September'), (10, 'October'), (11, 'November'), (12, 'December')
    ]
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="rent_charges", db_index=True)
    year = models.IntegerField()
    month = models.IntegerField(choices=MONTH_CHOICES)
    amount_due = models.DecimalField(max_digits=10, decimal_places=2)
    reminder_sent = models.BooleanField(default=False)
   

    class Meta:
        unique_together = ("tenant", "year", "month")

    def save(self, *args, **kwargs):
        # auto-set amount_due from tenant's house
        if self.amount_due is None and self.tenant and self.tenant.house:
            self.amount_due = self.tenant.house.house_rent_amount
        self.full_clean()
        super().save(*args, **kwargs)

    def clean(self):
        if self.amount_due is None or self.amount_due <= 0:
            raise ValidationError({"amount_due": "Amount due must be greater than zero."})
        if self.tenant_id and not self.tenant.house_id:
            raise ValidationError({"tenant": "A rent charge requires a tenant assigned to a house."})

    @property
    def total_paid(self):
        return self.payments.aggregate(total=Sum("amount"))["total"] or 0

    @property
    def balance(self):
        return self.amount_due - self.total_paid

    @property
    def is_paid(self):
        return self.balance <= 0

    def __str__(self):
        return f"{self.tenant.full_name} - {self.get_month_display()} {self.year}"


# ------------------------------
# Payment Model (Ledger)
# ------------------------------
class Payment(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, blank=True, null=True, db_index=True)
    PAYMENT_METHODS = [
        ('cash', 'Cash'),
        ('mobile_money', 'Mobile Money'),
        ('bank_transfer', 'Bank Transfer'),
        ('cheque', 'Cheque'),
    ]

    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE, related_name="payments")
    rent_charge = models.ForeignKey(RentCharge, on_delete=models.CASCADE, related_name="payments")
    amount = models.DecimalField(max_digits=10, decimal_places=2, db_index=True)
    payment_method = models.CharField(max_length=20, choices=PAYMENT_METHODS)
    payment_reference = models.TextField(blank=True, null=True)
    paid_at = models.DateTimeField(auto_now_add=True, db_index=True)

    def clean(self):
        super().clean()
        if self.amount is None or self.amount <= 0:
            raise ValidationError({"amount": "Payment amount must be greater than zero."})
        if self.payment_method != "cash" and not self.payment_reference:
            raise ValidationError({
                "payment_reference": "Reference required for non-cash payments"
            })
        
        if self.rent_charge and self.tenant != self.rent_charge.tenant:
            raise ValidationError("Payment tenant must match rent charge tenant")

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.amount} paid by {self.tenant.full_name} via {self.payment_method} on {self.paid_at.date()}"
    
class Issue(models.Model):

    STATUS_CHOICES = [
        ("pending", "Pending"),
        ("approved", "Approved"),
        ("in_progress", "In Progress"),
        ("resolved", "Resolved"),
    ]

    tenant = models.ForeignKey("Tenant", on_delete=models.CASCADE)
    title = models.CharField(max_length=255)
    description = models.TextField()
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="pending")

    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.title} - {self.status}"
    
class PaymentRequest(models.Model):
    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('approved', 'Approved'),
        ('rejected', 'Rejected'),
    ]
    PAYMENT_METHODS = [
        ('cash', 'Cash'),
        ('mobile_money', 'Mobile Money'),
        ('bank_transfer', 'Bank Transfer'),
        ('cheque', 'Cheque'),
    ]
    tenant = models.ForeignKey(Tenant, on_delete=models.CASCADE)
    rent_charge = models.ForeignKey(RentCharge, on_delete=models.CASCADE)
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    payment_method = models.CharField(max_length=20, choices=PAYMENT_METHODS)
    payment_reference = models.TextField(blank=True, null=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
    created_at = models.DateTimeField(auto_now_add=True)

    def clean(self):
        if self.amount is None or self.amount <= 0:
            raise ValidationError({"amount": "Payment amount must be greater than zero."})
        if self.tenant_id and self.rent_charge_id:
            if self.rent_charge.tenant_id != self.tenant_id:
                raise ValidationError(
                    {"rent_charge": "Rent charge must belong to the selected tenant."}
                )
        if self.payment_method != "cash" and not self.payment_reference:
            raise ValidationError(
                {"payment_reference": "Reference required for non-cash payments."}
            )

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)



# ------------------------------
# Worker Model (Independent Contractor)
# ------------------------------
class Worker(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="worker_profile", null=True, blank=True)
    full_name = models.CharField(max_length=100, db_index=True)
    email = models.EmailField(unique=True, db_index=True)
    phone = PhoneNumberField(unique=True, db_index=True)
    id_number = models.CharField(max_length=20, null=True, blank=True)
    skills = models.CharField(
        max_length=255,
        help_text="Comma-separated skills e.g. plumbing, electrical, carpentry",
    )
    bio = models.TextField(blank=True)
    is_active = models.BooleanField(default=True, db_index=True)
    is_approved = models.BooleanField(default=False, db_index=True, help_text="Approved by platform admin")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-created_at",)

    def __str__(self):
        return f"{self.full_name} ({self.skills})"

    @property
    def skill_list(self):
        return [s.strip() for s in (self.skills or "").split(",") if s.strip()]


# ------------------------------
# Expense Model (Building-level, House-level, or Tenant-specific)
# ------------------------------
class Expense(models.Model):
    EXPENSE_CATEGORIES = [
        ("utilities", "Utilities (Water/Electricity)"),
        ("maintenance", "Maintenance & Repairs"),
        ("taxes", "Property Taxes & Levies"),
        ("insurance", "Insurance"),
        ("cleaning", "Cleaning & Sanitation"),
        ("security", "Security"),
        ("management", "Management Fees"),
        ("advertising", "Advertising & Marketing"),
        ("supplies", "Supplies"),
        ("other", "Other"),
    ]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="expenses", db_index=True)
    flat_building = models.ForeignKey(
        FlatBuilding,
        on_delete=models.CASCADE,
        related_name="expenses",
        null=True,
        blank=True,
        db_index=True,
        help_text="Entire building expense (e.g. water bill, security). Optional if house or tenant is set.",
    )
    house = models.ForeignKey(
        House,
        on_delete=models.CASCADE,
        related_name="expenses",
        null=True,
        blank=True,
        db_index=True,
        help_text="House-specific expense (e.g. individual electricity meter).",
    )
    tenant = models.ForeignKey(
        "Tenant",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="expenses",
        db_index=True,
        help_text="Tenant-specific expense charged to this tenant (recoverable).",
    )
    category = models.CharField(max_length=20, choices=EXPENSE_CATEGORIES, default="maintenance", db_index=True)
    amount = models.DecimalField(max_digits=12, decimal_places=2, db_index=True)
    description = models.CharField(max_length=255)
    vendor = models.CharField(max_length=100, blank=True, help_text="Who was paid (worker name, utility co., etc.)")
    expense_date = models.DateField(default=datetime.now, db_index=True)
    receipt = models.FileField(upload_to="expense_receipts/", null=True, blank=True)
    is_recoverable = models.BooleanField(default=False, db_index=True,
        help_text="If checked, this expense will be charged to the tenant (added to their balance).")
    is_recovered = models.BooleanField(default=False,
        help_text="Has the tenant reimbursed this expense?")
    recovered_date = models.DateField(null=True, blank=True,
        help_text="When the tenant reimbursed this expense.")
    related_issue = models.ForeignKey(
        "Issue",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="expenses",
        help_text="Optional - maintenance issue this expense resolved",
    )
    related_bid = models.ForeignKey(
        "MaintenanceBid",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="expenses",
        help_text="Optional - worker bid this expense settled",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ("-expense_date", "-created_at")
        indexes = [
            models.Index(fields=["user", "expense_date"]),
            models.Index(fields=["flat_building", "expense_date"]),
        ]

    def clean(self):
        if self.amount is None or self.amount < 0:
            raise ValidationError({"amount": "Amount must be non-negative."})
        if not self.description:
            raise ValidationError({"description": "Description is required."})
        if self.house and self.flat_building and self.house.flat_building_id != self.flat_building.id:
            raise ValidationError({"house": "Selected house does not belong to the chosen building."})
        if self.house and not self.flat_building:
            self.flat_building = self.house.flat_building
        if self.tenant and self.house and self.tenant.house_id != self.house.id:
            raise ValidationError({"tenant": "Selected tenant does not belong to the chosen house."})
        if self.is_recoverable and not self.tenant:
            raise ValidationError("A tenant must be selected for recoverable expenses.")

    def save(self, *args, **kwargs):
        if self.tenant and not self.flat_building:
            self.flat_building = self.tenant.house.flat_building if self.tenant.house else None
        self.full_clean()
        super().save(*args, **kwargs)

    def mark_recovered(self, date=None):
        from django.utils import timezone
        self.is_recovered = True
        self.recovered_date = date or timezone.now().date()
        self.save(update_fields=["is_recovered", "recovered_date"])

    def __str__(self):
        parts = []
        if self.flat_building:
            parts.append(f"Building: {self.flat_building.building_name}")
        if self.house:
            parts.append(f"House: {self.house.house_number}")
        if self.tenant:
            parts.append(f"Tenant: {self.tenant.full_name}")
        target = ", ".join(parts) if parts else "General"
        rec = " (Recoverable)" if self.is_recoverable else ""
        paid = " (Recovered)" if self.is_recovered else ""
        return f"{self.get_category_display()} - M{self.amount} - {target}{rec}{paid}"


# ------------------------------
# MaintenanceBid Model (Worker's Bid on an Issue)
# ------------------------------
class MaintenanceBid(models.Model):
    STATUS_CHOICES = [
        ("pending", "Pending Review"),
        ("accepted", "Accepted"),
        ("rejected", "Rejected"),
        ("withdrawn", "Withdrawn"),
        ("completed", "Completed"),
    ]

    issue = models.ForeignKey(Issue, on_delete=models.CASCADE, related_name="bids", db_index=True)
    worker = models.ForeignKey(Worker, on_delete=models.CASCADE, related_name="bids", db_index=True)
    amount = models.DecimalField(max_digits=10, decimal_places=2, db_index=True)
    estimated_days = models.PositiveIntegerField(help_text="Estimated days to complete the work")
    notes = models.TextField(blank=True, help_text="Approach, materials, or any clarifications for the landlord")
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default="pending", db_index=True)
    submitted_at = models.DateTimeField(auto_now_add=True, db_index=True)
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-submitted_at",)
        constraints = [
            models.UniqueConstraint(
                fields=["issue"],
                condition=models.Q(status="accepted"),
                name="unique_accepted_bid_per_issue",
            ),
        ]

    def clean(self):
        if self.amount is None or self.amount < 0:
            raise ValidationError({"amount": "Bid amount must be non-negative."})
        if self.estimated_days is None or self.estimated_days < 1:
            raise ValidationError({"estimated_days": "Estimated days must be at least 1."})

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def accept(self):
        """Accept this bid and reject siblings."""
        from django.utils import timezone
        with transaction.atomic():
            self.status = "accepted"
            self.decided_at = timezone.now()
            self.save(update_fields=["status", "decided_at"])
            MaintenanceBid.objects.filter(issue=self.issue).exclude(pk=self.pk).update(
                status="rejected", decided_at=timezone.now()
            )
            self.issue.status = "in_progress"
            self.issue.save(update_fields=["status"])

    def reject(self):
        from django.utils import timezone
        self.status = "rejected"
        self.decided_at = timezone.now()
        self.save(update_fields=["status", "decided_at"])

    def __str__(self):
        return f"Bid M{self.amount} by {self.worker.full_name} on '{self.issue.title}' ({self.status})"
