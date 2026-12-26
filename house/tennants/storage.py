"""Cloudinary storage for the application's mixed media uploads.

``django-cloudinary-storage`` defaults to the ``image`` resource type. That
works for property photos, but lease PDFs and receipt documents must be stored
as Cloudinary ``raw`` resources. This class keeps one Django storage backend
while selecting the correct Cloudinary resource type per filename.
"""

from pathlib import PurePosixPath

from cloudinary_storage.storage import MediaCloudinaryStorage, RESOURCE_TYPES


DOCUMENT_EXTENSIONS = {
    ".pdf",
    ".doc",
    ".docx",
    ".xls",
    ".xlsx",
    ".csv",
    ".txt",
    ".zip",
}


class PropertyEmpireCloudinaryStorage(MediaCloudinaryStorage):
    """Store images as images and uploaded documents as raw Cloudinary files."""

    def _get_resource_type(self, name):
        extension = PurePosixPath(name.lower()).suffix
        if extension in DOCUMENT_EXTENSIONS:
            return RESOURCE_TYPES["RAW"]
        return RESOURCE_TYPES["IMAGE"]
