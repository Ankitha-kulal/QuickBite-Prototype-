"""Uploaded photos on local disk, named by attachment id. Checked and re-encoded on the way in."""

import io
import warnings
from pathlib import Path

from PIL import Image, ImageOps

MAX_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_PIXELS = 40_000_000
FORMATS = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp"}


class UnsupportedImage(ValueError):
    pass


def sanitise_image(content: bytes) -> tuple[bytes, str]:
    """The picture without its metadata (location, device), and its type, judged by content."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(content), formats=list(FORMATS)) as image:
                if image.width * image.height > MAX_PIXELS:
                    raise UnsupportedImage("too many pixels")
                kind = image.format
                upright = ImageOps.exif_transpose(image)
                upright.info.pop("exif", None)
                upright.info.pop("xmp", None)
                buffer = io.BytesIO()
                upright.save(buffer, kind)
    except UnsupportedImage:
        raise
    except Exception as error:  # Pillow raises many types for broken files
        raise UnsupportedImage(type(error).__name__) from error
    return buffer.getvalue(), FORMATS[kind]


def save_upload(upload_dir: str, attachment_id: str, content: bytes) -> None:
    directory = Path(upload_dir)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / attachment_id).write_bytes(content)


def read_upload(upload_dir: str, attachment_id: str) -> bytes:
    return (Path(upload_dir) / attachment_id).read_bytes()
