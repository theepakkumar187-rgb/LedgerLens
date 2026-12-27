import { createSseParser, readSseStream, type SseEvent } from './sse';

describe('SSE parser', () => {
  it('parses named events split across chunks', () => {
    const parse = createSseParser();
    expect(parse('event: job\ndata: {"status":')).toEqual([]);
    expect(parse('"running"}\n\n: keep-alive\n\nevent: end\ndata: done\r\n\r\n')).toEqual([
      { event: 'job', data: '{"status":"running"}', id: undefined },
      { event: 'end', data: 'done', id: undefined },
    ]);
  });

  it('joins multi-line data and keeps ids', () => {
    const parse = createSseParser();
    expect(parse('id: 7\ndata: a\ndata: b\n\n')).toEqual([
      { event: 'message', data: 'a\nb', id: '7' },
    ]);
  });

  it('reads a byte stream to the end', async () => {
    const body = new Response('event: job\ndata: 1\n\nevent: end\ndata: 2\n\n').body;
    const events: SseEvent[] = [];
    await readSseStream(body, (e) => events.push(e));
    expect(events.map((e) => e.event)).toEqual(['job', 'end']);
  });
});
