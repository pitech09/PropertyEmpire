from django.urls import path
from tennants.views.tenants import initiate_payment, report_issue, tenant_dashboard,  health
from tennants.views.web import (dashboard, BuildingListViewWeb, BuildingDetailViewWeb,
                    landlord_financial_dashboard, owner_dashboard,
                    reports, export_payments_csv, export_tenants_csv,
                    BuildingCreateViewWeb, BuildingUpdateViewWeb, BuildingDeleteViewWeb,
                    HouseListViewWeb, HouseDetailViewWeb,
                    HouseCreateViewWeb, HouseUpdateViewWeb, HouseDeleteViewWeb,
                    house_images, house_image_delete,
                    TenantListViewWeb, TenantDetailViewWeb,
                    TenantCreateViewWeb, TenantUpdateViewWeb, TenantDeleteViewWeb,
                    PaymentListViewWeb, PaymentDetailViewWeb,
                    PaymentCreateViewWeb, PaymentUpdateViewWeb,
                    RentChargeListViewWeb, RentChargeDetailViewWeb,
                    RentChargeCreateViewWeb, RentChargeUpdateViewWeb,
                    bulk_create_rent_charges, send_rent_reminders,
                    PaymentRequestListViewWeb, PaymentRequestDetailViewWeb,
                    PaymentRequestCreateViewWeb, PaymentRequestUpdateViewWeb,
                    approve_payment_request, reject_payment_request,
                    IssueListViewWeb, IssueDetailViewWeb, IssueUpdateViewWeb,
                    expense_list, expense_create, expense_edit, expense_delete,
                    issue_bids, accept_bid, reject_bid)

from tennants.views.api import (
                    TenantListView, TenantDetailView,
                    HouseListView, HouseDetailView,
                    FlatBuildingListView, FlatBuildingDetailView,
                    PaymentListView, PaymentDetailView,
                    RentChargeListView, RentChargeDetailView,
                    RegisterAdminView, admin_login, user_login)
from tennants.views.auth import AdminLogoutView, login_view, RegisterUserView, AdminLogoutView
from tennants.views.management import (
    manager_dashboard, management_assignments, invite_manager, invite_staff,
    assign_worker, respond_to_invitation, revoke_assignment, revoke_worker_assignment,
)
from tennants.views.leases import (
    lease_list, lease_create, lease_detail, lease_issue, lease_pdf,
    tenant_leases, tenant_review_lease, lease_template_create,
    property_rule_create, lease_checklist_update, lease_renew,
)
from tennants.views.investment import (
    investment_dashboard, valuation_create, automated_valuation_create, export_investment_csv,
    export_investment_xlsx, export_investment_pdf,
)
from tennants.views.marketplace import (
    marketplace_list, marketplace_detail, listing_create, marketplace_my_listings,
    toggle_saved_opportunity, saved_opportunities, investment_enquiry_create,
    investment_enquiry_respond, authorised_investment_report,
)
from tennants.views.insights import institutional_dashboard, institutional_report_csv
from tennants.views.subscriptions import (
    subscription_dashboard, subscription_request_change, subscription_record_usage,
    subscription_cancel, subscription_reactivate, subscription_purchase,
)
from tennants.views.subscription_payments import (
    subscription_initiate_payment,
    subscription_payment_submit_proof,
    subscription_payments_verification,
    subscription_payment_detail,
    subscription_payment_approve,
    subscription_payment_reject,
)
from tennants.views.leasing import (
    rental_application_create, showing_request_create,
    rental_application_list, rental_application_review,
    rental_application_convert, showing_request_review, showing_request_list,
)

# urlpatterns = [
#     path('tennants/', TenantListView.as_view(), name = 'tennant-list'),
#     path('tennants/<int:pk>/', TenantDetailView.as_view(),name ='tennants-list'),

#     path("houses/", HouseListView.as_view(), name="house-list"),
#     path('houses/<int:pk>/', HouseDetailView.as_view(), name = 'house-detail'),
#     path('admin/logout/', AdminLogoutView.as_view(), name='admin_logout'),
#     path('user/login/', user_login, name='admin_login'),
    
#     path("flats/", FlatBuildingListView.as_view(), name="flat-list"),
#     path('flats/new/api', FlatBuildingDetailView.as_view(), name='flat-update'),
#     path('flats/api/<int:pk>/', FlatBuildingDetailView.as_view(), name='flat-detail'),
#     path('payments/api', PaymentListView.as_view(), name='payment-list'),
#     path('register/user/api', RegisterUserView.as_view(), name='register-user'),
# ]
urlpatterns = [
    # ========================================
    # WEB INTERFACE (Template-based)
    # ========================================
    path('', dashboard, name='dashboard'),
    path('health/', health, name='health_check'),
    path('financials/', landlord_financial_dashboard, name='landlord_financial_dashboard'),
    path('owner/dashboard/', owner_dashboard, name='owner_dashboard'),
    path('manager/dashboard/', manager_dashboard, name='manager_dashboard'),
    path('management/assignments/', management_assignments, name='management_assignments'),
    path('management/buildings/<int:building_pk>/invite/', invite_manager, name='invite_manager'),
    path('management/buildings/<int:building_pk>/invite-staff/', invite_staff, name='invite_staff'),
    path('management/buildings/<int:building_pk>/assign-worker/', assign_worker, name='assign_worker'),
    path('management/invitations/<uuid:token>/<str:response>/', respond_to_invitation, name='respond_to_invitation'),
    path('management/assignments/<int:assignment_pk>/revoke/', revoke_assignment, name='revoke_assignment'),
    path('management/worker-assignments/<int:assignment_pk>/revoke/', revoke_worker_assignment, name='revoke_worker_assignment'),
    path('leases/', lease_list, name='lease_list'),
    path('leases/add/', lease_create, name='lease_create'),
    path('leases/<int:pk>/', lease_detail, name='lease_detail'),
    path('leases/<int:pk>/issue/', lease_issue, name='lease_issue'),
    path('leases/<int:pk>/renew/', lease_renew, name='lease_renew'),
    path('leases/checklist/<int:item_pk>/', lease_checklist_update, name='lease_checklist_update'),
    path('leases/versions/<int:version_pk>/download/', lease_pdf, name='lease_pdf'),
    path('lease-templates/add/', lease_template_create, name='lease_template_create'),
    path('buildings/<int:building_pk>/rules/add/', property_rule_create, name='property_rule_create'),
    path('investment/', investment_dashboard, name='investment_dashboard'),
    path('investment/buildings/<int:building_pk>/valuation/', valuation_create, name='valuation_create'),
    path('investment/buildings/<int:building_pk>/automated-valuation/', automated_valuation_create, name='automated_valuation_create'),
    path('investment/export.csv', export_investment_csv, name='export_investment_csv'),
    path('investment/export.xlsx', export_investment_xlsx, name='export_investment_xlsx'),
    path('investment/export.pdf', export_investment_pdf, name='export_investment_pdf'),
    path('marketplace/', marketplace_list, name='marketplace_list'),
    path('marketplace/<int:pk>/', marketplace_detail, name='marketplace_detail'),
    path('marketplace/publish/', listing_create, name='marketplace_listing_create'),
    path('marketplace/mine/', marketplace_my_listings, name='marketplace_my_listings'),
    path('marketplace/<int:pk>/save/', toggle_saved_opportunity, name='marketplace_toggle_saved'),
    path('marketplace/saved/', saved_opportunities, name='marketplace_saved'),
    path('marketplace/<int:pk>/enquire/', investment_enquiry_create, name='marketplace_enquiry_create'),
    path('marketplace/enquiries/<int:pk>/respond/', investment_enquiry_respond, name='marketplace_enquiry_respond'),
    path('marketplace/<int:pk>/investment-report/', authorised_investment_report, name='marketplace_investment_report'),
    path('insights/institutional/', institutional_dashboard, name='institutional_dashboard'),
    path('insights/institutional/export.csv', institutional_report_csv, name='institutional_report_csv'),
    path('subscriptions/', subscription_dashboard, name='subscription_dashboard'),
    path('subscriptions/request-change/', subscription_request_change, name='subscription_request_change'),
    path('subscriptions/purchase/', subscription_purchase, name='subscription_purchase'),
    path('subscriptions/record-usage/', subscription_record_usage, name='subscription_record_usage'),
    path('subscriptions/cancel/', subscription_cancel, name='subscription_cancel'),
    path('subscriptions/reactivate/', subscription_reactivate, name='subscription_reactivate'),
    path('subscriptions/pay/<int:invoice_pk>/', subscription_initiate_payment, name='subscription_pay'),
    path('subscriptions/pay/<int:payment_pk>/proof/', subscription_payment_submit_proof, name='subscription_payment_submit_proof'),
    path('subscriptions/verification/', subscription_payments_verification, name='subscription_payments_verification'),
    path('subscriptions/verification/<int:payment_pk>/', subscription_payment_detail, name='subscription_payment_detail'),
    path('subscriptions/verification/<int:payment_pk>/approve/', subscription_payment_approve, name='subscription_payment_approve'),
    path('subscriptions/verification/<int:payment_pk>/reject/', subscription_payment_reject, name='subscription_payment_reject'),
    path('properties/<int:house_pk>/apply/', rental_application_create, name='rental_application_create'),
    path('properties/<int:house_pk>/showing/', showing_request_create, name='showing_request_create'),
    path('applications/', rental_application_list, name='rental_application_list'),
    path('applications/<int:pk>/', rental_application_review, name='rental_application_review'),
    path('applications/<int:pk>/convert/', rental_application_convert, name='rental_application_convert'),
    path('showings/', showing_request_list, name='showing_request_list'),
    path('showings/<int:pk>/review/', showing_request_review, name='showing_request_review'),

    # Reports
    path('reports/', reports, name='reports'),
    path('reports/export/payments.csv', export_payments_csv, name='export_payments_csv'),
    path('reports/export/tenants.csv', export_tenants_csv, name='export_tenants_csv'),

    # Buildings

    path('buildings/', BuildingListViewWeb.as_view(), name='building_list'),
    path('buildings/add/', BuildingCreateViewWeb.as_view(), name='building_add'),
    path('buildings/<int:pk>/', BuildingDetailViewWeb.as_view(), name='building_detail'),
    path('buildings/<int:pk>/edit/', BuildingUpdateViewWeb.as_view(), name='building_edit'),
    path('buildings/<int:pk>/delete/', BuildingDeleteViewWeb.as_view(), name='building_delete'),
    
    # Houses
    path('houses/', HouseListViewWeb.as_view(), name='house_list'),
    path('houses/add/', HouseCreateViewWeb.as_view(), name='house_add'),
    path('houses/<int:pk>/', HouseDetailViewWeb.as_view(), name='house_detail'),
    path('houses/<int:pk>/edit/', HouseUpdateViewWeb.as_view(), name='house_edit'),
    path('houses/<int:pk>/delete/', HouseDeleteViewWeb.as_view(), name='house_delete'),
    path('houses/<int:house_pk>/images/', house_images, name='house_images'),
    path('houses/<int:house_pk>/images/<int:image_pk>/delete/', house_image_delete, name='house_image_delete'),

    # Tenants
    path('tenants/', TenantListViewWeb.as_view(), name='tenant_list'),
    path('tenants/add/', TenantCreateViewWeb.as_view(), name='tenant_add'),
    path('tenants/<int:pk>/', TenantDetailViewWeb.as_view(), name='tenant_detail'),
    path('tenants/<int:pk>/edit/', TenantUpdateViewWeb.as_view(), name='tenant_edit'),
    path('tenants/<int:pk>/delete/', TenantDeleteViewWeb.as_view(), name='tenant_delete'), 

  

    # Payments
    path('payments/', PaymentListViewWeb.as_view(), name='payment_list'),
    path('payments/add/', PaymentCreateViewWeb.as_view(), name='payment_add'),
    path('payments/<int:pk>/', PaymentDetailViewWeb.as_view(), name='payment_detail'),
    path('payments/<int:pk>/edit/', PaymentUpdateViewWeb.as_view(), name='payment_edit'),

    #paymentrequest
    path('payment-requests/', PaymentRequestListViewWeb.as_view(), name='payment_request_list'),
    path('payment-requests/add/', PaymentRequestCreateViewWeb.as_view(), name='payment_request_add'),
    path('payment-requests/<int:pk>/', PaymentRequestDetailViewWeb.as_view(), name='payment_request_detail'),
    path('payment-requests/<int:pk>/edit/', PaymentRequestUpdateViewWeb.as_view(), name='payment_request_edit'),
    path('payment-requests/<int:pk>/approve/', approve_payment_request, name='payment_request_approve'),
    path('payment-requests/<int:pk>/reject/', reject_payment_request, name='payment_request_reject'),

    # Rent Charges
    path('rent-charges/', RentChargeListViewWeb.as_view(), name='rent_charge_list'),
    path('rent-charges/add/', RentChargeCreateViewWeb.as_view(), name='rent_charge_add'),
    path('rent-charges/<int:pk>/', RentChargeDetailViewWeb.as_view(), name='rent_charge_detail'),
    path('rent-charges/<int:pk>/edit/', RentChargeUpdateViewWeb.as_view(), name='rent_charge_edit'),
    path('rent-charges/bulk-create/', bulk_create_rent_charges, name='rent_charge_bulk_create'),
    

    # notifications
    path('send-rent-reminders/', send_rent_reminders, name='send_rent_reminders'),

    # Issues
    path('issues/', IssueListViewWeb.as_view(), name='issue_list'),
    path('issues/<int:pk>/', IssueDetailViewWeb.as_view(), name='issue_detail'),
    path('issues/<int:pk>/edit/', IssueUpdateViewWeb.as_view(), name='issue_edit'),

    # Expenses
    path('expenses/', expense_list, name='expense_list'),
    path('expenses/add/', expense_create, name='expense_add'),
    path('expenses/<int:pk>/edit/', expense_edit, name='expense_edit'),
    path('expenses/<int:pk>/delete/', expense_delete, name='expense_delete'),

    # Bid reviews (landlord reviews worker bids on an issue)
    path('issues/<int:issue_id>/bids/', issue_bids, name='issue_bids'),
    path('bids/<int:bid_id>/accept/', accept_bid, name='accept_bid'),
    path('bids/<int:bid_id>/reject/', reject_bid, name='reject_bid'),
]


urlpatterns += [        
    path("tenant/dashboard/", tenant_dashboard, name="tenant_dashboard"),
    path("tenant/report/", report_issue, name="report_issue"),
    path("tenant/payment/initiate/<int:charge_id>/", initiate_payment, name="initiate_payment"),
    path("tenant/leases/", tenant_leases, name="tenant_leases"),
    path("tenant/leases/versions/<int:version_pk>/<str:decision>/", tenant_review_lease, name="tenant_review_lease"),
]

# Worker portal URLs
from tennants.views.workers import (
    worker_register, worker_dashboard, worker_place_bid,
    worker_my_bids, worker_withdraw_bid, worker_submit_completion, worker_profile
)

urlpatterns += [
    path("workers/register/", worker_register, name="worker_register"),
    path("workers/dashboard/", worker_dashboard, name="worker_dashboard_api"),
    path("workers/issues/<int:issue_id>/bid/", worker_place_bid, name="worker_place_bid"),
    path("workers/bids/", worker_my_bids, name="worker_my_bids"),
    path("workers/bids/<int:bid_id>/withdraw/", worker_withdraw_bid, name="worker_withdraw_bid"),
    path("workers/work-orders/<int:work_order_id>/completion/", worker_submit_completion, name="worker_submit_completion"),
    path("workers/profile/", worker_profile, name="worker_profile"),
]

# Versioned DRF endpoints. The unversioned paths above are the existing
# template views, so API clients must use /api/v1/ to avoid route collisions.
urlpatterns += [
    path("v1/tenants/", TenantListView.as_view(), name="api-tenant-list"),
    path("v1/tenants/<int:pk>/", TenantDetailView.as_view(), name="api-tenant-detail"),
    path("v1/houses/", HouseListView.as_view(), name="api-house-list"),
    path("v1/houses/<int:pk>/", HouseDetailView.as_view(), name="api-house-detail"),
    path("v1/buildings/", FlatBuildingListView.as_view(), name="api-building-list"),
    path("v1/buildings/<int:pk>/", FlatBuildingDetailView.as_view(), name="api-building-detail"),
    path("v1/payments/", PaymentListView.as_view(), name="api-payment-list"),
    path("v1/payments/<int:pk>/", PaymentDetailView.as_view(), name="api-payment-detail"),
    path("v1/rent-charges/", RentChargeListView.as_view(), name="api-rent-charge-list"),
    path("v1/rent-charges/<int:pk>/", RentChargeDetailView.as_view(), name="api-rent-charge-detail"),
    path("admin/login/", admin_login, name="api-admin-login"),
    path("login/", user_login, name="api-login"),
    path("register/admin/", RegisterAdminView.as_view(), name="api-register-admin"),
]
