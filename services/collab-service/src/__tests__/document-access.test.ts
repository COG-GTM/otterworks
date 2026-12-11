import { Server as SocketIOServer } from 'socket.io';
import { createServer, type IncomingHttpHeaders, type Server as HttpServer } from 'http';
import { io as clientIO, Socket as ClientSocket } from 'socket.io-client';
import jwt from 'jsonwebtoken';
import * as Y from 'yjs';
import { CollaborationManager } from '../handlers/collaboration';
import { DocumentStore } from '../services/document-store';
import { AwarenessService } from '../services/awareness';
import { PresenceHandler } from '../handlers/presence';
import { MetricsCollector } from '../metrics';
import { createAuthMiddleware } from '../middleware/auth';
import { RedisAdapter } from '../services/redis-adapter';
import {
  DocumentServiceAccessChecker,
  type DocumentAccess,
  type DocumentAccessRequest,
} from '../services/document-access';

const JWT_SECRET = 'test-secret-key-for-access-tests';
const ALICE_DOC = 'doc-owned-by-alice';
const MALLORY_DOC = 'doc-owned-by-mallory';
const SILENCE_MS = 300;

function createToken(payload: Record<string, unknown>): string {
  return jwt.sign(payload, JWT_SECRET, { expiresIn: '1h' }); // nosemgrep: javascript.jsonwebtoken.security.jwt-hardcode.hardcoded-jwt-secret
}

function yjsUpdate(text: string): string {
  const doc = new Y.Doc();
  doc.getText('content').insert(0, text);
  return Buffer.from(Y.encodeStateAsUpdate(doc)).toString('base64');
}

/** Resolves with every payload of `event` the client receives within `ms`. */
function collect<T = unknown>(client: ClientSocket, event: string, ms = SILENCE_MS) {
  const received: T[] = [];
  client.on(event, (data: T) => received.push(data));
  return new Promise<T[]>((resolve) => setTimeout(() => resolve(received), ms));
}

function nextEvent<T = unknown>(client: ClientSocket, event: string): Promise<T> {
  return new Promise((resolve) => client.once(event, (data: T) => resolve(data)));
}

const mockRedis = {
  get: jest.fn().mockResolvedValue(null),
  set: jest.fn().mockResolvedValue(undefined),
  del: jest.fn().mockResolvedValue(undefined),
  hset: jest.fn().mockResolvedValue(undefined),
  hget: jest.fn().mockResolvedValue(null),
  hgetall: jest.fn().mockResolvedValue({}),
  hdel: jest.fn().mockResolvedValue(undefined),
  hincrby: jest.fn().mockResolvedValue(1),
  lpush: jest.fn().mockResolvedValue(undefined),
  lrange: jest.fn().mockResolvedValue([]),
  ltrim: jest.fn().mockResolvedValue(undefined),
  llen: jest.fn().mockResolvedValue(0),
  expire: jest.fn().mockResolvedValue(undefined),
  publish: jest.fn().mockResolvedValue(undefined),
  subscribe: jest.fn().mockResolvedValue(undefined),
  connect: jest.fn().mockResolvedValue(undefined),
  disconnect: jest.fn(),
  ping: jest.fn().mockResolvedValue(true),
} as unknown as jest.Mocked<RedisAdapter>;

const mockLogger = {
  info: jest.fn(),
  warn: jest.fn(),
  error: jest.fn(),
  debug: jest.fn(),
  fatal: jest.fn(),
  trace: jest.fn(),
  child: jest.fn().mockReturnThis(),
  level: 'info',
} as never;

describe('Socket.IO document authorization', () => {
  let io: SocketIOServer;
  let httpServer: HttpServer;
  let manager: CollaborationManager;
  let awareness: AwarenessService;
  let port: number;
  // documentId -> userId -> access, standing in for document-service
  let grants: Map<string, Map<string, DocumentAccess>>;
  const clients: ClientSocket[] = [];

  const accessChecker = {
    checkAccess: jest.fn(async ({ documentId, userId }: DocumentAccessRequest) => {
      return grants.get(documentId)?.get(userId) ?? null;
    }),
  };

  beforeAll((done) => {
    httpServer = createServer();
    io = new SocketIOServer(httpServer, { cors: { origin: '*' } });
    io.use(createAuthMiddleware(JWT_SECRET, mockLogger));

    awareness = new AwarenessService(mockLogger);
    manager = new CollaborationManager({
      io,
      documentStore: new DocumentStore(mockRedis, mockLogger),
      awareness,
      presenceHandler: new PresenceHandler(awareness, mockLogger),
      accessChecker,
      metrics: new MetricsCollector(),
      logger: mockLogger,
      persistIntervalMs: 600000,
      snapshotIntervalMs: 600000,
      // Re-verify on every event so revocation is observable immediately.
      accessRecheckIntervalMs: 0,
    });
    manager.start();

    httpServer.listen(0, () => {
      const addr = httpServer.address();
      port = typeof addr === 'object' && addr ? addr.port : 0;
      done();
    });
  });

  afterAll((done) => {
    manager.stop();
    io.close();
    httpServer.close(done);
  });

  beforeEach(() => {
    grants = new Map([
      [
        ALICE_DOC,
        new Map<string, DocumentAccess>([
          ['alice', 'write'],
          ['reader', 'read'],
        ]),
      ],
      [MALLORY_DOC, new Map<string, DocumentAccess>([['mallory', 'write']])],
    ]);
  });

  afterEach(() => {
    while (clients.length) clients.pop()?.disconnect();
    jest.clearAllMocks();
  });

  function connect(userId: string): Promise<ClientSocket> {
    return new Promise((resolve, reject) => {
      const client = clientIO(`http://localhost:${port}`, {
        auth: {
          token: createToken({ sub: userId, name: userId, email: `${userId}@test.com` }),
        },
        transports: ['websocket'],
        forceNew: true,
      });
      clients.push(client);
      client.on('connect', () => resolve(client));
      client.on('connect_error', reject);
    });
  }

  function join(
    client: ClientSocket,
    documentId: string,
  ): Promise<{ success: boolean; error?: string }> {
    return new Promise((resolve) =>
      client.emit('join-document', { documentId }, resolve),
    );
  }

  function aliceDocText(): string {
    return manager.getDocument(ALICE_DOC)?.getText('content').toString() ?? '';
  }

  it('refuses a join to a document the user cannot access and sends no state', async () => {
    const alice = await connect('alice');
    expect((await join(alice, ALICE_DOC)).success).toBe(true);
    alice.emit('document-update', { documentId: ALICE_DOC, update: yjsUpdate('secret') });
    await new Promise((r) => setTimeout(r, 100));

    const mallory = await connect('mallory');
    const syncs = collect(mallory, 'sync-document');
    const presence = collect(mallory, 'presence-update');
    const joinedSeenByAlice = collect(alice, 'user-joined');

    const ack = await join(mallory, ALICE_DOC);

    expect(ack).toEqual({ success: false, error: 'Access denied' });
    expect(await syncs).toEqual([]);
    expect(await presence).toEqual([]);
    expect(await joinedSeenByAlice).toEqual([]);
    expect(accessChecker.checkAccess).toHaveBeenCalledWith(
      expect.objectContaining({ documentId: ALICE_DOC, userId: 'mallory' }),
    );
  });

  it('ignores document-update from a socket that has not joined', async () => {
    const alice = await connect('alice');
    await join(alice, ALICE_DOC);
    await new Promise((r) => setTimeout(r, 100));
    mockRedis.set.mockClear();

    const mallory = await connect('mallory');
    const updatesSeenByAlice = collect(alice, 'document-update');
    const denied = nextEvent<{ event: string }>(mallory, 'access-denied');

    mallory.emit('document-update', {
      documentId: ALICE_DOC,
      update: yjsUpdate('pwned'),
    });

    expect((await denied).event).toBe('document-update');
    expect(await updatesSeenByAlice).toEqual([]);
    expect(aliceDocText()).toBe('');
    expect(mockRedis.set).not.toHaveBeenCalled();
  });

  it('returns no history to a socket that has not joined', async () => {
    const stored = {
      id: 'snap-1',
      documentId: ALICE_DOC,
      state: yjsUpdate('saved'),
      createdAt: new Date().toISOString(),
      createdBy: 'alice',
    };
    mockRedis.lrange.mockResolvedValue([JSON.stringify(stored)]);

    const mallory = await connect('mallory');
    const history = collect(mallory, 'document-history');
    const denied = nextEvent<{ event: string }>(mallory, 'access-denied');

    mallory.emit('request-history', { documentId: ALICE_DOC, limit: 50 });

    expect((await denied).event).toBe('request-history');
    expect(await history).toEqual([]);
    expect(mockRedis.lrange).not.toHaveBeenCalled();
    mockRedis.lrange.mockResolvedValue([]);
  });

  it('uses the joined document instead of a documentId from the payload', async () => {
    const alice = await connect('alice');
    await join(alice, ALICE_DOC);
    const mallory = await connect('mallory');
    expect((await join(mallory, MALLORY_DOC)).success).toBe(true);
    await new Promise((r) => setTimeout(r, 100));

    const updatesSeenByAlice = collect(alice, 'document-update');
    const snapshotsSeenByAlice = collect(alice, 'snapshot-created');
    const commentsSeenByAlice = collect(alice, 'comment-added');
    const history = collect(mallory, 'document-history');

    mallory.emit('document-update', {
      documentId: ALICE_DOC,
      update: yjsUpdate('pwned'),
    });
    mallory.emit('request-snapshot', { documentId: ALICE_DOC, label: 'spam' });
    mallory.emit('comment-add', {
      documentId: ALICE_DOC,
      comment: { id: 'c1', threadId: 't1', content: 'x', rangeStart: 0, rangeEnd: 1 },
    });
    mallory.emit('request-history', { documentId: ALICE_DOC });

    expect(await updatesSeenByAlice).toEqual([]);
    expect(await snapshotsSeenByAlice).toEqual([]);
    expect(await commentsSeenByAlice).toEqual([]);
    expect(await history).toEqual([]);
    expect(aliceDocText()).toBe('');
  });

  it('lets read-only users sync and read history but not write', async () => {
    const alice = await connect('alice');
    await join(alice, ALICE_DOC);
    const reader = await connect('reader');
    const sync = nextEvent<{ documentId: string }>(reader, 'sync-document');

    expect((await join(reader, ALICE_DOC)).success).toBe(true);
    expect((await sync).documentId).toBe(ALICE_DOC);

    const denied = collect<{ event: string; error: string }>(reader, 'access-denied');
    const updatesSeenByAlice = collect(alice, 'document-update');
    const snapshotsSeenByAlice = collect(alice, 'snapshot-created');
    const commentsSeenByAlice = collect(alice, 'comment-added');
    const history = nextEvent<{ documentId: string }>(reader, 'document-history');

    reader.emit('document-update', { documentId: ALICE_DOC, update: yjsUpdate('edit') });
    reader.emit('request-snapshot', { documentId: ALICE_DOC });
    reader.emit('comment-add', {
      documentId: ALICE_DOC,
      comment: { id: 'c1', threadId: 't1', content: 'x', rangeStart: 0, rangeEnd: 1 },
    });
    reader.emit('request-history', { documentId: ALICE_DOC });

    expect((await history).documentId).toBe(ALICE_DOC);
    expect((await denied).map((d) => d.event).sort()).toEqual([
      'comment-add',
      'document-update',
      'request-snapshot',
    ]);
    expect((await denied).every((d) => d.error === 'Read-only access')).toBe(true);
    expect(await updatesSeenByAlice).toEqual([]);
    expect(await snapshotsSeenByAlice).toEqual([]);
    expect(await commentsSeenByAlice).toEqual([]);
    expect(aliceDocText()).toBe('');
  });

  it('removes a socket from the room once its access is revoked', async () => {
    const alice = await connect('alice');
    await join(alice, ALICE_DOC);
    const reader = await connect('reader');
    await join(reader, ALICE_DOC);
    await new Promise((r) => setTimeout(r, 100));

    grants.get(ALICE_DOC)?.delete('reader');
    const left = nextEvent<{ socketId: string }>(alice, 'user-left');
    const denied = nextEvent<{ error: string }>(reader, 'access-denied');
    reader.emit('request-history', { documentId: ALICE_DOC });

    expect((await denied).error).toBe('Access revoked');
    expect((await left).socketId).toBe(reader.id);

    const updatesSeenByReader = collect(reader, 'document-update');
    alice.emit('document-update', {
      documentId: ALICE_DOC,
      update: yjsUpdate('private'),
    });
    expect(await updatesSeenByReader).toEqual([]);
  });

  it('refuses events from a socket evicted for being idle until it rejoins', async () => {
    const alice = await connect('alice');
    await join(alice, ALICE_DOC);
    await new Promise((r) => setTimeout(r, 100));

    awareness.cleanupStaleUsers(-1);
    const denied = nextEvent<{ event: string }>(alice, 'access-denied');
    alice.emit('document-update', { documentId: ALICE_DOC, update: yjsUpdate('stale') });

    expect((await denied).event).toBe('document-update');
    expect(aliceDocText()).toBe('');

    expect((await join(alice, ALICE_DOC)).success).toBe(true);
    alice.emit('document-update', { documentId: ALICE_DOC, update: yjsUpdate('fresh') });
    await new Promise((r) => setTimeout(r, 100));
    expect(aliceDocText()).toBe('fresh');
  });

  it('still lets an authorized user join and collaborate', async () => {
    grants.get(ALICE_DOC)?.set('bob', 'write');
    const alice = await connect('alice');
    const bob = await connect('bob');
    await join(alice, ALICE_DOC);
    expect((await join(bob, ALICE_DOC)).success).toBe(true);
    await new Promise((r) => setTimeout(r, 100));

    const update = yjsUpdate('hello');
    const received = nextEvent<{ documentId: string; update: string }>(
      bob,
      'document-update',
    );
    alice.emit('document-update', { documentId: ALICE_DOC, update });

    expect(await received).toEqual({ documentId: ALICE_DOC, update });
    expect(aliceDocText()).toBe('hello');
  });
});

describe('DocumentServiceAccessChecker', () => {
  const DOC_ID = '3f2b8c1e-4d5a-4b6c-8d7e-9f0a1b2c3d4e';
  let server: HttpServer;
  let baseUrl: string;
  let status = 200;
  let delayMs = 0;
  let requests: { url?: string; headers: IncomingHttpHeaders }[] = [];

  beforeAll((done) => {
    server = createServer((req, res) => {
      requests.push({ url: req.url, headers: req.headers });
      setTimeout(() => {
        res.writeHead(status, { 'Content-Type': 'application/json' });
        res.end(JSON.stringify({ id: DOC_ID }));
      }, delayMs).unref();
    });
    server.listen(0, () => {
      const addr = server.address();
      baseUrl = `http://127.0.0.1:${typeof addr === 'object' && addr ? addr.port : 0}/`;
      done();
    });
  });

  afterAll((done) => {
    server.closeAllConnections();
    server.close(done);
  });

  beforeEach(() => {
    status = 200;
    delayMs = 0;
    requests = [];
  });

  const checker = () => new DocumentServiceAccessChecker(baseUrl, 200, mockLogger);
  const request = { documentId: DOC_ID, userId: 'user-1', token: 'caller-token' };

  it('grants write access when document-service returns the document', async () => {
    await expect(checker().checkAccess(request)).resolves.toBe('write');
    expect(requests).toHaveLength(1);
    expect(requests[0].url).toBe(`/api/v1/documents/${DOC_ID}`);
    expect(requests[0].headers.authorization).toBe('Bearer caller-token');
    expect(requests[0].headers['x-user-id']).toBe('user-1');
  });

  it.each([401, 403, 404, 500])(
    'refuses access when document-service returns %i',
    async (code) => {
      status = code;
      await expect(checker().checkAccess(request)).resolves.toBeNull();
    },
  );

  it('refuses access when document-service does not answer in time', async () => {
    delayMs = 1000;
    await expect(checker().checkAccess(request)).resolves.toBeNull();
  });

  it('refuses access when document-service is unreachable', async () => {
    const unreachable = new DocumentServiceAccessChecker(
      'http://127.0.0.1:1',
      200,
      mockLogger,
    );
    await expect(unreachable.checkAccess(request)).resolves.toBeNull();
  });

  it('refuses malformed document ids and missing tokens without calling out', async () => {
    await expect(
      checker().checkAccess({ ...request, documentId: '../admin' }),
    ).resolves.toBeNull();
    await expect(
      checker().checkAccess({ ...request, token: undefined }),
    ).resolves.toBeNull();
    expect(requests).toHaveLength(0);
  });
});
