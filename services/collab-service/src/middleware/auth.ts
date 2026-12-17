import { jwtVerify } from 'jose';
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

export interface OidcSettings {
  issuer: string;
  clientId: string;
  clientSecret: string;
}

/**
 * Validates an OIDC access token (HS256, signed with the OIDC client secret per OIDC Core 1.0
 * section 10.1): signature, issuer, audience, expiry and subject. Refresh tokens are rejected.
 */
export async function verifyAccessToken(
  token: string,
  oidc: OidcSettings,
): Promise<AuthenticatedUser> {
  if (!oidc.clientSecret) {
    throw new Error('OIDC client secret is not configured');
  }
  const { payload } = await jwtVerify(
    token,
    new TextEncoder().encode(oidc.clientSecret),
    {
      issuer: oidc.issuer,
      audience: oidc.clientId,
      algorithms: ['HS256'],
      requiredClaims: ['sub', 'exp'],
    },
  );
  if (payload.type === 'refresh') {
    throw new Error('Refresh tokens cannot be used for collaboration sessions');
  }
  return {
    userId: payload.sub as string,
    email: (payload.email as string) || '',
    displayName:
      (payload.name as string) || (payload.display_name as string) || 'Anonymous',
    roles: (payload.roles as string[]) || [],
  };
}

export function createAuthMiddleware(oidc: OidcSettings, logger: Logger) {
  return (socket: Socket, next: (err?: ExtendedError) => void): void => {
    const token =
      socket.handshake.auth?.token ||
      socket.handshake.headers?.authorization?.replace('Bearer ', '');

    if (!token) {
      logger.warn({ socketId: socket.id }, 'connection_rejected: no token provided');
      next(new Error('Authentication required'));
      return;
    }

    verifyAccessToken(token, oidc)
      .then((user) => {
        (socket as AuthenticatedSocket).user = user;
        logger.debug(
          { socketId: socket.id, userId: user.userId },
          'connection_authenticated',
        );
        next();
      })
      .catch((err: Error) => {
        logger.warn(
          { socketId: socket.id, error: err.message },
          'connection_rejected: invalid token',
        );
        next(new Error('Invalid or expired token'));
      });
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
