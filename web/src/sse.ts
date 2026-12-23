export type SseEvent = { event: string; data: any };

/** Incremental Server-Sent Events parser: feed() arbitrary chunks, get complete events via the callback. */
export function createSseParser(onEvent: (e: SseEvent) => void) {
  let buffer = "";
  return {
    feed(chunk: string) {
      buffer = (buffer + chunk).replace(/\r\n/g, "\n");
      let idx: number;
      while ((idx = buffer.indexOf("\n\n")) >= 0) {
        const block = buffer.slice(0, idx);
        buffer = buffer.slice(idx + 2);
        let event = "message";
        const data: string[] = [];
        for (const line of block.split("\n")) {
          if (line.startsWith("event:")) event = line.slice(6).trim();
          else if (line.startsWith("data:")) data.push(line.slice(5).trimStart());
        }
        if (data.length) {
          let parsed: any = data.join("\n");
          try {
            parsed = JSON.parse(parsed);
          } catch {
            /* keep raw text */
          }
          onEvent({ event, data: parsed });
        }
      }
    },
  };
}
