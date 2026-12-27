// RFC 9457 Problem Details from the API, parsed into a typed ApiError and mapped to UI states
// (docs/engineering/standards.md, section 10).

export interface FieldError {
  /** JSON pointer to the invalid field, for example "/body/name". */
  pointer: string;
  detail: string;
  type?: string;
}

export interface ProblemDetails {
  type: string;
  title: string;
  status: number;
  /** Stable machine code, for example "auth.forbidden" or "validation_failed". */
  code: string;
  detail?: string;
  instance?: string;
  requestId?: string;
  errors?: FieldError[];
  [extension: string]: unknown;
}

/** UI state a failure maps to. */
export type ProblemKind =
  | 'unauthenticated'
  | 'forbidden'
  | 'notFound'
  | 'conflict'
  | 'validation'
  | 'rateLimited'
  | 'server'
  | 'network'
  | 'client';

export class ApiError extends Error {
  readonly problem: ProblemDetails;
  readonly kind: ProblemKind;
  /** Seconds to wait before retrying (429 and 503 with Retry-After). */
  readonly retryAfterSeconds: number | null;

  constructor(problem: ProblemDetails, retryAfterSeconds: number | null = null) {
    super(problem.detail ?? problem.title);
    this.name = 'ApiError';
    this.problem = problem;
    this.kind = problemKind(problem.status);
    this.retryAfterSeconds = retryAfterSeconds;
  }

  get status(): number {
    return this.problem.status;
  }

  get code(): string {
    return this.problem.code;
  }

  get requestId(): string | undefined {
    return this.problem.requestId;
  }

  get fieldErrors(): FieldError[] {
    return this.problem.errors ?? [];
  }
}

export function problemKind(status: number): ProblemKind {
  if (status === 0) return 'network';
  if (status === 401) return 'unauthenticated';
  if (status === 403) return 'forbidden';
  if (status === 404 || status === 410) return 'notFound';
  if (status === 409 || status === 412 || status === 428) return 'conflict';
  if (status === 400 || status === 422) return 'validation';
  if (status === 429) return 'rateLimited';
  if (status >= 500) return 'server';
  return 'client';
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function parseFieldErrors(value: unknown): FieldError[] | undefined {
  if (!Array.isArray(value)) return undefined;
  return value.filter(isRecord).map((e) => ({
    pointer: typeof e.pointer === 'string' ? e.pointer : '',
    detail: typeof e.detail === 'string' ? e.detail : 'Invalid value',
    type: typeof e.type === 'string' ? e.type : undefined,
  }));
}

export function parseRetryAfter(header: string | null, now: Date = new Date()): number | null {
  if (!header) return null;
  const seconds = Number(header);
  if (Number.isFinite(seconds)) return Math.max(0, Math.ceil(seconds));
  const date = Date.parse(header);
  if (Number.isNaN(date)) return null;
  return Math.max(0, Math.ceil((date - now.getTime()) / 1000));
}

/**
 * Build a ProblemDetails from any error body. Non-problem bodies (an HTML error page from a proxy,
 * plain text) still yield a usable problem with a generic title for the status.
 */
export function toProblem(
  status: number,
  body: unknown,
  requestId?: string | null,
): ProblemDetails {
  const fallbackTitle = defaultTitle(status);
  if (isRecord(body)) {
    const code = typeof body.code === 'string' ? body.code : `http.${status}`;
    return {
      ...body,
      type: typeof body.type === 'string' ? body.type : 'about:blank',
      title: typeof body.title === 'string' ? body.title : fallbackTitle,
      status: typeof body.status === 'number' ? body.status : status,
      code,
      detail: typeof body.detail === 'string' ? body.detail : undefined,
      instance: typeof body.instance === 'string' ? body.instance : undefined,
      requestId: typeof body.requestId === 'string' ? body.requestId : (requestId ?? undefined),
      errors: parseFieldErrors(body.errors),
    };
  }
  return {
    type: 'about:blank',
    title: fallbackTitle,
    status,
    code: `http.${status}`,
    requestId: requestId ?? undefined,
  };
}

export function apiErrorFromResponse(response: Response, body: unknown): ApiError {
  return new ApiError(
    toProblem(response.status, body, response.headers.get('X-Request-Id')),
    parseRetryAfter(response.headers.get('Retry-After')),
  );
}

export function networkError(cause: unknown): ApiError {
  const error = new ApiError({
    type: 'about:blank',
    title: 'Cannot reach LedgerLens',
    status: 0,
    code: 'network_error',
    detail: 'Check your connection and try again.',
  });
  error.cause = cause;
  return error;
}

function defaultTitle(status: number): string {
  switch (problemKind(status)) {
    case 'unauthenticated':
      return 'Your session has ended';
    case 'forbidden':
      return 'You do not have access';
    case 'notFound':
      return 'Not found';
    case 'conflict':
      return 'This item was changed by someone else';
    case 'validation':
      return 'Some fields need attention';
    case 'rateLimited':
      return 'Too many requests';
    case 'server':
      return 'Something went wrong on our side';
    case 'network':
      return 'Cannot reach LedgerLens';
    default:
      return 'The request could not be completed';
  }
}

export interface ProblemMessage {
  kind: ProblemKind;
  title: string;
  message: string;
  /** Whether a plain retry may succeed. */
  retryable: boolean;
  requestId?: string;
  retryAfterSeconds: number | null;
  fieldErrors: FieldError[];
}

/**
 * User-facing description of any thrown value. 403 never echoes server detail, so a user without
 * access learns nothing about the resource.
 */
export function describeProblem(error: unknown): ProblemMessage {
  if (!(error instanceof ApiError)) {
    return {
      kind: 'client',
      title: 'Something went wrong',
      message: 'An unexpected error occurred in the application. Reload the page and try again.',
      retryable: true,
      retryAfterSeconds: null,
      fieldErrors: [],
    };
  }
  const base = {
    kind: error.kind,
    requestId: error.requestId,
    retryAfterSeconds: error.retryAfterSeconds,
    fieldErrors: error.fieldErrors,
  };
  switch (error.kind) {
    case 'unauthenticated':
      return {
        ...base,
        title: 'Your session has ended',
        message: 'Sign in again to continue.',
        retryable: false,
      };
    case 'forbidden':
      return {
        ...base,
        title: 'You do not have access',
        message: 'Your role does not include this action. Ask an administrator if you need it.',
        retryable: false,
      };
    case 'notFound':
      return {
        ...base,
        title: 'Not found',
        message: 'The item does not exist or is no longer available.',
        retryable: false,
      };
    case 'conflict':
      return {
        ...base,
        title: 'Changed by someone else',
        message: 'This item was updated after you opened it. Reload to see the latest version.',
        retryable: true,
      };
    case 'validation':
      return {
        ...base,
        title: error.problem.title,
        message: error.problem.detail ?? 'Check the highlighted fields and try again.',
        retryable: false,
      };
    case 'rateLimited':
      return {
        ...base,
        title: 'Too many requests',
        message:
          error.retryAfterSeconds !== null
            ? `Try again in ${error.retryAfterSeconds} seconds.`
            : 'Wait a moment and try again.',
        retryable: true,
      };
    case 'server':
      return {
        ...base,
        title: 'Something went wrong on our side',
        message: 'The service could not complete the request. Try again in a moment.',
        retryable: true,
      };
    case 'network':
      return {
        ...base,
        title: 'Cannot reach LedgerLens',
        message: 'Check your connection and try again.',
        retryable: true,
      };
    default:
      return {
        ...base,
        title: error.problem.title,
        message: error.problem.detail ?? 'The request could not be completed.',
        retryable: false,
      };
  }
}

/** Field errors keyed by the last pointer segment, ready for Mantine form `setErrors`. */
export function fieldErrorMap(error: unknown): Record<string, string> {
  if (!(error instanceof ApiError)) return {};
  const map: Record<string, string> = {};
  for (const e of error.fieldErrors) {
    const key = e.pointer.split('/').filter(Boolean).pop();
    if (key && !(key in map)) map[key] = e.detail;
  }
  return map;
}
