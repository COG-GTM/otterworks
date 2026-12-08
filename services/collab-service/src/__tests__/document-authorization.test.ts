import { randomBytes } from 'crypto';
import { createServer, type Server } from 'http';
import type { AddressInfo } from 'net';
import { Server as SocketIOServer } from 'socket.io';
import { io as clientIO, Socket as ClientSocket } from 'socket.io-client';
import WebSocket, { WebSocketServer } from 'ws';
import jwt from 'jsonwebtoken';
import * as Y from 'yjs';
import { CollaborationManager } from '../handlers/collaboration';
import { createYWebsocketUpgradeHandler } from '../handlers/ywebsocket-upgrade';
import { DocumentStore } from '../services/document-store';
import { DocumentAccessChecker } from '../services/document-access';
import { AwarenessService } from '../services/awareness';
import { PresenceHandler } from '../handlers/presence';
import { MetricsCollector } from '../metrics';
import { createAuthMiddleware } from '../middleware/auth';
import { RedisAdapter } from '../services/redis-adapter';

const JWT_SECRET = randomBytes(32).toString('hex');
const ALICE = 'aaaaaaaa-0000-4000-8000-000000000001';
const MALLORY = 'bbbbbbbb-0000-4000-8000-000000000002';
const ALICE_DOC = '11111111-2222-4333-8444-555555555555';
// Answered after Engine.IO's 1 s upgrade timeout, like a slow document-service.
const ALICE_SLOW_DOC = '22222222-3333-4444-8555-666666666666';
const DOC_OWNERS: Record<string, string> = {
  [ALICE_DOC]: ALICE,
  [ALICE_SLOW_DOC]: ALICE,
};

function tokenFor(userId: string): string {
  return jwt.sign({ sub: userId, name: userId }, JWT_SECRET, { expiresIn: '1h' });
}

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

/** Stand-in for document-service: GET /api/v1/documents/:id is owner-only. */
function startFakeDocumentService(): Promise<Server> {
  const server = createServer((req, res) => {
    const match = /^\/api\/v1\/documents\/([^/?]+)$/.exec(req.url || '');
    const owner = match ? DOC_OWNERS[match[1]] : undefined;
    if (!owner) {
      res.writeHead(404).end();
      return;
    }
    let status = 401;
    try {
      const token = (req.headers.authorization || '').replace('Bearer ', '');
      const { sub } = jwt.verify(token, JWT_SECRET) as { sub: string };
      status = sub === owner ? 200 : 403;
    } catch {
      // invalid token
    }
    setTimeout(
      () => res.writeHead(status).end(),
      match![1] === ALICE_SLOW_DOC ? 1500 : 0,
    );
  });
  return new Promise((resolve) => server.listen(0, () => resolve(server)));
}

function port(server: Server): number {
  return (server.address() as AddressInfo).port;
}

function nextEvent<T>(socket: ClientSocket, event: string, ms = 500): Promise<T | null> {
  return new Promise((resolve) => {
    const timer = setTimeout(() => resolve(null), ms);
    socket.once(event, (data: T) => {
      clearTimeout(timer);
      resolve(data);
    });
  });
}

describe('document authorization', () => {
  let documentService: Server;
  let collabServer: Server;
  let io: SocketIOServer;
  let wss: WebSocketServer;
  let manager: CollaborationManager;
  let documentStore: DocumentStore;
  const clients: ClientSocket[] = [];

  beforeAll(async () => {
    documentService = await startFakeDocumentService();
    const documentAccess = new DocumentAccessChecker(
      `http://localhost:${port(documentService)}`,
      mockLogger,
    );

    collabServer = createServer();
    io = new SocketIOServer(collabServer, { destroyUpgrade: false });
    io.use(createAuthMiddleware(JWT_SECRET, mockLogger));

    const awareness = new AwarenessService(mockLogger);
    documentStore = new DocumentStore(mockRedis, mockLogger);
    manager = new CollaborationManager({
      io,
      documentStore,
      awareness,
      presenceHandler: new PresenceHandler(awareness, mockLogger),
      documentAccess,
      metrics: new MetricsCollector(),
      logger: mockLogger,
      persistIntervalMs: 600000,
      snapshotIntervalMs: 600000,
    });
    manager.start();

    wss = new WebSocketServer({ noServer: true });
    wss.on('connection', (ws) => ws.send('connected'));
    const handleUpgrade = createYWebsocketUpgradeHandler({
      wss,
      jwtSecret: JWT_SECRET,
      documentAccess,
      logger: mockLogger,
    });
    collabServer.on('upgrade', (req, socket, head) => {
      void handleUpgrade(req, socket, head);
    });

    await new Promise<void>((resolve) => collabServer.listen(0, () => resolve()));
  });

  afterAll(async () => {
    clients.forEach((c) => c.disconnect());
    await manager.stop();
    wss.close();
    io.close();
    await new Promise((resolve) => documentService.close(resolve));
  });

  function connect(userId: string): Promise<ClientSocket> {
    return new Promise((resolve, reject) => {
      const client = clientIO(`http://localhost:${port(collabServer)}`, {
        auth: { token: tokenFor(userId) },
        transports: ['websocket'],
      });
      clients.push(client);
      client.on('connect', () => resolve(client));
      client.on('connect_error', reject);
    });
  }

  function join(client: ClientSocket, documentId: string) {
    return new Promise<{ success: boolean; error?: string }>((resolve) =>
      client.emit('join-document', { documentId }, resolve),
    );
  }

  describe('Socket.IO', () => {
    let alice: ClientSocket;
    let mallory: ClientSocket;

    beforeAll(async () => {
      alice = await connect(ALICE);
      mallory = await connect(MALLORY);
      const aliceSynced = nextEvent(alice, 'sync-document');
      expect(await join(alice, ALICE_DOC)).toEqual({ success: true });
      expect(await aliceSynced).not.toBeNull();
    });

    it('refuses to let another user join the document', async () => {
      const synced = nextEvent(mallory, 'sync-document');
      const response = await join(mallory, ALICE_DOC);

      expect(response.success).toBe(false);
      expect(await synced).toBeNull();
    });

    it('ignores document updates from a user without access', async () => {
      const doc = manager.getDocument(ALICE_DOC)!;
      const before = Y.encodeStateAsUpdate(doc);

      const attackerDoc = new Y.Doc();
      attackerDoc.getText('content').insert(0, 'wiped by mallory');
      const update = Buffer.from(Y.encodeStateAsUpdate(attackerDoc)).toString('base64');

      const aliceReceived = nextEvent(alice, 'document-update');
      mallory.emit('document-update', { documentId: ALICE_DOC, update });

      expect(await aliceReceived).toBeNull();
      expect(Buffer.from(Y.encodeStateAsUpdate(doc))).toEqual(Buffer.from(before));
      expect(doc.getText('content').toString()).not.toContain('mallory');
    });

    it('refuses history and snapshot requests from a user without access', async () => {
      const getSnapshots = jest.spyOn(documentStore, 'getSnapshots');
      const createSnapshot = jest.spyOn(documentStore, 'createSnapshot');

      const history = nextEvent(mallory, 'document-history');
      mallory.emit('request-history', { documentId: ALICE_DOC });
      const snapshot = nextEvent(mallory, 'snapshot-created');
      mallory.emit('request-snapshot', { documentId: ALICE_DOC });

      expect(await history).toBeNull();
      expect(await snapshot).toBeNull();
      expect(getSnapshots).not.toHaveBeenCalled();
      expect(createSnapshot).not.toHaveBeenCalled();
    });

    it('does not relay comments from a user without access', async () => {
      const aliceReceived = nextEvent(alice, 'comment-added');
      mallory.emit('comment-add', {
        documentId: ALICE_DOC,
        comment: {
          id: 'c1',
          threadId: 't1',
          content: 'phish',
          rangeStart: 0,
          rangeEnd: 1,
        },
      });
      expect(await aliceReceived).toBeNull();
    });

    it('survives a denied join whose ack is not a function', async () => {
      const rejections: unknown[] = [];
      const onRejection = (reason: unknown) => rejections.push(reason);
      process.on('unhandledRejection', onRejection);
      try {
        mallory.emit('join-document', { documentId: ALICE_DOC }, 5);
        await new Promise((resolve) => setTimeout(resolve, 300));
      } finally {
        process.off('unhandledRejection', onRejection);
      }
      expect(rejections).toEqual([]);
    });

    it('still lets the owner read history', async () => {
      const history = nextEvent(alice, 'document-history');
      alice.emit('request-history', { documentId: ALICE_DOC });
      expect(await history).not.toBeNull();
    });
  });

  describe('y-websocket', () => {
    function openYws(path: string, userId: string): Promise<'connected' | number> {
      return new Promise((resolve) => {
        const ws = new WebSocket(
          `ws://localhost:${port(collabServer)}${path}?token=${tokenFor(userId)}`,
        );
        ws.on('message', () => {
          ws.close();
          resolve('connected');
        });
        ws.on('unexpected-response', (_req, res) => resolve(res.statusCode ?? 0));
        ws.on('error', () => resolve(0));
      });
    }

    it("refuses another user's document room", async () => {
      expect(await openYws(`/document-${ALICE_DOC}`, MALLORY)).toBe(403);
    });

    it('refuses room names that are not a document id', async () => {
      expect(await openYws('/some-other-room', ALICE)).toBe(403);
    });

    it("lets the owner open their document's room", async () => {
      expect(await openYws(`/document-${ALICE_DOC}`, ALICE)).toBe('connected');
    });

    it('keeps the owner connection when authorization takes over a second', async () => {
      expect(await openYws(`/document-${ALICE_SLOW_DOC}`, ALICE)).toBe('connected');
    }, 10000);

    it('rejects upgrades on paths Socket.IO does not serve', async () => {
      expect(await openYws(`/socket.io-x/document-${ALICE_DOC}`, MALLORY)).toBe(403);
    }, 10000);
  });
});
