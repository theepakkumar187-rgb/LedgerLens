// Chat conversations over the generated client, and the answer stream. The stream is read from
// the fetch response body (EventSource cannot send the Authorization header).

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { api, ifMatchHeaders, unwrap } from '../../api/client';
import type { components } from '../../api/generated/schema';
import { apiErrorFromResponse } from '../../api/problem';
import { createQueryKeys } from '../../api/queryKeys';
import { readSseStream } from '../../api/sse';

export type Conversation = components['schemas']['ConversationOut'];
export type ConversationDetail = components['schemas']['ConversationDetail'];
export type ChatMessage = components['schemas']['MessageOut'];
export type Citation = components['schemas']['CitationOut'];
export type ToolResult = components['schemas']['ToolResultOut'];

export const chatKeys = createQueryKeys('chat');

export function useConversations() {
  return useQuery({
    queryKey: chatKeys.lists(),
    queryFn: ({ signal }) =>
      unwrap(api.GET('/api/v1/chat/conversations', { params: { query: { limit: 100 } }, signal })),
  });
}

export function useConversation(id: string | null) {
  return useQuery({
    queryKey: chatKeys.detail(id ?? ''),
    enabled: Boolean(id),
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/chat/conversations/{conversation_id}', {
          params: { path: { conversation_id: id ?? '' } },
          signal,
        }),
      ),
  });
}

export function useCreateConversation() {
  const queryClient = useQueryClient();
  return useMutation({
    meta: { silent: true },
    mutationFn: (title?: string) =>
      unwrap(api.POST('/api/v1/chat/conversations', { body: { title: title ?? null } })),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: chatKeys.lists() }),
  });
}

export function useRenameConversation() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: ({ conversation, title }: { conversation: Conversation; title: string }) =>
      unwrap(
        api.PATCH('/api/v1/chat/conversations/{conversation_id}', {
          params: { path: { conversation_id: conversation.id } },
          headers: ifMatchHeaders(conversation.etag),
          body: { title },
        }),
      ),
    onSettled: () => queryClient.invalidateQueries({ queryKey: chatKeys.all }),
  });
}

export function useArchiveConversation() {
  const queryClient = useQueryClient();
  return useMutation({
    meta: { successMessage: 'Conversation deleted.' },
    mutationFn: (id: string) =>
      unwrap(
        api.DELETE('/api/v1/chat/conversations/{conversation_id}', {
          params: { path: { conversation_id: id } },
        }),
      ),
    onSettled: () => queryClient.invalidateQueries({ queryKey: chatKeys.all }),
  });
}

export interface StreamHandlers {
  onQuestion?: (message: ChatMessage) => void;
  onStatus?: (stage: string) => void;
  onDelta?: (text: string) => void;
  onDone?: (message: ChatMessage) => void;
}

/**
 * Ask a question in a conversation and follow the streamed answer. Problems before the stream
 * starts (429 rate limit or spend cap, 404, 422) throw an ApiError; an `error` event throws too.
 */
export async function askQuestion(
  conversationId: string,
  content: string,
  handlers: StreamHandlers,
  signal?: AbortSignal,
): Promise<ChatMessage | null> {
  const result = await api.POST('/api/v1/chat/conversations/{conversation_id}/messages', {
    params: { path: { conversation_id: conversationId } },
    body: { content },
    parseAs: 'stream',
    signal,
  });
  if (!result.response.ok) {
    // openapi-fetch has already read the Problem Details body into `error`.
    throw apiErrorFromResponse(result.response, result.error ?? null);
  }
  let done: ChatMessage | null = null;
  let failure: unknown = null;
  await readSseStream(result.data as ReadableStream<Uint8Array> | null, (event) => {
    const data: unknown = JSON.parse(event.data);
    switch (event.event) {
      case 'message':
        handlers.onQuestion?.(data as ChatMessage);
        break;
      case 'status':
        handlers.onStatus?.((data as { stage: string }).stage);
        break;
      case 'delta':
        handlers.onDelta?.((data as { text: string }).text);
        break;
      case 'done':
        done = data as ChatMessage;
        handlers.onDone?.(done);
        break;
      case 'error':
        failure = data;
        break;
      default:
        break;
    }
  });
  if (failure) {
    const status = (failure as { status?: number }).status ?? 500;
    throw apiErrorFromResponse(new Response(null, { status }), failure);
  }
  return done;
}

export const STAGE_LABELS: Record<string, string> = {
  planning: 'Reading your question',
  querying: 'Calculating from your data',
  retrieving: 'Searching the documents you can see',
  answering: 'Writing the answer with sources',
  fallback: 'The AI model is unavailable, so the answer quotes your documents',
};

export const ANSWER_LABELS: Record<
  string,
  { label: string; tone: 'success' | 'warning' | 'danger' | 'info' | 'neutral' }
> = {
  answered: { label: 'Answered from your documents', tone: 'success' },
  tool: { label: 'Calculated from your data', tone: 'info' },
  not_found: { label: 'Not found in your documents', tone: 'neutral' },
  clarify: { label: 'Needs more detail', tone: 'info' },
  not_allowed: { label: 'Not available for your role', tone: 'warning' },
  unverified: { label: 'Sources could not be verified', tone: 'warning' },
  error: { label: 'Something went wrong', tone: 'danger' },
};
