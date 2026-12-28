// The only way the web app talks to the backend: openapi-fetch over the generated schema, with
// auth, request ids, Idempotency-Key on POST and Problem Details errors.

import createClient, { type Middleware } from 'openapi-fetch';

import { config } from '../config';
import type { paths } from './generated/schema';
import { ApiError, apiErrorFromResponse, networkError } from './problem';

type TokenProvider = () => Promise<string | null> | string | null;
type UnauthenticatedHandler = (error: ApiError) => void;

let tokenProvider: TokenProvider = () => null;
let unauthenticatedHandler: UnauthenticatedHandler = () => {};

/** Called by AuthProvider so every request carries the current access token. */
export function setAccessTokenProvider(provider: TokenProvider): void {
  tokenProvider = provider;
}

/** Called by AuthProvider; invoked when the API answers 401 so the user can sign in again. */
export function setUnauthenticatedHandler(handler: UnauthenticatedHandler): void {
  unauthenticatedHandler = handler;
}

export function newRequestId(): string {
  return crypto.randomUUID();
}

/** Idempotency-Key header. Create it once per user action and reuse it on retries. */
export function idempotencyHeaders(key: string = crypto.randomUUID()): {
  'Idempotency-Key': string;
} {
  return { 'Idempotency-Key': key };
}

/** If-Match header for updates of a resource read with an ETag. */
export function ifMatchHeaders(etag: string): { 'If-Match': string } {
  return { 'If-Match': etag };
}

export function etagOf(response: Response): string | null {
  return response.headers.get('ETag');
}

export const authMiddleware: Middleware = {
  async onRequest({ request }) {
    const token = await tokenProvider();
    if (token) request.headers.set('Authorization', `Bearer ${token}`);
    if (!request.headers.has('X-Request-Id')) request.headers.set('X-Request-Id', newRequestId());
    if (request.method === 'POST' && !request.headers.has('Idempotency-Key')) {
      request.headers.set('Idempotency-Key', crypto.randomUUID());
    }
    return request;
  },
  onResponse({ response }) {
    if (response.status === 401) {
      unauthenticatedHandler(apiErrorFromResponse(response, null));
    }
    return response;
  },
};

// `fetch` is looked up on every call (not captured at import) so tests can stub it.
export const api = createClient<paths>({
  baseUrl: config.apiBaseUrl,
  fetch: (input: Request) => globalThis.fetch(input),
});
api.use(authMiddleware);

interface ClientResult<T> {
  data?: T;
  error?: unknown;
  response: Response;
}

/**
 * Await a generated-client call and return its data, or throw an ApiError built from the
 * Problem Details body. Use inside TanStack Query `queryFn` and `mutationFn`.
 */
export async function unwrap<T>(call: Promise<ClientResult<T>>): Promise<T> {
  let result: ClientResult<T>;
  try {
    result = await call;
  } catch (cause) {
    if (cause instanceof DOMException && cause.name === 'AbortError') throw cause;
    throw networkError(cause);
  }
  if (result.error !== undefined || !result.response.ok) {
    throw apiErrorFromResponse(result.response, result.error);
  }
  return result.data as T;
}

/** Like unwrap, but also returns the ETag for a later If-Match update. */
export async function unwrapWithEtag<T>(
  call: Promise<ClientResult<T>>,
): Promise<{ data: T; etag: string | null }> {
  let response: Response | undefined;
  const data = await unwrap(
    call.then((r) => {
      response = r.response;
      return r;
    }),
  );
  return { data, etag: response ? etagOf(response) : null };
}

export { ApiError };
