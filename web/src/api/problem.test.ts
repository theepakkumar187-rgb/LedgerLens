import {
  ApiError,
  apiErrorFromResponse,
  describeProblem,
  fieldErrorMap,
  networkError,
  parseRetryAfter,
  problemKind,
  toProblem,
} from './problem';

function problemResponse(status: number, body: unknown, headers: Record<string, string> = {}) {
  return new Response(typeof body === 'string' ? body : JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/problem+json', ...headers },
  });
}

describe('problemKind', () => {
  it.each([
    [401, 'unauthenticated'],
    [403, 'forbidden'],
    [404, 'notFound'],
    [409, 'conflict'],
    [412, 'conflict'],
    [428, 'conflict'],
    [422, 'validation'],
    [429, 'rateLimited'],
    [500, 'server'],
    [503, 'server'],
    [0, 'network'],
    [418, 'client'],
  ])('maps %i to %s', (status, kind) => {
    expect(problemKind(status)).toBe(kind);
  });
});

describe('Problem Details parsing', () => {
  it('keeps code, request id and extension members', () => {
    const problem = toProblem(422, {
      type: 'https://ledgerlens.example/problems/validation_failed',
      title: 'The request is not valid',
      status: 422,
      code: 'validation_failed',
      detail: 'One or more fields are invalid.',
      requestId: 'req-1',
      errors: [{ pointer: '/body/name', detail: 'Field required', type: 'missing' }],
      extra: 42,
    });
    expect(problem.code).toBe('validation_failed');
    expect(problem.requestId).toBe('req-1');
    expect(problem.errors).toEqual([
      { pointer: '/body/name', detail: 'Field required', type: 'missing' },
    ]);
    expect(problem.extra).toBe(42);
  });

  it('builds a usable problem from a non-JSON body', () => {
    const problem = toProblem(502, '<html>Bad gateway</html>', 'req-2');
    expect(problem).toMatchObject({ status: 502, code: 'http.502', requestId: 'req-2' });
    expect(problem.title).toBe('Something went wrong on our side');
  });

  it('reads Retry-After seconds and HTTP dates', () => {
    expect(parseRetryAfter('7')).toBe(7);
    expect(parseRetryAfter(null)).toBeNull();
    const now = new Date('2026-01-01T00:00:00Z');
    expect(parseRetryAfter('Thu, 01 Jan 2026 00:00:30 GMT', now)).toBe(30);
    expect(parseRetryAfter('soon')).toBeNull();
  });

  it('creates an ApiError from a response, using X-Request-Id when the body has none', async () => {
    const response = problemResponse(
      429,
      { title: 'Too many requests', status: 429, code: 'rate_limited' },
      { 'Retry-After': '12', 'X-Request-Id': 'req-3' },
    );
    const error = apiErrorFromResponse(response, await response.json());
    expect(error).toBeInstanceOf(ApiError);
    expect(error.kind).toBe('rateLimited');
    expect(error.retryAfterSeconds).toBe(12);
    expect(error.requestId).toBe('req-3');
  });
});

describe('describeProblem', () => {
  const error = (status: number, body: Record<string, unknown> = {}) =>
    new ApiError(toProblem(status, { status, code: 'x', title: 'Server title', ...body }));

  it('never echoes server detail for 403', () => {
    const message = describeProblem(error(403, { detail: 'Contract 123 belongs to Operations' }));
    expect(message.title).toBe('You do not have access');
    expect(message.message).not.toContain('Operations');
    expect(message.retryable).toBe(false);
  });

  it('offers reload for 409/412 and retry for 5xx and network', () => {
    expect(describeProblem(error(412))).toMatchObject({ kind: 'conflict', retryable: true });
    expect(describeProblem(error(500))).toMatchObject({ kind: 'server', retryable: true });
    expect(describeProblem(networkError(new TypeError('Failed to fetch')))).toMatchObject({
      kind: 'network',
      retryable: true,
    });
  });

  it('tells the user how long to wait on 429', () => {
    const limited = new ApiError(toProblem(429, { code: 'rate_limited' }), 30);
    expect(describeProblem(limited).message).toBe('Try again in 30 seconds.');
  });

  it('passes validation detail and field errors through', () => {
    const invalid = error(422, {
      detail: 'One or more fields are invalid.',
      errors: [
        { pointer: '/body/amount', detail: 'Must be positive' },
        { pointer: '/body/currency', detail: 'Unknown currency' },
      ],
    });
    expect(describeProblem(invalid).fieldErrors).toHaveLength(2);
    expect(fieldErrorMap(invalid)).toEqual({
      amount: 'Must be positive',
      currency: 'Unknown currency',
    });
  });

  it('handles non-API errors', () => {
    expect(describeProblem(new Error('boom'))).toMatchObject({
      kind: 'client',
      title: 'Something went wrong',
    });
    expect(fieldErrorMap(new Error('boom'))).toEqual({});
  });
});
