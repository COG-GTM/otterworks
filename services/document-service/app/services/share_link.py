"""Read-only share links backed by random, server-stored tokens.

Each link's token comes from the OS CSPRNG, so it cannot be computed from the
document id. Only its SHA-256 digest is stored, so a database read does not
yield working links, and deleting a document's rows revokes its links.
"""

from __future__ import annotations

import hashlib
import secrets
from uuid import UUID

import structlog
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.document import ShareLink

logger = structlog.get_logger()

TOKEN_BYTES = 32


class ShareLinkService:
    """Mints, validates and revokes read-only share links for documents."""

    def __init__(self, db: AsyncSession):
        self.db = db

    async def mint_token(self, document_id: str) -> str:
        """Create a new share link for a document and return its token."""
        token = secrets.token_urlsafe(TOKEN_BYTES)
        self.db.add(
            ShareLink(
                document_id=UUID(document_id),
                token_hash=hashlib.sha256(token.encode()).hexdigest(),
            )
        )
        await self.db.commit()
        return token

    async def verify_token(self, document_id: str, token: str) -> bool:
        """Return True when the token belongs to a live share link for the document."""
        link_id = await self.db.scalar(
            select(ShareLink.id).where(
                ShareLink.document_id == UUID(document_id),
                ShareLink.token_hash == hashlib.sha256(token.encode()).hexdigest(),
            )
        )
        if link_id is None:
            logger.info("share_token_rejected", document_id=document_id)
            return False
        return True

    async def revoke_tokens(self, document_id: str) -> int:
        """Delete every share link of a document and return how many were removed."""
        result = await self.db.execute(
            delete(ShareLink).where(ShareLink.document_id == UUID(document_id))
        )
        await self.db.commit()
        return result.rowcount
