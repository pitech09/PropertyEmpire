from django import forms
from .models import (House, HouseImage, Payment, Tenant, FlatBuilding, LandlordProfile,
                     RentCharge, PaymentRequest, Worker, Expense, MaintenanceBid,
                     PropertyManagerInvitation, PropertyManagerAssignment, PropertyWorkerAssignment, Lease, LeaseTemplate, PropertyRule,
                     PropertyValuation, MarketplaceListing, InvestmentEnquiry, MaintenanceWorkOrder,
                     RentalApplication, ShowingRequest, SubscriptionPlan)
from django.contrib.auth.models import User
from django.contrib.auth.forms import UserCreationForm
from phonenumber_field.formfields import PhoneNumberField
from django.utils import timezone
from tennants.services.features import ALL_FEATURES, FEATURE_DESCRIPTIONS


class RegistrationForm(UserCreationForm):
    account_type = forms.ChoiceField(
        label="Account type",
        choices=(
            ("owner", "Landlord"),
            ("manager", "Property manager"),
            ("staff", "Property staff"),
        ),
        widget=forms.Select(attrs={"class": "form-control"}),
        help_text="Tenant accounts are created by a landlord or property manager after approval.",
    )
    first_name = forms.CharField(required=True, max_length=30)
    last_name = forms.CharField(required=True, max_length=30)
    email = forms.EmailField(required=True)
    phone = PhoneNumberField(required=True)

    class Meta:
        model = User
        fields = ["username", "first_name", "last_name", "email", "phone", "password1", "password2"]

    def clean_phone(self):
        phone = self.cleaned_data["phone"]
        if LandlordProfile.objects.filter(phone=phone).exists():
            raise forms.ValidationError("A landlord with this phone number already exists.")
        return phone


class SMSPasswordResetRequestForm(forms.Form):
    identifier = forms.CharField(
        label="Username, email, or phone",
        max_length=150,
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "Username, email, or phone"}),
    )


class SMSPasswordResetConfirmForm(forms.Form):
    code = forms.CharField(
        label="Reset code",
        min_length=6,
        max_length=6,
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "6-digit code"}),
    )
    new_password = forms.CharField(
        label="New password",
        widget=forms.PasswordInput(attrs={"class": "form-control", "placeholder": "New password"}),
    )
    confirm_password = forms.CharField(
        label="Confirm password",
        widget=forms.PasswordInput(attrs={"class": "form-control", "placeholder": "Confirm password"}),
    )

    def clean(self):
        cleaned_data = super().clean()
        if cleaned_data.get("new_password") != cleaned_data.get("confirm_password"):
            raise forms.ValidationError("Passwords do not match.")
        return cleaned_data


class HouseForm(forms.ModelForm):
    class Meta:
        model = House
        fields = '__all__'
        widgets = {
            'image': forms.ClearableFileInput(attrs={'accept': 'image/*'}),
        }

class PaymentForm(forms.ModelForm):
    class Meta:
        model = Payment
        fields = '__all__'


class TenantForm(forms.ModelForm):
    class Meta:
        model = Tenant
        fields = '__all__'

class FlatBuildingForm(forms.ModelForm):
    class Meta:
        model = FlatBuilding
        fields = '__all__'

class RentChargeForm(forms.ModelForm):
    class Meta:
        model = RentCharge
        fields = '__all__'

class PaymentInitForm(forms.ModelForm):
    class Meta:
        model = PaymentRequest
        fields ='__all__'


class RentalApplicationForm(forms.ModelForm):
    id_number = forms.CharField(
        required=True,
        max_length=10,
        label="National ID number",
        widget=forms.TextInput(attrs={"autocomplete": "off", "placeholder": "Enter your ID number"}),
    )
    income_amount = forms.DecimalField(
        required=False,
        min_value=0,
        widget=forms.NumberInput(attrs={"step": "0.01", "min": "0"}),
    )

    class Meta:
        model = RentalApplication
        fields = ["full_name", "email", "phone", "id_number", "income_amount", "occupants", "desired_move_in_date", "lease_term_months", "message"]
        widgets = {
            "occupants": forms.NumberInput(attrs={"min": "1", "max": "20"}),
            "desired_move_in_date": forms.DateInput(attrs={"type": "date"}),
            "lease_term_months": forms.NumberInput(attrs={"min": "1", "max": "60"}),
            "message": forms.Textarea(attrs={"rows": 4}),
        }


class ShowingRequestForm(forms.ModelForm):
    class Meta:
        model = ShowingRequest
        fields = ["full_name", "email", "phone", "requested_for", "notes"]
        widgets = {
            "requested_for": forms.DateTimeInput(attrs={"type": "datetime-local"}),
            "notes": forms.Textarea(attrs={"rows": 3}),
        }

    def clean_requested_for(self):
        requested_for = self.cleaned_data["requested_for"]
        if timezone.is_naive(requested_for):
            requested_for = timezone.make_aware(requested_for)
        if requested_for <= timezone.now():
            raise forms.ValidationError("Choose a future date and time for the showing.")
        return requested_for


class SubscriptionPlanAdminForm(forms.ModelForm):
    """Edit plan entitlements with checkboxes instead of raw JSON."""

    features = forms.MultipleChoiceField(
        label="Included features",
        choices=[
            (
                feature_key,
                f"{feature_key.replace('_', ' ').title()} — "
                f"{FEATURE_DESCRIPTIONS.get(feature_key, 'Subscription feature')}",
            )
            for feature_key in ALL_FEATURES
        ],
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text="Select the features included in this plan. The selections are stored automatically; JSON syntax is not required.",
    )

    class Meta:
        model = SubscriptionPlan
        fields = "__all__"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        current_features = self.instance.features if self.instance and self.instance.pk else []
        if isinstance(current_features, dict):
            current_features = [key for key, enabled in current_features.items() if enabled]
        self.initial["features"] = [
            feature_key for feature_key in current_features if feature_key in dict(self.fields["features"].choices)
        ]

    def clean_features(self):
        return list(self.cleaned_data.get("features", []))


# ------------------------------
# Worker Registration Form
# ------------------------------
class WorkerRegistrationForm(UserCreationForm):
    full_name = forms.CharField(max_length=100, required=True)
    email = forms.EmailField(required=True)
    phone = PhoneNumberField(required=True)
    id_number = forms.CharField(max_length=20, required=False)
    country = forms.CharField(max_length=80, required=False)
    region = forms.CharField(max_length=100, required=False, label="State / province / district")
    locality = forms.CharField(max_length=100, required=False, label="City / town / locality")
    skills = forms.CharField(
        max_length=255, required=True,
        help_text="Comma-separated skills e.g. plumbing, electrical, carpentry",
        widget=forms.TextInput(attrs={"placeholder": "e.g. painting, electrical, plumbing"})
    )
    bio = forms.CharField(
        widget=forms.Textarea(attrs={"rows": 3, "placeholder": "Briefly describe your experience"}),
        required=False
    )

    class Meta:
        model = User
        fields = ["username", "full_name", "email", "phone", "id_number", "country", "region", "locality", "skills", "bio", "password1", "password2"]

    def save(self, commit=True):
        user = super().save(commit=False)
        user.set_password(self.cleaned_data["password1"])
        if commit:
            user.save()
            Worker.objects.create(
                user=user,
                full_name=self.cleaned_data["full_name"],
                email=self.cleaned_data["email"],
                phone=self.cleaned_data["phone"],
                id_number=self.cleaned_data.get("id_number", ""),
                country=self.cleaned_data.get("country", ""),
                region=self.cleaned_data.get("region", ""),
                locality=self.cleaned_data.get("locality", ""),
                skills=self.cleaned_data["skills"],
                bio=self.cleaned_data.get("bio", ""),
                is_approved=False,
            )
        return user


# ------------------------------
# Worker Profile Update Form
# ------------------------------
class WorkerProfileForm(forms.ModelForm):
    class Meta:
        model = Worker
        fields = ["full_name", "phone", "id_number", "country", "region", "locality", "skills", "bio"]
        widgets = {
            "skills": forms.TextInput(attrs={"placeholder": "e.g. painting, electrical, plumbing"}),
            "bio": forms.Textarea(attrs={"rows": 3}),
        }


# ------------------------------
# Maintenance Bid Form (for workers)
# ------------------------------
class MaintenanceBidForm(forms.ModelForm):
    class Meta:
        model = MaintenanceBid
        fields = ["amount", "estimated_days", "notes"]
        widgets = {
            "amount": forms.NumberInput(attrs={
                "class": "form-control",
                "step": "0.01",
                "min": "0",
                "placeholder": "0.00",
            }),
            "estimated_days": forms.NumberInput(attrs={
                "class": "form-control",
                "min": "1",
                "placeholder": "e.g. 3",
            }),
            "notes": forms.Textarea(attrs={
                "class": "form-control",
                "rows": 5,
                "placeholder": "Describe your approach, materials needed, and any clarifications for the landlord.",
            }),
        }


class MaintenanceCompletionForm(forms.ModelForm):
    class Meta:
        model = MaintenanceWorkOrder
        fields = ["completion_notes", "completion_proof"]
        widgets = {
            "completion_notes": forms.Textarea(attrs={
                "class": "form-control",
                "rows": 5,
                "placeholder": "Explain what was completed, materials used, and anything the landlord should know.",
            }),
            "completion_proof": forms.ClearableFileInput(attrs={
                "class": "form-control",
                "accept": "image/*,.pdf",
            }),
        }
        help_texts = {
            "completion_proof": "Upload a completion photo or PDF receipt/report (max 10MB).",
        }

    def clean_completion_proof(self):
        proof = self.cleaned_data.get("completion_proof")
        if proof and proof.size > 10 * 1024 * 1024:
            raise forms.ValidationError("Completion proof must be 10MB or smaller.")
        return proof


# ------------------------------
# Expense Form
# ------------------------------
class ExpenseForm(forms.ModelForm):
    class Meta:
        model = Expense
        fields = ["flat_building", "house", "tenant", "category", "amount", "description", "vendor", "expense_date", "receipt", "is_recoverable"]
        widgets = {
            "expense_date": forms.DateInput(attrs={"type": "date"}),
            "description": forms.TextInput(attrs={"placeholder": "What was this expense for?"}),
            "vendor": forms.TextInput(attrs={"placeholder": "Who was paid?"}),
            "receipt": forms.ClearableFileInput(),
        }
        help_texts = {
            "is_recoverable": "Check if this expense should be charged back to the tenant (e.g. excess water usage)",
        }

    def __init__(self, user=None, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if user:
            self.fields["flat_building"].queryset = FlatBuilding.objects.filter(user=user)
            self.fields["house"].queryset = House.objects.filter(user=user)
            self.fields["tenant"].queryset = Tenant.objects.filter(house__user=user, is_active=True)
            # Prioritize tenant when recoverable
            self.fields["tenant"].required = False


# ------------------------------
# House Image Form (up to 5 pictures)
# ------------------------------
class HouseImageForm(forms.ModelForm):
    class Meta:
        model = HouseImage
        fields = ["image", "caption", "sort_order"]
        widgets = {
            "image": forms.ClearableFileInput(attrs={"accept": "image/*"}),
            "caption": forms.TextInput(attrs={"placeholder": "Optional caption (e.g. Living Room, Kitchen)"}),
            "sort_order": forms.NumberInput(attrs={"min": 0, "max": 100}),
        }
        help_texts = {
            "image": "Upload a photo (JPG, PNG, GIF, WebP). Max size: 5MB.",
        }

    def __init__(self, house=None, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.house = house

    def clean_image(self):
        image = self.cleaned_data.get("image")
        if image:
            import os
            ext = os.path.splitext(image.name)[1].lower().lstrip(".")
            if ext not in HouseImage.ALLOWED_EXTENSIONS:
                raise forms.ValidationError(f"Image format not supported. Allowed: {', '.join(HouseImage.ALLOWED_EXTENSIONS)}")
            if image.size > HouseImage.MAX_FILE_SIZE_MB * 1024 * 1024:
                raise forms.ValidationError(f"Image must be less than {HouseImage.MAX_FILE_SIZE_MB}MB.")
        return image

    def clean(self):
        cleaned_data = super().clean()
        if self.house:
            from django.core.exceptions import ValidationError as VE
            existing = self.house.images.count()
            if existing >= HouseImage.MAX_IMAGES:
                raise VE(f"Maximum of {HouseImage.MAX_IMAGES} images allowed. Please delete one before adding another.")
        return cleaned_data


class ManagerInvitationForm(forms.Form):
    manager_email = forms.EmailField(label="Registered manager email")
    can_manage_property = forms.BooleanField(required=False, initial=True)
    can_manage_tenants = forms.BooleanField(required=False)
    can_manage_leases = forms.BooleanField(required=False)
    can_manage_finance = forms.BooleanField(required=False)
    can_manage_expenses = forms.BooleanField(required=False)
    can_manage_maintenance = forms.BooleanField(required=False)
    can_view_reports = forms.BooleanField(required=False, initial=True)

    def __init__(self, *args, building=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.building = building

    def clean_manager_email(self):
        email = self.cleaned_data["manager_email"].lower().strip()
        if not User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("The manager must have a registered account first.")
        if self.building and PropertyManagerInvitation.objects.filter(
            building=self.building, invited_email__iexact=email, status="pending"
        ).exists():
            raise forms.ValidationError("An invitation is already pending for this manager.")
        return email


class StaffInvitationForm(ManagerInvitationForm):
    manager_email = forms.EmailField(label="Registered staff email")

    def clean_manager_email(self):
        email = super().clean_manager_email()
        if self.building and PropertyManagerAssignment.objects.filter(
            building=self.building,
            manager__email__iexact=email,
            assignment_type="staff",
            status__in=("pending", "accepted"),
        ).exists():
            raise forms.ValidationError("This staff member is already assigned to the property.")
        return email


class WorkerAssignmentForm(forms.Form):
    worker_email = forms.EmailField(label="Registered worker email")

    def __init__(self, *args, building=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.building = building

    def clean_worker_email(self):
        email = self.cleaned_data["worker_email"].lower().strip()
        worker = Worker.objects.filter(email__iexact=email, is_active=True).first()
        if worker is None:
            raise forms.ValidationError("The worker must register first and have an active profile.")
        if self.building and PropertyWorkerAssignment.objects.filter(
            building=self.building, worker=worker, status="active"
        ).exists():
            raise forms.ValidationError("This worker is already assigned to the property.")
        return email


class LeaseTemplateForm(forms.ModelForm):
    class Meta:
        model = LeaseTemplate
        fields = ["name", "property_type", "clauses"]


class PropertyRuleForm(forms.ModelForm):
    class Meta:
        model = PropertyRule
        fields = ["name", "description", "is_active"]


class LeaseForm(forms.ModelForm):
    payment_methods = forms.CharField(
        required=False,
        widget=forms.TextInput(attrs={"placeholder": "cash, mobile_money, bank_transfer"}),
    )

    class Meta:
        model = Lease
        fields = [
            "house", "tenant", "template", "commencement_date", "termination_date",
            "monthly_rent", "security_deposit", "payment_due_day", "payment_methods",
            "late_payment_terms", "utilities_terms", "additional_charges", "renewal_terms",
            "notice_period", "early_termination_terms", "custom_clauses",
        ]
        widgets = {
            "commencement_date": forms.DateInput(attrs={"type": "date"}),
            "termination_date": forms.DateInput(attrs={"type": "date"}),
            "payment_methods": forms.TextInput(attrs={"placeholder": "cash, mobile_money, bank_transfer"}),
            "late_payment_terms": forms.Textarea(attrs={"rows": 3}),
            "utilities_terms": forms.Textarea(attrs={"rows": 3}),
            "additional_charges": forms.Textarea(attrs={"rows": 3}),
            "renewal_terms": forms.Textarea(attrs={"rows": 3}),
            "early_termination_terms": forms.Textarea(attrs={"rows": 3}),
            "custom_clauses": forms.Textarea(attrs={"rows": 5}),
        }

    def clean_payment_methods(self):
        value = self.cleaned_data.get("payment_methods")
        if isinstance(value, list):
            return value
        methods = [item.strip() for item in (value or "").split(",") if item.strip()]
        valid = {key for key, _label in Lease.PAYMENT_METHODS}
        invalid = [item for item in methods if item not in valid]
        if invalid:
            raise forms.ValidationError("Unsupported payment method: " + ", ".join(invalid))
        return methods


class LeaseReviewForm(forms.Form):
    note = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 4}))


class PropertyValuationForm(forms.ModelForm):
    class Meta:
        model = PropertyValuation
        fields = ["value", "valuation_date", "source", "notes", "is_verified"]
        widgets = {
            "valuation_date": forms.DateInput(attrs={"type": "date"}),
            "notes": forms.Textarea(attrs={"rows": 3}),
        }


class MarketplaceListingForm(forms.ModelForm):
    amenities_text = forms.CharField(
        required=False,
        label="Amenities",
        help_text="Enter comma-separated amenities.",
    )

    class Meta:
        model = MarketplaceListing
        fields = [
            "building", "listing_type", "property_type", "title", "description",
            "asking_price", "rental_price", "number_of_units", "amenities_text",
            "contact_email", "contact_phone", "include_investment_metrics",
        ]

    def __init__(self, *args, buildings=None, **kwargs):
        super().__init__(*args, **kwargs)
        if buildings is not None:
            self.fields["building"].queryset = buildings
        if self.instance and self.instance.pk:
            self.fields["amenities_text"].initial = ", ".join(self.instance.amenities or [])

    def save(self, commit=True):
        listing = super().save(commit=False)
        listing.amenities = [item.strip() for item in self.cleaned_data.get("amenities_text", "").split(",") if item.strip()]
        if commit:
            listing.save()
        return listing


class InvestmentEnquiryForm(forms.ModelForm):
    class Meta:
        model = InvestmentEnquiry
        fields = ["message", "contact_email", "contact_phone"]
        widgets = {
            "message": forms.Textarea(attrs={"rows": 5, "placeholder": "What would you like to know about this opportunity?"}),
        }
