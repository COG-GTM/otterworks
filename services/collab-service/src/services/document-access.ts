import type { Logger } from 'pino';

const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export interface DocumentAccessCaller {
  userId: string;
  token: string;
}

export interface DocumentAccessChecker {
  canAccess(documentId: string, caller: DocumentAccessCaller): Promise<boolean>;
}

export function isValidDocumentId(documentId: unknown): documentId is string {
  return typeof documentId === 'string' && UUID_PATTERN.test(documentId);
}

/**
 * Asks document-service, on behalf of the caller, whether the caller may read the document.
 * Fails closed: any error, timeout or non-2xx response denies access.
 */
export class DocumentServiceAccessChecker implements DocumentAccessChecker {
  constructor(
    private readonly baseUrl: string,
    private readonly logger: Logger,
    private readonly timeoutMs = 3000,
  ) {}

  async canAccess(documentId: string, caller: DocumentAccessCaller): Promise<boolean> {
    if (!isValidDocumentId(documentId) || !caller.token) {
      return false;
    }

    const url = `${this.baseUrl.replace(/\/+$/, '')}/api/v1/documents/${encodeURIComponent(documentId)}`;
    try {
      const response = await fetch(url, {
        method: 'GET',
        headers: {
          Authorization: `Bearer ${caller.token}`,
          'X-User-ID': caller.userId,
        },
        signal: AbortSignal.timeout(this.timeoutMs),
      });
      if (!response.ok) {
        this.logger.warn(
          { documentId, userId: caller.userId, status: response.status },
          'document_access_denied',
        );
      }
      return response.ok;
    } catch (err) {
      this.logger.error(
        { err, documentId, userId: caller.userId },
        'document_access_check_failed',
      );
      return false;
    }
  }
}
