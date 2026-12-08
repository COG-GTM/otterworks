import type { IncomingMessage } from 'http';
import type { Duplex } from 'stream';
import jwt from 'jsonwebtoken';
import type { Logger } from 'pino';
import type { WebSocketServer } from 'ws';
import type { DocumentAccess } from '../services/document-access';

export interface YWebsocketUpgradeDeps {
  wss: WebSocketServer;
  jwtSecret: string;
  documentAccess: DocumentAccess;
  logger: Logger;
}

const DOCUMENT_ROOM_PATTERN = /^document-([0-9a-f-]{36})$/i;

function reject(socket: Duplex, status: string): void {
  socket.write(`HTTP/1.1 ${status}\r\n\r\n`);
  socket.destroy();
}

/**
 * Authenticates a y-websocket upgrade and checks the caller can access the
 * document named by the room (`/document-<id>`) before handing it to Yjs.
 */
export function createYWebsocketUpgradeHandler(deps: YWebsocketUpgradeDeps) {
  const { wss, jwtSecret, documentAccess, logger } = deps;

  return async (
    request: IncomingMessage,
    socket: Duplex,
    head: Buffer,
  ): Promise<void> => {
    if (request.url?.startsWith('/socket.io/')) {
      // Socket.IO handles its own upgrades via its internal listener
      return;
    }

    // Node drops its own socket error handling for upgrades; cover the await below.
    const onSocketError = () => socket.destroy();
    socket.on('error', onSocketError);

    let url: URL;
    try {
      url = new URL(request.url || '', `http://${request.headers.host}`);
    } catch {
      // The parse error carries the raw URL, which includes the token.
      logger.warn('y-websocket_connection_rejected: malformed url');
      reject(socket, '400 Bad Request');
      return;
    }
    const token =
      url.searchParams.get('token') ||
      request.headers.authorization?.replace('Bearer ', '');

    if (!token) {
      logger.warn('y-websocket_connection_rejected: no token');
      reject(socket, '401 Unauthorized');
      return;
    }

    let userId: string | undefined;
    try {
      userId = (jwt.verify(token, jwtSecret) as jwt.JwtPayload).sub;
    } catch {
      userId = undefined;
    }
    if (!userId) {
      logger.warn('y-websocket_connection_rejected: invalid token');
      reject(socket, '401 Unauthorized');
      return;
    }

    // Same derivation setupWSConnection uses for the Yjs room name.
    const docName = (request.url || '').slice(1).split('?')[0];
    const documentId = DOCUMENT_ROOM_PATTERN.exec(docName)?.[1];
    if (!documentId || !(await documentAccess.canAccess(token, userId, documentId))) {
      logger.warn(
        { docName, userId },
        'y-websocket_connection_rejected: document access denied',
      );
      reject(socket, '403 Forbidden');
      return;
    }

    socket.off('error', onSocketError);
    wss.handleUpgrade(request, socket, head, (ws) => {
      wss.emit('connection', ws, request);
    });
  };
}
