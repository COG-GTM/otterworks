"""Document pinning service for workspace favorites."""

from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.document import Comment, Document, DocumentPin, DocumentVersion

MAX_PINS_PER_USER = 25


class PinLimitExceededError(Exception):
    """Raised when a user attempts to exceed their pinned document quota."""


class DocumentPinService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def pin_document(
        self,
        user_id: UUID,
        document_id: UUID,
        label: str | None = None,
        max_pins: int = MAX_PINS_PER_USER,
    ) -> DocumentPin:
        existing_result = await self.db.execute(
            select(DocumentPin).where(
                DocumentPin.user_id == user_id,
                DocumentPin.document_id == document_id,
            )
        )
        existing = existing_result.scalar_one_or_none()
        if existing is not None:
            if label is not None:
                existing.label = label
                await self.db.commit()
                await self.db.refresh(existing)
            return existing

        count_result = await self.db.execute(
            select(func.count(DocumentPin.id)).where(DocumentPin.user_id == user_id)
        )
        current_count = int(count_result.scalar_one())
        if current_count >= max_pins:
            raise PinLimitExceededError(
                f"Maximum of {max_pins} pinned documents reached"
            )

        pin = DocumentPin(
            user_id=user_id,
            document_id=document_id,
            label=label,
            position=current_count + 1,
        )
        self.db.add(pin)
        await self.db.commit()
        await self.db.refresh(pin)
        return pin

    async def unpin_document(self, user_id: UUID, document_id: UUID) -> bool:
        result = await self.db.execute(
            select(DocumentPin).where(
                DocumentPin.user_id == user_id,
                DocumentPin.document_id == document_id,
            )
        )
        pin = result.scalar_one_or_none()
        if pin is None:
            return False

        await self.db.delete(pin)
        await self.db.commit()
        return True

    async def list_pinned(
        self,
        user_id: UUID,
        page: int = 1,
        size: int = 20,
    ) -> tuple[list[dict[str, object]], int]:
        pins_result = await self.db.execute(
            select(DocumentPin)
            .where(DocumentPin.user_id == user_id)
            .order_by(DocumentPin.position.asc(), DocumentPin.pinned_at.desc())
        )
        pins = list(pins_result.scalars().all())
        total = len(pins)

        start = (page - 1) * size
        page_pins = pins[start : start + size]

        items: list[dict[str, object]] = []
        for pin in page_pins:
            doc_result = await self.db.execute(
                select(Document).where(Document.id == pin.document_id)
            )
            doc = doc_result.scalar_one_or_none()
            if doc is None or doc.is_deleted:
                continue

            comment_count_result = await self.db.execute(
                select(func.count(Comment.id)).where(Comment.document_id == doc.id)
            )
            comment_count = int(comment_count_result.scalar_one())

            version_count_result = await self.db.execute(
                select(func.count(DocumentVersion.id)).where(
                    DocumentVersion.document_id == doc.id
                )
            )
            version_count = int(version_count_result.scalar_one())

            items.append(
                {
                    "pin_id": pin.id,
                    "document_id": doc.id,
                    "title": doc.title,
                    "content_type": doc.content_type,
                    "word_count": doc.word_count,
                    "version": doc.version,
                    "version_count": version_count,
                    "comment_count": comment_count,
                    "label": pin.label,
                    "position": pin.position,
                    "pinned_at": pin.pinned_at,
                    "updated_at": doc.updated_at,
                }
            )

        return items, total
