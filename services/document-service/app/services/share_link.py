"""Read-only share links backed by random, server-stored tokens."""

import hashlib
import hmac
import secrets
import uuid

import structlog
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.document import ShareLink

logger = structlog.get_logger()

TOKEN_BYTES = 32


class ShareLinkService:
    """Mint, verify and revoke share links.

    Each link gets its own token from the OS CSPRNG, so a token can't be derived
    from the document id. Only its SHA-256 digest is persisted, so a database
    read does not hand out working links.
    """

    def __init__(self, db: AsyncSession):
        self.db = db

    async def mint_token(self, document_id: uuid.UUID, created_by: uuid.UUID) -> str:
        """Create a new share link for a document and return its token."""
        token = secrets.token_urlsafe(TOKEN_BYTES)
        self.db.add(
            ShareLink(
                document_id=document_id,
                token_hash=hashlib.sha256(token.encode()).hexdigest(),
                created_by=created_by,
            )
        )
        await self.db.commit()
        return token

    async def verify_token(self, document_id: uuid.UUID, token: str) -> bool:
        """Return True when the token belongs to a live share link for the document."""
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        stored = await self.db.scalar(
            select(ShareLink.token_hash).where(
                ShareLink.document_id == document_id,
                ShareLink.token_hash == token_hash,
            )
        )
        ok = stored is not None and hmac.compare_digest(stored, token_hash)
        if not ok:
            logger.info("share_token_rejected", document_id=str(document_id))
        return ok

    async def revoke_tokens(self, document_id: uuid.UUID) -> int:
        """Delete every share link for a document; return how many were removed."""
        result = await self.db.execute(
            delete(ShareLink).where(ShareLink.document_id == document_id)
        )
        await self.db.commit()
        return result.rowcount
