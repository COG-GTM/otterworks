import { randomUUID } from 'crypto';
import { Server as SocketIOServer } from 'socket.io';
import { createServer } from 'http';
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
import type { DocumentAccessChecker } from '../services/document-access';

const JWT_SECRET = 'test-secret-key-for-unit-tests';
let PORT: number;

function createToken(payload: Record<string, unknown>): string {
  return jwt.sign(payload, JWT_SECRET, { expiresIn: '1h' }); // nosemgrep: javascript.jsonwebtoken.security.jwt-hardcode.hardcoded-jwt-secret
}

const DOC_IDS: Record<string, string> = {
  cursor: randomUUID(),
  disc: randomUUID(),
  join: randomUUID(),
  leave: randomUUID(),
  notify: randomUUID(),
  sync: randomUUID(),
  update: randomUUID(),
};

const ALICE_PRIVATE_DOC = randomUUID();
const OWNER_ID = 'user-owner-alice';

// Mirrors document-service: shared fixture docs are readable by anyone, the private doc only by its owner.
const accessChecker: jest.Mocked<DocumentAccessChecker> = {
  canAccess: jest.fn(
    async (documentId: string, caller: { userId: string; token: string }) => {
      if (!caller.token) return false;
      if (documentId === ALICE_PRIVATE_DOC) return caller.userId === OWNER_ID;
      return Object.values(DOC_IDS).includes(documentId);
    },
  ),
};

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

describe('CollaborationManager', () => {
  let io: SocketIOServer;
  let httpServer: ReturnType<typeof createServer>;
  let manager: CollaborationManager;
  let metrics: MetricsCollector;
  let awareness: AwarenessService;
  let presenceHandler: PresenceHandler;
  let documentStore: DocumentStore;

  beforeAll((done) => {
    httpServer = createServer();
    io = new SocketIOServer(httpServer, {
      cors: { origin: '*' },
    });

    io.use(createAuthMiddleware(JWT_SECRET, mockLogger));

    metrics = new MetricsCollector();
    awareness = new AwarenessService(mockLogger);
    presenceHandler = new PresenceHandler(awareness, mockLogger);
    documentStore = new DocumentStore(mockRedis, mockLogger);

    manager = new CollaborationManager({
      io,
      documentStore,
      awareness,
      presenceHandler,
      metrics,
      logger: mockLogger,
      accessChecker,
      persistIntervalMs: 600000, // long interval so it doesn't fire during tests
      snapshotIntervalMs: 600000,
    });
    manager.start();

    httpServer.listen(0, () => {
      const addr = httpServer.address();
      PORT = typeof addr === 'object' && addr ? addr.port : 0;
      done();
    });
  }, 15000);

  afterAll((done) => {
    manager.stop();
    io.close();
    httpServer.close(done);
  });

  afterEach(() => {
    jest.clearAllMocks();
  });

  function joinDocument(
    client: ClientSocket,
    documentId: string,
  ): Promise<{ success: boolean; error?: string }> {
    return new Promise((resolve) => {
      client.emit(
        'join-document',
        { documentId },
        (res: { success: boolean; error?: string }) => resolve(res),
      );
    });
  }

  function connectClient(userId: string, displayName: string): Promise<ClientSocket> {
    return new Promise((resolve, reject) => {
      const token = createToken({
        sub: userId,
        name: displayName,
        email: `${userId}@test.com`,
        roles: ['user'],
      });

      const client = clientIO(`http://localhost:${PORT}`, {
        auth: { token },
        transports: ['websocket'],
      });

      const timer = setTimeout(() => reject(new Error('Connection timeout')), 5000);
      client.on('connect', () => {
        clearTimeout(timer);
        resolve(client);
      });
      client.on('connect_error', (err) => {
        clearTimeout(timer);
        reject(err);
      });
    });
  }

  describe('Authentication', () => {
    it('should reject connections without a token', (done) => {
      const client = clientIO(`http://localhost:${PORT}`, {
        auth: {},
        transports: ['websocket'],
      });

      client.on('connect_error', (err) => {
        expect(err.message).toContain('Authentication required');
        client.disconnect();
        done();
      });
    });

    it('should reject connections with an invalid token', (done) => {
      const client = clientIO(`http://localhost:${PORT}`, {
        auth: { token: 'invalid-token-value' },
        transports: ['websocket'],
      });

      client.on('connect_error', (err) => {
        expect(err.message).toContain('Invalid or expired token');
        client.disconnect();
        done();
      });
    });

    it('should accept connections with a valid token', async () => {
      const client = await connectClient('user-auth-test', 'Test User');
      expect(client.connected).toBe(true);
      client.disconnect();
    });
  });

  describe('Document Joining', () => {
    it('should allow a user to join a document room', async () => {
      const client = await connectClient('user-join-1', 'Alice');

      const response = await new Promise<{ success: boolean }>((resolve) => {
        client.emit(
          'join-document',
          { documentId: DOC_IDS.join },
          (res: { success: boolean }) => resolve(res),
        );
      });

      expect(response.success).toBe(true);
      client.disconnect();
    });

    it('should sync document state to joining client', async () => {
      const client = await connectClient('user-sync-1', 'Bob');

      const syncPromise = new Promise<{ documentId: string; state: string }>(
        (resolve) => {
          client.on('sync-document', (data) => resolve(data));
        },
      );

      client.emit('join-document', { documentId: DOC_IDS.sync }, () => {});

      const syncData = await syncPromise;
      expect(syncData.documentId).toBe(DOC_IDS.sync);
      expect(syncData.state).toBeDefined();

      client.disconnect();
    });

    it('should notify other users when someone joins', async () => {
      const client1 = await connectClient('user-notify-1', 'Alice');
      const client2 = await connectClient('user-notify-2', 'Bob');

      // Client 1 joins first
      await new Promise<void>((resolve) => {
        client1.emit('join-document', { documentId: DOC_IDS.notify }, () => resolve());
      });

      // Listen for join notification on client 1
      const joinPromise = new Promise<{ userId: string; displayName: string }>(
        (resolve) => {
          client1.on('user-joined', (data) => resolve(data));
        },
      );

      // Client 2 joins
      client2.emit('join-document', { documentId: DOC_IDS.notify }, () => {});

      const joinData = await joinPromise;
      expect(joinData.userId).toBe('user-notify-2');
      expect(joinData.displayName).toBe('Bob');

      client1.disconnect();
      client2.disconnect();
    });
  });

  describe('Document Updates', () => {
    it('should broadcast document updates to other clients', async () => {
      const client1 = await connectClient('user-update-1', 'Alice');
      const client2 = await connectClient('user-update-2', 'Bob');

      // Both join the same document
      await Promise.all([
        new Promise<void>((resolve) => {
          client1.emit('join-document', { documentId: DOC_IDS.update }, () => resolve());
        }),
        new Promise<void>((resolve) => {
          client2.emit('join-document', { documentId: DOC_IDS.update }, () => resolve());
        }),
      ]);

      // Wait for sync to complete
      await new Promise((r) => setTimeout(r, 100));

      // Listen for update on client 2
      const updatePromise = new Promise<{
        documentId: string;
        update: string;
      }>((resolve) => {
        client2.on('document-update', (data) => resolve(data));
      });

      // Create a valid Yjs update
      const tempDoc = new Y.Doc();
      const text = tempDoc.getText('content');
      text.insert(0, 'Hello');
      const validUpdate = Y.encodeStateAsUpdate(tempDoc);
      const encodedUpdate = Buffer.from(validUpdate).toString('base64');

      client1.emit('document-update', {
        documentId: DOC_IDS.update,
        update: encodedUpdate,
      });

      const updateData = await updatePromise;
      expect(updateData.documentId).toBe(DOC_IDS.update);
      expect(updateData.update).toBe(encodedUpdate);

      client1.disconnect();
      client2.disconnect();
    });
  });

  describe('Cursor Updates', () => {
    it('should broadcast cursor updates to other clients', async () => {
      const client1 = await connectClient('user-cursor-1', 'Alice');
      const client2 = await connectClient('user-cursor-2', 'Bob');

      await Promise.all([
        new Promise<void>((resolve) => {
          client1.emit('join-document', { documentId: DOC_IDS.cursor }, () => resolve());
        }),
        new Promise<void>((resolve) => {
          client2.emit('join-document', { documentId: DOC_IDS.cursor }, () => resolve());
        }),
      ]);

      await new Promise((r) => setTimeout(r, 100));

      const cursorPromise = new Promise<{
        userId: string;
        cursor: { index: number; length: number };
      }>((resolve) => {
        client2.on('cursor-update', (data) => resolve(data));
      });

      client1.emit('cursor-update', {
        documentId: DOC_IDS.cursor,
        cursor: { index: 42, length: 0 },
        selection: null,
      });

      const cursorData = await cursorPromise;
      expect(cursorData.userId).toBe('user-cursor-1');
      expect(cursorData.cursor).toEqual({ index: 42, length: 0 });

      client1.disconnect();
      client2.disconnect();
    });
  });

  describe('Disconnect Handling', () => {
    it('should notify others when a user disconnects', async () => {
      const client1 = await connectClient('user-disc-1', 'Alice');
      const client2 = await connectClient('user-disc-2', 'Bob');

      await Promise.all([
        new Promise<void>((resolve) => {
          client1.emit('join-document', { documentId: DOC_IDS.disc }, () => resolve());
        }),
        new Promise<void>((resolve) => {
          client2.emit('join-document', { documentId: DOC_IDS.disc }, () => resolve());
        }),
      ]);

      await new Promise((r) => setTimeout(r, 100));

      const leftPromise = new Promise<{ userId: string }>((resolve) => {
        client1.on('user-left', (data) => resolve(data));
      });

      client2.disconnect();

      const leftData = await leftPromise;
      expect(leftData.userId).toBe('user-disc-2');

      client1.disconnect();
    });
  });

  describe('Leave Document', () => {
    it('should allow a user to leave a document', async () => {
      const client1 = await connectClient('user-leave-1', 'Alice');
      const client2 = await connectClient('user-leave-2', 'Bob');

      await Promise.all([
        new Promise<void>((resolve) => {
          client1.emit('join-document', { documentId: DOC_IDS.leave }, () => resolve());
        }),
        new Promise<void>((resolve) => {
          client2.emit('join-document', { documentId: DOC_IDS.leave }, () => resolve());
        }),
      ]);

      await new Promise((r) => setTimeout(r, 100));

      const leftPromise = new Promise<{ socketId: string }>((resolve) => {
        client1.on('user-left', (data) => resolve(data));
      });

      client2.emit('leave-document', { documentId: DOC_IDS.leave });

      const leftData = await leftPromise;
      expect(leftData.socketId).toBeDefined();

      client1.disconnect();
      client2.disconnect();
    });
  });
  describe('Document Authorization', () => {
    it('should refuse to let another user join a document they cannot access', async () => {
      const mallory = await connectClient('user-mallory', 'Mallory');
      const syncSpy = jest.fn();
      mallory.on('sync-document', syncSpy);

      const response = await joinDocument(mallory, ALICE_PRIVATE_DOC);

      expect(response).toEqual({ success: false, error: 'Access denied' });
      expect(accessChecker.canAccess).toHaveBeenCalledWith(
        ALICE_PRIVATE_DOC,
        expect.objectContaining({ userId: 'user-mallory', token: expect.any(String) }),
      );
      await new Promise((r) => setTimeout(r, 100));
      expect(syncSpy).not.toHaveBeenCalled();

      mallory.disconnect();
    });

    it('should let the owner join their document', async () => {
      const alice = await connectClient(OWNER_ID, 'Alice');
      const response = await joinDocument(alice, ALICE_PRIVATE_DOC);
      expect(response.success).toBe(true);
      alice.disconnect();
    });

    it('should reject non-UUID document ids without calling document-service', async () => {
      const client = await connectClient('user-bad-id', 'Eve');
      const response = await joinDocument(client, '../../admin');
      expect(response).toEqual({ success: false, error: 'Access denied' });
      expect(accessChecker.canAccess).not.toHaveBeenCalled();
      client.disconnect();
    });

    it('should refuse updates, comments and history for a document the user has not joined', async () => {
      const alice = await connectClient(OWNER_ID, 'Alice');
      const mallory = await connectClient('user-mallory-2', 'Mallory');
      expect((await joinDocument(alice, ALICE_PRIVATE_DOC)).success).toBe(true);
      expect((await joinDocument(mallory, ALICE_PRIVATE_DOC)).success).toBe(false);

      const before = Buffer.from(
        Y.encodeStateAsUpdate(manager.getDocument(ALICE_PRIVATE_DOC)!),
      ).toString('base64');
      const getSnapshots = jest.spyOn(documentStore, 'getSnapshots');
      const aliceSpy = jest.fn();
      alice.on('document-update', aliceSpy);
      alice.on('comment-added', aliceSpy);
      const historySpy = jest.fn();
      mallory.on('document-history', historySpy);
      const errors: Array<{ event: string; error: string }> = [];
      mallory.on('document-error', (e) => errors.push(e));

      const tempDoc = new Y.Doc();
      tempDoc.getText('content').insert(0, 'pwned');
      mallory.emit('document-update', {
        documentId: ALICE_PRIVATE_DOC,
        update: Buffer.from(Y.encodeStateAsUpdate(tempDoc)).toString('base64'),
      });
      mallory.emit('comment-add', {
        documentId: ALICE_PRIVATE_DOC,
        comment: { id: 'c1', threadId: 't1', content: 'hi', rangeStart: 0, rangeEnd: 1 },
      });
      mallory.emit('request-history', { documentId: ALICE_PRIVATE_DOC });
      mallory.emit('request-snapshot', { documentId: ALICE_PRIVATE_DOC });

      await new Promise((r) => setTimeout(r, 200));

      expect(errors.map((e) => e.event).sort()).toEqual([
        'comment-add',
        'document-update',
        'request-history',
        'request-snapshot',
      ]);
      expect(errors.every((e) => e.error === 'Access denied')).toBe(true);
      expect(aliceSpy).not.toHaveBeenCalled();
      expect(historySpy).not.toHaveBeenCalled();
      expect(getSnapshots).not.toHaveBeenCalled();
      expect(
        Buffer.from(
          Y.encodeStateAsUpdate(manager.getDocument(ALICE_PRIVATE_DOC)!),
        ).toString('base64'),
      ).toBe(before);

      getSnapshots.mockRestore();
      alice.disconnect();
      mallory.disconnect();
    });

    it('should return history to a user who joined the document', async () => {
      const alice = await connectClient(OWNER_ID, 'Alice');
      expect((await joinDocument(alice, ALICE_PRIVATE_DOC)).success).toBe(true);

      const history = new Promise<{ documentId: string }>((resolve) =>
        alice.on('document-history', resolve),
      );
      alice.emit('request-history', { documentId: ALICE_PRIVATE_DOC });

      expect((await history).documentId).toBe(ALICE_PRIVATE_DOC);
      alice.disconnect();
    });
  });
});
