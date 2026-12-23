import { describe, expect, it } from "vitest";
import { createSseParser, type SseEvent } from "../sse";

describe("createSseParser", () => {
  it("assembles events split across arbitrary chunk boundaries", () => {
    const events: SseEvent[] = [];
    const p = createSseParser((e) => events.push(e));
    const stream = 'event: run\ndata: {"run_id":"r1"}\n\nevent: final\r\ndata: {"data":{"answer":"hi"}}\r\n\r\n';
    for (const ch of stream) p.feed(ch);
    expect(events).toEqual([
      { event: "run", data: { run_id: "r1" } },
      { event: "final", data: { data: { answer: "hi" } } },
    ]);
  });

  it("keeps non-JSON data as text", () => {
    const events: SseEvent[] = [];
    createSseParser((e) => events.push(e)).feed("data: plain\n\n");
    expect(events).toEqual([{ event: "message", data: "plain" }]);
  });
});
