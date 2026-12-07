import { createServer, Server } from 'http';
import { AddressInfo } from 'net';
import WebSocket, { WebSocketServer } from 'ws';
import type { Logger } from 'pino';
import * as Y from 'yjs';
import { handleYjsConnection } from '../handlers/yjs-connection';

// eslint-disable-next-line @typescript-eslint/no-var-requires
const { docs } = require('y-websocket/bin/utils');
// eslint-disable-next-line @typescript-eslint/no-var-requires
const { WebsocketProvider } = require('y-websocket');

// Runs the production Yjs connection handler behind the same noServer + handleUpgrade
// wiring as src/index.ts, so the editor's path is tested on the resolved `ws` release.
describe('y-websocket server on ws', () => {
  let httpServer: Server;
  let wss: WebSocketServer;
  let url: string;
  const logger = { info: jest.fn(), warn: jest.fn() } as unknown as Logger;
  const providers: Array<{ destroy: () => void; awareness: { destroy: () => void } }> =
    [];

  beforeAll(async () => {
    httpServer = createServer();
    wss = new WebSocketServer({ noServer: true });
    wss.on('connection', (conn, req) => handleYjsConnection(conn, req, logger));
    httpServer.on('upgrade', (req, socket, head) => {
      wss.handleUpgrade(req, socket, head, (ws) => wss.emit('connection', ws, req));
    });
    await new Promise<void>((resolve) => httpServer.listen(0, '127.0.0.1', resolve));
    url = `ws://127.0.0.1:${(httpServer.address() as AddressInfo).port}`;
  });

  afterAll(async () => {
    providers.forEach((p) => {
      p.destroy();
      p.awareness.destroy();
    });
    docs.forEach((doc: Y.Doc) => doc.destroy());
    wss.clients.forEach((c) => c.terminate());
    await new Promise((resolve) => wss.close(resolve));
    await new Promise((resolve) => httpServer.close(resolve));
  });

  function connect(room: string): Y.Doc {
    const doc = new Y.Doc();
    providers.push(
      new WebsocketProvider(url, room, doc, {
        WebSocketPolyfill: WebSocket,
        disableBc: true,
      }),
    );
    return doc;
  }

  function waitFor(check: () => boolean, timeoutMs = 10000): Promise<void> {
    return new Promise((resolve, reject) => {
      const started = Date.now();
      const tick = () => {
        if (check()) return resolve();
        if (Date.now() - started > timeoutMs) return reject(new Error('timed out'));
        setTimeout(tick, 20);
      };
      tick();
    });
  }

  it('syncs a large document update between two editors', async () => {
    const a = connect('large-doc');
    const b = connect('large-doc');
    const text = 'otter '.repeat(400_000);

    a.getText('content').insert(0, text);

    await waitFor(() => b.getText('content').length === text.length);
    expect(b.getText('content').toString()).toBe(text);
  }, 15_000);

  it('closes a connection that sends more fragments than the server buffers', async () => {
    const attacker = new WebSocket(`${url}/fragment-flood?token=secret-jwt`);
    await new Promise((resolve) => attacker.once('open', resolve));
    const closed = new Promise<number>((resolve) => attacker.once('close', resolve));

    const fragment = Buffer.alloc(1);
    for (let i = 0; i <= 16 * 1024; i++)
      attacker.send(fragment, { binary: true, fin: false });

    expect(await closed).toBe(1008);
    expect(logger.warn).toHaveBeenCalledWith(
      expect.objectContaining({ path: '/fragment-flood' }),
      'y-websocket_connection_error',
    );
    expect(JSON.stringify((logger.warn as jest.Mock).mock.calls)).not.toContain(
      'secret-jwt',
    );
  });
});
