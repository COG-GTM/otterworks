import type { Logger } from 'pino';

const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export interface DocumentAccess {
  canAccess(token: string, userId: string, documentId: string): Promise<boolean>;
}

/**
 * Asks document-service, with the caller's own token, whether the caller may
 * open a document. document-service enforces ownership on GET /documents/:id,
 * so any non-2xx answer (or an unreachable service) denies access.
 */
export class DocumentAccessChecker implements DocumentAccess {
  constructor(
    private readonly documentServiceUrl: string,
    private readonly logger: Logger,
    private readonly timeoutMs = 5000,
  ) {}

  async canAccess(token: string, userId: string, documentId: string): Promise<boolean> {
    if (typeof documentId !== 'string' || !UUID_PATTERN.test(documentId)) {
      return false;
    }

    const url = `${this.documentServiceUrl.replace(/\/+$/, '')}/api/v1/documents/${documentId}`;
    try {
      const response = await fetch(url, {
        headers: { Authorization: `Bearer ${token}`, 'X-User-ID': userId },
        signal: AbortSignal.timeout(this.timeoutMs),
      });
      await response.body?.cancel();
      if (!response.ok) {
        this.logger.warn(
          { documentId, userId, status: response.status },
          'document_access_denied',
        );
      }
      return response.ok;
    } catch (err) {
      this.logger.error({ err, documentId, userId }, 'document_access_check_failed');
      return false;
    }
  }
}
