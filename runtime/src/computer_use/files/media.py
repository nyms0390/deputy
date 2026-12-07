"""The media a model can read and the extensions used for files in a run's record."""

import re

BINARY = "application/octet-stream"
PDF = "application/pdf"
MAX_MEDIA_BYTES = 5 * 1024 * 1024
MAX_IMAGE_SIDE = 2048

# MIME type to Pillow format and canonical extension. A JPEG in a run is stored as .jpg.
IMAGES = {"image/png": ("PNG", "png"), "image/jpeg": ("JPEG", "jpg"), "image/webp": ("WEBP", "webp")}
MEDIA_TYPES = {mime: extension for mime, (_, extension) in IMAGES.items()} | {PDF: "pdf"}
IMAGE_MIME = {decoder: mime for mime, (decoder, _) in IMAGES.items()}
# Other attachments retain their own extension when it fits in a stored file name.
EXTENSION = re.compile(r"\.([A-Za-z0-9]{1,10})$")
