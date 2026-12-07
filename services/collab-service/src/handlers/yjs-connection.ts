import type { IncomingMessage } from 'http';
import type { Logger } from 'pino';
import type { WebSocket } from 'ws';

// eslint-disable-next-line @typescript-eslint/no-var-requires
const { setupWSConnection } = require('y-websocket/bin/utils');

export function handleYjsConnection(
  conn: WebSocket,
  req: IncomingMessage,
  logger: Logger,
): void {
  // The query string carries the editor's JWT, so only the document path is logged.
  const path = (req.url ?? '').split('?')[0];
  // ws emits 'error' (then closes) when a client breaches its frame limits; unhandled, it crashes the process.
  conn.on('error', (err) => logger.warn({ err, path }, 'y-websocket_connection_error'));
  setupWSConnection(conn, req);
  logger.info({ path }, 'y-websocket_client_connected');
}
