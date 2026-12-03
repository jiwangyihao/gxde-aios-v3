import {
  LlmError, ToolCallId, projectToolUpdates,
  type AssistantMessage, type GenerateOptions, type StreamChunk,
} from '@deepseek-ai/dsh-llm';
import type {
  AssistantMessage as PiAssistant, AssistantMessageEvent, JsonObject, Message as PiMessage,
  TranscriptContext, Usage as PiUsage,
} from '@earendil-works/pi-ai';
import { normalizeContext } from '@earendil-works/pi-ai/utils/transcript';
import { object } from './accounting.js';

const replayKind = 'gxde-receipt-openai';
// Pi requires historical accounting fields, but its message serializer never sends them.
// These are not observations and are never returned as native usage or reported money.
const transcriptUsage: PiUsage = Object.freeze({
  input: 0, output: 0, cacheRead: 0, cacheWrite: 0, totalTokens: 0,
  cost: Object.freeze({ input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 }),
});

function toolArguments(raw: string): JsonObject {
  let value: unknown;
  try { value = JSON.parse(raw); } catch {
    throw new LlmError('account-cost: history contains invalid tool arguments', 'INVALID_REQUEST');
  }
  if (value === null || typeof value !== 'object' || Array.isArray(value)) {
    throw new LlmError('account-cost: history tool arguments must be a JSON object', 'INVALID_REQUEST');
  }
  return value as JsonObject;
}

function assistant(message: AssistantMessage): PiAssistant {
  const envelope = object(message.source.replayState);
  const response = object(envelope.response);
  const blocks = response.kind === replayKind && response.version === 1 &&
    response.provider === message.source.provider && response.model === message.source.model &&
    Array.isArray(envelope.blocks) && envelope.blocks.length === message.content.length
    ? envelope.blocks : undefined;
  const content: PiAssistant['content'] = message.content.map((block, index) => {
    const saved = object(blocks?.[index]);
    const replay = saved.type === block.type ? saved : {};
    switch (block.type) {
      case 'text': return { type: 'text', text: block.text };
      case 'reasoning': return {
        type: 'thinking', thinking: block.text,
        ...(typeof replay.thinkingSignature === 'string' ? { thinkingSignature: replay.thinkingSignature } : {}),
        ...(replay.redacted === true ? { redacted: true } : {}),
      };
      case 'tool-call': return {
        type: 'toolCall', id: block.id, name: block.name, arguments: toolArguments(block.arguments),
        ...(typeof replay.thoughtSignature === 'string' ? { thoughtSignature: replay.thoughtSignature } : {}),
      };
      default: throw new LlmError('account-cost: unsupported assistant content', 'UNSUPPORTED_CONTENT');
    }
  });
  return {
    role: 'assistant', api: 'openai-completions', provider: message.source.provider, model: message.source.model,
    content, usage: transcriptUsage, timestamp: 0,
    stopReason: content.some(block => block.type === 'toolCall') ? 'toolUse' : 'stop',
    ...(blocks && typeof response.responseId === 'string' ? { responseId: response.responseId } : {}),
  };
}

/** Translate only model-facing content; source/user context and charge tickets never become prompt text. */
export function openAiContext(options: GenerateOptions): TranscriptContext {
  // Validate before native projection drops developer tool updates. No unsupported content is silently lost.
  for (const message of options.messages) {
    for (const block of message.content) {
      const supported = message.role === 'developer'
        ? block.type === 'tool-addition' || block.type === 'tool-removal'
        : message.role === 'assistant'
          ? block.type === 'text' || block.type === 'reasoning' || block.type === 'tool-call'
          : block.type === 'text';
      if (!supported) throw new LlmError('account-cost: this chat route accepts text and structured tools, not attachments or other content', 'UNSUPPORTED_CONTENT');
    }
  }
  // Standard Chat Completions sends the complete current tool declarations, not in-history tool changes.
  const projected = projectToolUpdates(options.messages, options.tools, undefined, options.toolHistory);
  const messages: PiMessage[] = [];
  const toolNames = new Map<string, string>();
  for (const message of projected.messages) {
    if (message.role === 'assistant') {
      const converted = assistant(message);
      for (const block of converted.content) if (block.type === 'toolCall') toolNames.set(block.id, block.name);
      messages.push(converted);
      continue;
    }
    let text = '';
    for (const block of message.content) {
      if (block.type !== 'text') throw new LlmError('account-cost: unsupported chat content', 'UNSUPPORTED_CONTENT');
      text += block.text;
    }
    if (message.role === 'system') messages.push({ role: 'system', content: text, timestamp: 0 });
    else if (message.role === 'user') messages.push({ role: 'user', content: text, timestamp: 0 });
    else if (message.role === 'tool') {
      const name = toolNames.get(message.toolCallId);
      if (name === undefined) throw new LlmError('account-cost: tool result has no preceding tool call', 'INVALID_REQUEST');
      messages.push({
        role: 'toolResult', toolCallId: message.toolCallId, toolName: name,
        content: [{ type: 'text', text }], isError: message.isError === true, timestamp: 0,
      });
    } else throw new LlmError('account-cost: unsupported chat message role', 'UNSUPPORTED_CONTENT');
  }
  return normalizeContext({
    messages, ...(options.system === undefined ? {} : { systemPrompt: options.system }),
    ...(projected.tools === undefined ? {} : { tools: projected.tools.map(tool => ({
      name: tool.name, description: tool.description, parameters: tool.parameters,
    })) }),
  });
}

/** Block indexes follow Pi's first-seen order; tool argument strings stay exactly as streamed. */
export class OpenAiBlocks {
  readonly #arguments = new Map<number, string>();
  malformedTools = false;
  completedToolCall = false;

  chunk(event: AssistantMessageEvent): StreamChunk | undefined {
    switch (event.type) {
      case 'start': return;
      case 'text_start': return { type: 'block-start', index: event.contentIndex, blockType: 'text' };
      case 'text_delta': return { type: 'text-delta', index: event.contentIndex, text: event.delta };
      case 'text_end': return { type: 'block-end', index: event.contentIndex, block: { type: 'text', text: event.content } };
      case 'thinking_start': return { type: 'block-start', index: event.contentIndex, blockType: 'reasoning' };
      case 'thinking_delta': return { type: 'reasoning-delta', index: event.contentIndex, text: event.delta };
      case 'thinking_end': return { type: 'block-end', index: event.contentIndex, block: { type: 'reasoning', text: event.content } };
      case 'toolcall_start':
        this.#arguments.set(event.contentIndex, '');
        return { type: 'block-start', index: event.contentIndex, blockType: 'tool-call' };
      case 'toolcall_delta': {
        this.#arguments.set(event.contentIndex, (this.#arguments.get(event.contentIndex) ?? '') + event.delta);
        const block = event.partial.content[event.contentIndex];
        if (block?.type !== 'toolCall') throw new LlmError('account-cost: invalid streamed tool call', 'MALFORMED_RESPONSE');
        return {
          type: 'tool-call-delta', index: event.contentIndex, id: ToolCallId(block.id),
          ...(block.name ? { name: block.name } : {}), argumentsDelta: event.delta,
        };
      }
      case 'toolcall_end': {
        const raw = this.#arguments.get(event.contentIndex);
        this.#arguments.delete(event.contentIndex);
        if (!raw || event.toolCall.argumentsError !== undefined || !event.toolCall.id || !event.toolCall.name) {
          this.malformedTools = true;
          // A length finish lets the native assembler drop the unfinished call; other finishes fail.
          return;
        }
        this.completedToolCall = true;
        return {
          type: 'block-end', index: event.contentIndex,
          block: { type: 'tool-call', id: ToolCallId(event.toolCall.id), name: event.toolCall.name, arguments: raw },
        };
      }
      case 'done':
      case 'error': return;
    }
  }
}

/** Keep useful provider replay state separate from the bridge's response-level charge ticket. */
export function openAiReplay(message: PiAssistant) {
  return {
    response: {
      kind: replayKind, version: 1, api: message.api, provider: message.provider, model: message.model,
      stopReason: message.stopReason,
      ...(message.responseId === undefined ? {} : { responseId: message.responseId }),
      ...(message.responseModel === undefined ? {} : { responseModel: message.responseModel }),
      ...(message.rawStopReason === undefined ? {} : { rawStopReason: message.rawStopReason }),
    },
    blocks: message.content.map(block => {
      switch (block.type) {
        case 'text': return { type: 'text' };
        case 'thinking': return {
          type: 'reasoning',
          ...(block.thinkingSignature === undefined ? {} : { thinkingSignature: block.thinkingSignature }),
          ...(block.redacted === undefined ? {} : { redacted: block.redacted }),
        };
        case 'toolCall': return {
          type: 'tool-call',
          ...(block.thoughtSignature === undefined ? {} : { thoughtSignature: block.thoughtSignature }),
        };
      }
    }),
  };
}
