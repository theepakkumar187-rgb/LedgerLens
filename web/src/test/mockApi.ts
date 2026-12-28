// Stub the API at the fetch level: the generated client, middleware and Problem Details parsing
// all run for real.

export type MockHandler = (
  request: Request,
  match: RegExpMatchArray,
) => Response | Promise<Response>;

export interface MockRoute {
  method: string;
  path: RegExp;
  handler: MockHandler;
}

export function json(body: unknown, init: ResponseInit = {}): Response {
  return new Response(JSON.stringify(body), {
    status: 200,
    ...init,
    headers: { 'Content-Type': 'application/json', ...(init.headers ?? {}) },
  });
}

export function problem(status: number, code: string, title: string, extra = {}): Response {
  return new Response(JSON.stringify({ type: 'about:blank', title, status, code, ...extra }), {
    status,
    headers: { 'Content-Type': 'application/problem+json' },
  });
}

/** Install a fetch stub; returns the recorded requests. Unmatched requests answer 404. */
export function mockApi(routes: MockRoute[]): Request[] {
  const calls: Request[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: Request) => {
      calls.push(input);
      const url = new URL(input.url);
      for (const route of routes) {
        const match = url.pathname.match(route.path);
        if (route.method === input.method && match) return route.handler(input, match);
      }
      return problem(404, 'not_found', 'Not found');
    }),
  );
  return calls;
}

export function route(method: string, path: RegExp, handler: MockHandler): MockRoute {
  return { method, path, handler };
}
