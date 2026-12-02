import { createServer, type IncomingHttpHeaders, type Server } from 'http';
import { randomUUID } from 'crypto';
import {
  DocumentServiceAccessChecker,
  isValidDocumentId,
} from '../services/document-access';

const mockLogger = {
  info: jest.fn(),
  warn: jest.fn(),
  error: jest.fn(),
  debug: jest.fn(),
} as never;

describe('DocumentServiceAccessChecker', () => {
  const ownedDoc = randomUUID();
  let server: Server;
  let baseUrl: string;
  let lastRequest: { url?: string; headers: IncomingHttpHeaders } | null;

  beforeAll((done) => {
    // Stand-in for document-service GET /api/v1/documents/{id}: 200 for the owner, 403 otherwise.
    server = createServer((req, res) => {
      lastRequest = { url: req.url, headers: req.headers };
      const isOwner = req.headers.authorization === 'Bearer owner-token';
      res.statusCode = req.url === `/api/v1/documents/${ownedDoc}` && isOwner ? 200 : 403;
      res.end('{}');
    });
    server.listen(0, () => {
      const addr = server.address();
      baseUrl = `http://127.0.0.1:${typeof addr === 'object' && addr ? addr.port : 0}`;
      done();
    });
  });

  afterAll((done) => {
    server.close(done);
  });

  beforeEach(() => {
    lastRequest = null;
  });

  it('allows access when document-service returns 200 for the caller token', async () => {
    const checker = new DocumentServiceAccessChecker(`${baseUrl}/`, mockLogger);
    await expect(
      checker.canAccess(ownedDoc, { userId: 'owner', token: 'owner-token' }),
    ).resolves.toBe(true);
    expect(lastRequest?.url).toBe(`/api/v1/documents/${ownedDoc}`);
    expect(lastRequest?.headers.authorization).toBe('Bearer owner-token');
    expect(lastRequest?.headers['x-user-id']).toBe('owner');
  });

  it('denies access when document-service refuses the caller', async () => {
    const checker = new DocumentServiceAccessChecker(baseUrl, mockLogger);
    await expect(
      checker.canAccess(ownedDoc, { userId: 'mallory', token: 'other-token' }),
    ).resolves.toBe(false);
  });

  it('denies malformed document ids and missing tokens without calling document-service', async () => {
    const checker = new DocumentServiceAccessChecker(baseUrl, mockLogger);
    await expect(
      checker.canAccess('../shared', { userId: 'owner', token: 'owner-token' }),
    ).resolves.toBe(false);
    await expect(
      checker.canAccess(ownedDoc, { userId: 'owner', token: '' }),
    ).resolves.toBe(false);
    expect(lastRequest).toBeNull();
  });

  it('fails closed when document-service is unreachable', async () => {
    const checker = new DocumentServiceAccessChecker(
      'http://127.0.0.1:1',
      mockLogger,
      500,
    );
    await expect(
      checker.canAccess(ownedDoc, { userId: 'owner', token: 'owner-token' }),
    ).resolves.toBe(false);
  });

  it('validates document ids as UUIDs', () => {
    expect(isValidDocumentId(ownedDoc)).toBe(true);
    expect(isValidDocumentId('doc-1')).toBe(false);
    expect(isValidDocumentId(undefined)).toBe(false);
  });
});
