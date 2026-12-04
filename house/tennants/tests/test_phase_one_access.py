from django.contrib.auth.models import User
from django.test import TestCase

from tennants.models import (
    FlatBuilding,
    PropertyManagerAssignment,
    PropertyOwnership,
    UserRole,
)
from tennants.services.property_access import (
    accessible_buildings,
    can_access_building,
    can_manage_assignment,
)


class PhaseOneAccessTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user("owner", password="pass12345")
        self.manager = User.objects.create_user("manager", email="manager@example.com", password="pass12345")
        self.other = User.objects.create_user("other", password="pass12345")
        self.building = FlatBuilding.objects.create(
            user=self.owner, building_name="Owner Building", address="Maseru", number_of_houses=1
        )
        PropertyOwnership.objects.create(building=self.building, owner_user=self.owner)

    def test_owner_access_includes_legacy_and_explicit_ownership(self):
        self.assertIn(self.building, accessible_buildings(self.owner))
        self.assertTrue(can_manage_assignment(self.owner, self.building))
        self.assertFalse(UserRole.objects.filter(user=self.owner).exists())

    def test_pending_manager_has_no_access(self):
        PropertyManagerAssignment.objects.create(
            building=self.building, manager=self.manager, invited_by=self.owner
        )
        self.assertFalse(can_access_building(self.manager, self.building))

    def test_accepted_manager_has_access_but_other_user_does_not(self):
        PropertyManagerAssignment.objects.create(
            building=self.building,
            manager=self.manager,
            invited_by=self.owner,
            status="accepted",
        )
        self.assertTrue(can_access_building(self.manager, self.building))
        self.assertFalse(can_access_building(self.other, self.building))
        self.assertFalse(can_manage_assignment(self.manager, self.building))

    def test_revoked_manager_loses_access(self):
        assignment = PropertyManagerAssignment.objects.create(
            building=self.building,
            manager=self.manager,
            invited_by=self.owner,
            status="accepted",
        )
        assignment.status = "revoked"
        assignment.save(update_fields=["status"])
        self.assertFalse(can_access_building(self.manager, self.building))
