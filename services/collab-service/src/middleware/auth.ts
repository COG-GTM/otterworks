import jwt from 'jsonwebtoken';
import type { Socket } from 'socket.io';
import type { ExtendedError } from 'socket.io/dist/namespace';
import type { Logger } from 'pino';

export interface AuthenticatedUser {
  userId: string;
  email: string;
  displayName: string;
  roles: string[];
}

export interface AuthenticatedSocket extends Socket {
  user?: AuthenticatedUser;
}

interface JwtPayload {
  sub: string;
  email?: string;
  name?: string;
  display_name?: string;
  roles?: string[];
  iat?: number;
  exp?: number;
}

/** Verify a token's signature, expiry and tenant audience. Throws when invalid. */
export function verifyToken(
  token: string,
  jwtSecret: string,
  audience: string,
): JwtPayload {
  return jwt.verify(token, jwtSecret, { audience }) as JwtPayload;
}

export function createAuthMiddleware(
  jwtSecret: string,
  audience: string,
  logger: Logger,
) {
  return (socket: Socket, next: (err?: ExtendedError) => void): void => {
    const token =
      socket.handshake.auth?.token ||
      socket.handshake.headers?.authorization?.replace('Bearer ', '');

    if (!token) {
      logger.warn({ socketId: socket.id }, 'connection_rejected: no token provided');
      next(new Error('Authentication required'));
      return;
    }

    try {
      const decoded = verifyToken(token, jwtSecret, audience);

      (socket as AuthenticatedSocket).user = {
        userId: decoded.sub,
        email: decoded.email || '',
        displayName: decoded.name || decoded.display_name || 'Anonymous',
        roles: decoded.roles || [],
      };

      logger.debug(
        { socketId: socket.id, userId: decoded.sub },
        'connection_authenticated',
      );
      next();
    } catch (err) {
      logger.warn(
        { socketId: socket.id, error: (err as Error).message },
        'connection_rejected: invalid token',
      );
      next(new Error('Invalid or expired token'));
    }
  };
}

export function extractUserFromSocket(socket: Socket): AuthenticatedUser {
  const authSocket = socket as AuthenticatedSocket;
  return (
    authSocket.user || {
      userId: `anon-${socket.id}`,
      email: '',
      displayName: 'Anonymous',
      roles: [],
    }
  );
}
