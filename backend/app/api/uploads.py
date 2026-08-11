"""Photo uploads."""

import asyncio
import hashlib
import logging
import uuid
from typing import Annotated

from fastapi import APIRouter, File, Request, Response, UploadFile

from app.api.auth import CurrentCustomer, SettingsDep
from app.api.errors import ApiError, not_found, too_many_requests
from app.db.files import (
    MAX_UPLOAD_BYTES,
    UnsupportedImage,
    read_upload,
    sanitise_image,
    save_upload,
)
from app.db.redis import RedisDep, retry_after
from app.db.session import SessionDep
from app.models.chat import UploadResponse
from app.models.tables import Attachment

router = APIRouter(prefix="/ai/v1", tags=["uploads"])
logger = logging.getLogger("app.uploads")

# Room for the multipart framing around the file.
_MAX_BODY_BYTES = MAX_UPLOAD_BYTES + 64 * 1024


def _too_large() -> ApiError:
    return ApiError(413, "The photo must be 5 MB or smaller")


@router.post("/uploads", status_code=201)
async def upload(
    request: Request,
    file: Annotated[UploadFile, File()],
    customer_id: CurrentCustomer,
    session: SessionDep,
    redis: RedisDep,
    settings: SettingsDep,
) -> UploadResponse:
    limit = settings.message_rate_limit
    if wait := await retry_after(redis, f"rate:uploads:{customer_id}", limit, 60):
        raise too_many_requests(wait)
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > _MAX_BODY_BYTES:
        raise _too_large()
    content = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(content) > MAX_UPLOAD_BYTES:
        raise _too_large()
    try:
        clean, content_type = await asyncio.to_thread(sanitise_image, content)
    except UnsupportedImage:
        raise ApiError(415, "Send a JPEG, PNG or WebP photo") from None
    if len(clean) > MAX_UPLOAD_BYTES:
        raise _too_large()

    attachment = Attachment(
        id=uuid.uuid4(),
        customer_id=customer_id,
        content_type=content_type,
        size_bytes=len(clean),
        sha256=hashlib.sha256(clean).hexdigest(),
    )
    # The file first: a row must never point at nothing.
    await asyncio.to_thread(save_upload, settings.upload_dir, str(attachment.id), clean)
    session.add(attachment)
    await session.commit()
    logger.info("photo uploaded")
    return UploadResponse(attachment_id=attachment.id)


@router.get("/attachments/{attachment_id}")
async def get_attachment(
    attachment_id: str,
    customer_id: CurrentCustomer,
    session: SessionDep,
    settings: SettingsDep,
) -> Response:
    """The photo, to the customer who uploaded it. Anyone else gets 404."""
    try:
        wanted = uuid.UUID(attachment_id)
    except ValueError:
        raise not_found("Attachment") from None
    attachment = await session.get(Attachment, wanted)
    if attachment is None or attachment.customer_id != customer_id:
        raise not_found("Attachment")
    try:
        content = await asyncio.to_thread(read_upload, settings.upload_dir, str(wanted))
    except OSError:
        raise not_found("Attachment") from None
    return Response(
        content,
        media_type=attachment.content_type,
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"},
    )
