import type { Logger } from 'pino';

export type DocumentAccess = 'read' | 'write';

export interface DocumentAccessRequest {
  documentId: string;
  userId: string;
  token: string | undefined;
}

export interface DocumentAccessChecker {
  /** Resolves to the caller's access level, or null when access must be refused. */
  checkAccess(request: DocumentAccessRequest): Promise<DocumentAccess | null>;
}

const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/**
 * Asks document-service whether the caller may open a document, forwarding the caller's
 * own token. document-service only returns a document to its owner, so a 2xx response
 * grants write access. Any other outcome (403/404, timeout, network error) refuses.
 */
export class DocumentServiceAccessChecker implements DocumentAccessChecker {
  private readonly baseUrl: string;

  constructor(
    baseUrl: string,
    private readonly timeoutMs: number,
    private readonly logger: Logger,
  ) {
    this.baseUrl = baseUrl.replace(/\/+$/, '');
  }

  async checkAccess({
    documentId,
    userId,
    token,
  }: DocumentAccessRequest): Promise<DocumentAccess | null> {
    if (!token || !UUID_PATTERN.test(documentId)) return null;

    try {
      const response = await fetch(`${this.baseUrl}/api/v1/documents/${documentId}`, {
        method: 'GET',
        headers: {
          Authorization: `Bearer ${token}`,
          'X-User-ID': userId,
        },
        signal: AbortSignal.timeout(this.timeoutMs),
      });
      await response.body?.cancel();
      if (response.ok) return 'write';

      this.logger.info(
        { documentId, userId, status: response.status },
        'document_access_denied_by_document_service',
      );
      return null;
    } catch (err) {
      this.logger.warn(
        { documentId, userId, error: (err as Error).message },
        'document_access_check_failed',
      );
      return null;
    }
  }
}
