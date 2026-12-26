from django.test import SimpleTestCase

from tennants.storage import PropertyEmpireCloudinaryStorage


class PropertyEmpireCloudinaryStorageTests(SimpleTestCase):
    def setUp(self):
        self.storage = PropertyEmpireCloudinaryStorage()

    def test_images_use_cloudinary_image_resources(self):
        self.assertEqual(self.storage._get_resource_type("houses/photo.jpg"), "image")

    def test_documents_use_cloudinary_raw_resources(self):
        for filename in ("leases/2026/03/agreement.pdf", "expense_receipts/receipt.docx"):
            with self.subTest(filename=filename):
                self.assertEqual(self.storage._get_resource_type(filename), "raw")
