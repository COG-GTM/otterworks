"""Reads previously generated export files back out of the export archive.

Exports are rendered to disk by the export worker under ``EXPORT_ARCHIVE_DIR``
(optionally in per-folder subdirectories) and served back to the caller by name.
A user's own exports live under ``<archive>/<owner_id>/``; files outside any
owner directory are shared with every signed-in user of the tenant.
"""

from __future__ import annotations

import errno
import os
from uuid import UUID

import structlog

logger = structlog.get_logger()

DEFAULT_ARCHIVE_DIR = "/var/lib/otterworks/exports"


class ExportArchive:
    """Serves rendered export files from the archive directory."""

    def __init__(self, base_dir: str | None = None):
        self.base_dir = base_dir or os.environ.get(
            "EXPORT_ARCHIVE_DIR", DEFAULT_ARCHIVE_DIR
        )

    def read_export(self, name: str) -> str:
        """Return the contents of the named export.

        ``name`` may include a subdirectory (``"reports/q3.md"``). Raises
        ``FileNotFoundError`` when the export does not exist or ``name`` resolves
        outside the archive directory.
        """
        path, _ = self._contained_path(self.base_dir, name)
        logger.debug("export_read", name=name)
        with open(path, encoding="utf-8") as handle:
            return handle.read()

    def read_owned_export(self, name: str, owner_id: UUID) -> str:
        """Return an export ``owner_id`` may read.

        ``name`` is looked up in the owner's directory first, then among the
        shared exports at the archive root. A path that resolves into another
        owner's directory or out of the archive raises ``FileNotFoundError``.
        """
        root = os.path.realpath(self.base_dir)
        for base in (os.path.join(self.base_dir, str(owner_id)), self.base_dir):
            path, resolved = self._contained_path(base, name)
            top, *rest = os.path.relpath(resolved, root).split(os.sep)
            if rest and _is_owner_dir(top) and UUID(top) != owner_id:
                logger.warning("export_read_other_owner", name=name)
                raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), name)
            if os.path.isfile(resolved):
                logger.debug("export_read", name=name)
                with open(path, encoding="utf-8") as handle:
                    return handle.read()
        raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), name)

    def _contained_path(self, base: str, name: str) -> tuple[str, str]:
        """Join ``name`` onto ``base`` and require the resolved path (symlinks
        followed) to stay strictly inside the resolved archive root."""
        path = os.path.join(base, name)
        root = os.path.realpath(self.base_dir)
        try:
            resolved = os.path.realpath(path)
        except ValueError as exc:  # embedded NUL byte
            raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), name) from exc
        if not resolved.startswith(root + os.sep):
            logger.warning("export_read_outside_archive", name=name)
            raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), name)
        return path, resolved


def _is_owner_dir(segment: str) -> bool:
    try:
        UUID(segment)
    except ValueError:
        return False
    return True
