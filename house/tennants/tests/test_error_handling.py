from django.test import Client, SimpleTestCase, override_settings
from django.test.client import RequestFactory

from tennants.views.errors import csrf_failure, permission_denied, server_error


@override_settings(DEBUG=False, ALLOWED_HOSTS=["testserver"])
class ErrorResponseTests(SimpleTestCase):
    def setUp(self):
        self.client = Client()
        self.factory = RequestFactory()

    def test_browser_errors_use_the_shared_error_page(self):
        response = self.client.get("/missing-page/")

        self.assertEqual(response.status_code, 404)
        self.assertContains(response, "We could not find that page", status_code=404)

    def test_api_not_found_returns_safe_json(self):
        response = self.client.get("/api/does-not-exist/")

        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["error"]["code"], "not_found")
        self.assertEqual(response.json()["error"]["status"], 404)

    def test_forbidden_and_server_errors_are_safe(self):
        request = self.factory.get("/private/")
        forbidden = permission_denied(request)
        server_error_response = server_error(request)

        self.assertEqual(forbidden.status_code, 403)
        self.assertContains(forbidden, "You do not have access", status_code=403)
        self.assertEqual(server_error_response.status_code, 500)
        self.assertContains(server_error_response, "Something went wrong", status_code=500)

    def test_csrf_failure_has_a_recovery_message(self):
        response = csrf_failure(self.factory.post("/submit/"))

        self.assertEqual(response.status_code, 403)
        self.assertContains(response, "security check failed", status_code=403)
