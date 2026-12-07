import { createServer, Server } from 'http';
import { AddressInfo } from 'net';
import WebSocket, { WebSocketServer } from 'ws';
import * as Y from 'yjs';
import { WebsocketProvider } from 'y-websocket';

// eslint-disable-next-line @typescript-eslint/no-var-requires
const { setupWSConnection, docs } = require('y-websocket/bin/utils');

const withTimeout = <T>(promise: Promise<T>, label: string, ms = 5000): Promise<T> =>
  new Promise<T>((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error(`${label} timed out`)), ms);
    promise.then(
      (value) => {
        clearTimeout(timer);
        resolve(value);
      },
      (err) => {
        clearTimeout(timer);
        reject(err);
      },
    );
  });

describe('y-websocket editor transport (ws)', () => {
  let httpServer: Server;
  let wss: WebSocketServer;
  let url: string;

  beforeAll((done) => {
    httpServer = createServer();
    wss = new WebSocketServer({ noServer: true });
    wss.on('connection', (conn, req) => setupWSConnection(conn, req));
    httpServer.on('upgrade', (request, socket, head) => {
      wss.handleUpgrade(request, socket, head, (ws) =>
        wss.emit('connection', ws, request),
      );
    });
    httpServer.listen(0, () => {
      url = `ws://localhost:${(httpServer.address() as AddressInfo).port}`;
      done();
    });
  });

  afterAll((done) => {
    wss.clients.forEach((client) => client.terminate());
    (docs as Map<string, Y.Doc>).forEach((doc) => doc.destroy());
    wss.close();
    httpServer.close(done);
  });

  it('syncs Yjs edits between two editors over raw WebSocket', async () => {
    const docA = new Y.Doc();
    const docB = new Y.Doc();
    const opts = { WebSocketPolyfill: WebSocket as never, disableBc: true };
    const providerA = new WebsocketProvider(url, 'ws-sync-doc', docA, opts);
    const providerB = new WebsocketProvider(url, 'ws-sync-doc', docB, opts);

    try {
      await withTimeout(
        Promise.all(
          [providerA, providerB].map(
            (p) => new Promise<void>((resolve) => p.once('sync', () => resolve())),
          ),
        ),
        'initial sync',
      );

      const received = new Promise<string>((resolve) => {
        docB
          .getText('content')
          .observe(() => resolve(docB.getText('content').toString()));
      });
      docA.getText('content').insert(0, 'hello from A');

      await expect(withTimeout(received, 'edit delivery')).resolves.toBe('hello from A');
    } finally {
      providerA.destroy();
      providerB.destroy();
      docA.destroy();
      docB.destroy();
    }
  });
});
