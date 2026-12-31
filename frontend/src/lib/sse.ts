import type {
  AskResponse,
  LegalBrief,
  LocalOffice,
  SourceItem,
  ToolCard,
} from "../app/i18n";

export interface StreamStageEvent {
  step: "routing" | "extracting" | "retrieving" | "drafting" | "verifying";
  lang?: "fr" | "en";
  regime_id?: string;
  regime_label?: string;
}

export interface StreamBriefEvent {
  brief: LegalBrief;
  tool_cards: ToolCard[];
  local_office: LocalOffice | null;
  sources: SourceItem[];
  governing: "agreement" | "general" | null;
  regime_id: string | null;
}

export interface StreamDeltaEvent {
  kind: AskResponse["kind"];
  summary?: string | null;
  sentences: AskResponse["sentences"];
  blocks: AskResponse["blocks"];
  sources: AskResponse["sources"];
  brief?: LegalBrief | null;
}

export interface StreamHandlers {
  onStage?: (ev: StreamStageEvent) => void;
  onBrief?: (ev: StreamBriefEvent) => void;
  onDelta?: (ev: StreamDeltaEvent) => void;
  onDone?: (ev: AskResponse) => void;
  onError?: (detail: string) => void;
}

/**
 * Consume an SSE Response body via ReadableStream (`fetch` POST + `getReader`), keeping
 * POST payloads and auth cookies out of query strings.
 */
export async function consumeAskStream(
  response: Response,
  handlers: StreamHandlers,
): Promise<{
  receivedDone: boolean;
  receivedError: boolean;
  receivedBrief: boolean;
  receivedDelta: boolean;
}> {
  if (!response.body) {
    return {
      receivedDone: false,
      receivedError: false,
      receivedBrief: false,
      receivedDelta: false,
    };
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let receivedDone = false;
  let receivedError = false;
  let receivedBrief = false;
  let receivedDelta = false;

  const dispatch = (rawBlock: string) => {
    let eventName = "";
    const dataLines: string[] = [];
    for (const rawLine of rawBlock.split(/\r?\n/)) {
      if (rawLine.startsWith("event:")) {
        eventName = rawLine.slice(6).trim();
      } else if (rawLine.startsWith("data:")) {
        dataLines.push(rawLine.slice(5).trim());
      }
    }
    if (!eventName || dataLines.length === 0) return;
    let payload: unknown;
    try {
      payload = JSON.parse(dataLines.join("\n"));
    } catch {
      return;
    }
    switch (eventName) {
      case "stage":
        handlers.onStage?.(payload as StreamStageEvent);
        break;
      case "brief":
        receivedBrief = true;
        handlers.onBrief?.(payload as StreamBriefEvent);
        break;
      case "delta":
        receivedDelta = true;
        handlers.onDelta?.(payload as StreamDeltaEvent);
        break;
      case "done":
        receivedDone = true;
        handlers.onDone?.(payload as AskResponse);
        break;
      case "error": {
        receivedError = true;
        const detail =
          typeof payload === "object" && payload !== null && "detail" in payload
            ? String((payload as { detail: unknown }).detail)
            : "upstream_unavailable";
        handlers.onError?.(detail);
        break;
      }
      default:
        break;
    }
  };

  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const blocks = buffer.split(/\r?\n\r?\n/);
      buffer = blocks.pop() ?? "";
      for (const block of blocks) {
        if (block.trim()) dispatch(block);
      }
    }
    if (buffer.trim()) {
      dispatch(buffer);
    }
  } finally {
    reader.releaseLock();
  }

  return { receivedDone, receivedError, receivedBrief, receivedDelta };
}
