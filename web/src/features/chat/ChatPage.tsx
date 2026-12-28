import {
  ActionIcon,
  Alert,
  Box,
  Button,
  Card,
  Chip,
  Drawer,
  Group,
  Loader,
  Menu,
  Modal,
  Paper,
  ScrollArea,
  Skeleton,
  Stack,
  Text,
  Textarea,
  TextInput,
  Title,
  Tooltip,
  UnstyledButton,
  VisuallyHidden,
} from '@mantine/core';
import { useQueryClient } from '@tanstack/react-query';
import {
  IconDots,
  IconExternalLink,
  IconMessageChatbot,
  IconMessagePlus,
  IconPencil,
  IconPlayerStopFilled,
  IconRobot,
  IconSend,
  IconShieldSearch,
  IconTrash,
} from '@tabler/icons-react';
import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from 'react';
import { Link, useSearchParams } from 'react-router-dom';

import { ApiError } from '../../api/problem';
import { useSession } from '../../app/auth/sessionContext';
import { ConfirmDialog, DateText, EmptyState, PageHeader, ProblemAlert } from '../../components';
import { useDocumentPdf } from '../contracts/api';
import { PdfViewer } from '../contracts/components/PdfViewer';
import { documentLink } from '../search/api';
import {
  STAGE_LABELS,
  askQuestion,
  chatKeys,
  useArchiveConversation,
  useConversation,
  useConversations,
  useCreateConversation,
  useRenameConversation,
  type ChatMessage,
  type Citation,
  type Conversation,
} from './api';
import classes from './Chat.module.css';
import { AssistantMessage, UserMessage } from './MessageView';

const MAX_CHARS = 2000;

interface Pending {
  question: string;
  stored: ChatMessage | null;
  stage: string | null;
  text: string;
}

function SourceDrawer({ citation, onClose }: { citation: Citation | null; onClose: () => void }) {
  const pdf = useDocumentPdf(citation?.documentId);
  const [page, setPage] = useState(citation?.page ?? 1);
  useEffect(() => setPage(citation?.page ?? 1), [citation]);
  return (
    <Drawer
      opened={citation !== null}
      onClose={onClose}
      position="right"
      size="xl"
      title={
        citation ? (
          <Stack gap={0}>
            <Text fw={600}>{citation.title ?? citation.filename}</Text>
            <Text size="xs" c="dimmed">
              Page {citation.page}
              {citation.sectionTitle ? ` · ${citation.sectionTitle}` : ''}
            </Text>
          </Stack>
        ) : null
      }
      closeButtonProps={{ 'aria-label': 'Close the source' }}
    >
      {citation ? (
        <Stack gap="sm" data-testid="source-viewer">
          <Group justify="flex-end">
            <Button
              component={Link}
              to={documentLink(citation, citation.page, citation.bbox)}
              size="compact-sm"
              variant="light"
              leftSection={<IconExternalLink size={14} aria-hidden />}
            >
              {citation.contractId ? 'Open the contract' : 'Open the document'}
            </Button>
          </Group>
          {pdf.data ? (
            <PdfViewer
              data={pdf.data}
              page={page}
              onPageChange={setPage}
              highlight={
                citation.bbox
                  ? { page: citation.page, bbox: citation.bbox, label: 'the quoted passage' }
                  : null
              }
              title={citation.filename}
            />
          ) : pdf.error ? (
            <ProblemAlert error={pdf.error} onRetry={() => void pdf.refetch()} />
          ) : (
            <Skeleton height={560} radius="md" role="status" aria-label="Loading document" />
          )}
        </Stack>
      ) : null}
    </Drawer>
  );
}

function ConversationItem({
  conversation,
  active,
  onSelect,
  onRename,
  onDelete,
}: {
  conversation: Conversation;
  active: boolean;
  onSelect: () => void;
  onRename: () => void;
  onDelete: () => void;
}) {
  return (
    <Group
      gap={4}
      wrap="nowrap"
      px="xs"
      py={6}
      className={active ? classes.conversationActive : undefined}
      style={{ borderRadius: 'var(--mantine-radius-sm)' }}
    >
      <UnstyledButton
        onClick={onSelect}
        style={{ flex: 1, minWidth: 0 }}
        aria-current={active ? 'page' : undefined}
        data-testid="conversation-item"
      >
        <Text size="sm" fw={active ? 600 : 500} lineClamp={1}>
          {conversation.title}
        </Text>
        <DateText
          value={conversation.lastMessageAt ?? conversation.createdAt}
          mode="relative"
          size="xs"
          c="dimmed"
        />
      </UnstyledButton>
      <Menu position="bottom-end" withinPortal>
        <Menu.Target>
          <ActionIcon variant="subtle" size="sm" aria-label={`Actions for ${conversation.title}`}>
            <IconDots size={14} aria-hidden />
          </ActionIcon>
        </Menu.Target>
        <Menu.Dropdown>
          <Menu.Item leftSection={<IconPencil size={14} aria-hidden />} onClick={onRename}>
            Rename
          </Menu.Item>
          <Menu.Item
            color="red"
            leftSection={<IconTrash size={14} aria-hidden />}
            onClick={onDelete}
          >
            Delete
          </Menu.Item>
        </Menu.Dropdown>
      </Menu>
    </Group>
  );
}

export function ChatPage() {
  const { can } = useSession();
  const [params, setParams] = useSearchParams();
  const conversationId = params.get('c');
  const queryClient = useQueryClient();
  const conversations = useConversations();
  const conversation = useConversation(conversationId);
  const create = useCreateConversation();
  const rename = useRenameConversation();
  const archive = useArchiveConversation();
  const [draft, setDraft] = useState('');
  const [pending, setPending] = useState<Pending | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [source, setSource] = useState<Citation | null>(null);
  const [renaming, setRenaming] = useState<Conversation | null>(null);
  const [newTitle, setNewTitle] = useState('');
  const [deleting, setDeleting] = useState<Conversation | null>(null);
  const controller = useRef<AbortController | null>(null);
  const bottom = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLTextAreaElement>(null);

  const messages = useMemo(() => conversation.data?.messages ?? [], [conversation.data]);
  const streaming = pending !== null;

  useEffect(() => {
    bottom.current?.scrollIntoView({ block: 'end' });
  }, [messages.length, pending?.text, pending?.stage]);

  useEffect(() => () => controller.current?.abort(), []);

  function select(id: string | null) {
    controller.current?.abort();
    setPending(null);
    setError(null);
    const next = new URLSearchParams(params);
    if (id) next.set('c', id);
    else next.delete('c');
    setParams(next);
  }

  async function send(text: string) {
    const question = text.trim();
    if (!question || streaming) return;
    setError(null);
    setDraft('');
    setPending({ question, stored: null, stage: 'planning', text: '' });
    const abort = new AbortController();
    controller.current = abort;
    try {
      let id = conversationId;
      if (!id) {
        const created = await create.mutateAsync(undefined);
        id = created.id;
        const next = new URLSearchParams(params);
        next.set('c', id);
        setParams(next, { replace: true });
      }
      await askQuestion(
        id,
        question,
        {
          onQuestion: (stored) => setPending((p) => (p ? { ...p, stored } : p)),
          // 'fallback': the live model failed mid-answer; the offline answer replaces its text.
          onStatus: (stage) =>
            setPending((p) => (p ? { ...p, stage, text: stage === 'fallback' ? '' : p.text } : p)),
          onDelta: (delta) => setPending((p) => (p ? { ...p, text: p.text + delta } : p)),
        },
        abort.signal,
      );
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: chatKeys.detail(id) }),
        queryClient.invalidateQueries({ queryKey: chatKeys.lists() }),
      ]);
    } catch (cause) {
      if (!(cause instanceof DOMException && cause.name === 'AbortError')) {
        setError(cause);
        setDraft(question);
      }
      if (conversationId) {
        void queryClient.invalidateQueries({ queryKey: chatKeys.detail(conversationId) });
      }
    } finally {
      setPending(null);
      controller.current = null;
      input.current?.focus();
    }
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      void send(draft);
    }
  }

  const suggestions = [
    'Which contracts renew in the next 90 days?',
    'What is the notice period of the Atlas hardware maintenance agreement?',
    'Which law governs the Quantix software licence?',
    ...(can('invoices:read') ? ['How much have we spent with Brightwave?'] : []),
    ...(can('budget:read') ? ['Show the remaining budget by department'] : []),
  ];
  const list = conversations.data?.items ?? [];
  const showEmpty = !conversationId && !streaming;

  return (
    <>
      <PageHeader
        title="Chat"
        description="Ask questions about your contracts, invoices and budgets. Answers only use documents your role and departments can see, and every statement cites its page."
        actions={
          <Button
            leftSection={<IconMessagePlus size={16} aria-hidden />}
            variant="default"
            onClick={() => select(null)}
          >
            New conversation
          </Button>
        }
      />
      <div className={classes.layout}>
        <Card padding={0} className={classes.sidebar} component="nav" aria-label="Conversations">
          <Group px="md" py="sm" justify="space-between">
            <Title order={2} size="h5">
              Conversations
            </Title>
          </Group>
          <ScrollArea className={classes.conversations} px="xs" pb="xs">
            {conversations.isPending ? (
              <Stack gap="xs" p="xs">
                <Skeleton height={36} />
                <Skeleton height={36} />
              </Stack>
            ) : conversations.error ? (
              <ProblemAlert
                error={conversations.error}
                onRetry={() => void conversations.refetch()}
              />
            ) : list.length === 0 ? (
              <Text size="sm" c="dimmed" p="sm">
                Your conversations appear here.
              </Text>
            ) : (
              <Stack gap={2}>
                {list.map((c) => (
                  <ConversationItem
                    key={c.id}
                    conversation={c}
                    active={c.id === conversationId}
                    onSelect={() => select(c.id)}
                    onRename={() => {
                      setNewTitle(c.title);
                      setRenaming(c);
                    }}
                    onDelete={() => setDeleting(c)}
                  />
                ))}
              </Stack>
            )}
          </ScrollArea>
        </Card>

        <Card padding={0} className={classes.thread}>
          <div className={classes.messages} aria-live="polite" aria-busy={streaming}>
            {showEmpty ? (
              <EmptyState
                icon={IconMessageChatbot}
                title="Ask about your documents"
                description="For example notice periods, fees, renewal dates, liability caps, or spend with a vendor. Answers say so when the documents you can see do not contain the answer."
                action={
                  <Group gap="xs" justify="center" maw={640}>
                    {suggestions.map((s) => (
                      <Chip key={s} checked={false} onChange={() => void send(s)} variant="outline">
                        {s}
                      </Chip>
                    ))}
                  </Group>
                }
              />
            ) : conversation.isPending && conversationId ? (
              <Stack gap="md">
                <Skeleton height={48} width="60%" ml="auto" />
                <Skeleton height={120} />
              </Stack>
            ) : conversation.error ? (
              <ProblemAlert
                error={conversation.error}
                onRetry={() => void conversation.refetch()}
              />
            ) : (
              <Stack gap="md">
                {messages.map((m) =>
                  m.role === 'user' ? (
                    <UserMessage key={m.id} message={m} />
                  ) : (
                    <AssistantMessage key={m.id} message={m} onOpen={setSource} />
                  ),
                )}
                {pending ? (
                  <>
                    <UserMessage
                      message={{
                        content: pending.question,
                        createdAt: pending.stored?.createdAt ?? new Date().toISOString(),
                      }}
                    />
                    <Paper
                      withBorder
                      p="md"
                      radius="md"
                      className={classes.assistant}
                      data-testid="streaming-answer"
                    >
                      <Group gap={6} mb="xs">
                        <IconRobot size={16} aria-hidden />
                        <Text size="xs" fw={600}>
                          LedgerLens
                        </Text>
                        <Loader size={12} aria-hidden />
                        <Text size="xs" c="dimmed" data-testid="chat-stage">
                          {STAGE_LABELS[pending.stage ?? ''] ?? 'Working'}
                        </Text>
                      </Group>
                      {pending.text ? (
                        <>
                          <Text
                            size="sm"
                            className={classes.answer}
                            component="div"
                            c={pending.stage === 'answering' ? 'dimmed' : undefined}
                          >
                            {pending.text.replace(/\[(S\d{1,2})\]/g, '')}
                            <span className={classes.cursor} aria-hidden />
                          </Text>
                          {pending.stage === 'answering' ? (
                            <Group gap={6} mt="xs" wrap="nowrap" data-testid="checking-sources">
                              <IconShieldSearch size={14} aria-hidden />
                              <Text size="xs" c="dimmed">
                                Checking sources. Each quote is checked against its page when the
                                answer is complete, and statements that cannot be verified are
                                labelled.
                              </Text>
                            </Group>
                          ) : null}
                        </>
                      ) : (
                        <Skeleton height={14} width="70%" />
                      )}
                    </Paper>
                  </>
                ) : null}
              </Stack>
            )}
            {error ? (
              <Box mt="md">
                {error instanceof ApiError ? (
                  <ProblemAlert error={error} />
                ) : (
                  <Alert color="red" variant="light" title="The answer was interrupted">
                    The connection was lost. Your question is back in the box below; send it again.
                  </Alert>
                )}
              </Box>
            ) : null}
            <div ref={bottom} />
          </div>
          <form
            className={classes.composer}
            onSubmit={(event) => {
              event.preventDefault();
              void send(draft);
            }}
            aria-label="Ask a question"
          >
            <Group gap="xs" wrap="nowrap" align="flex-end">
              <Textarea
                ref={input}
                style={{ flex: 1 }}
                autosize
                minRows={1}
                maxRows={6}
                value={draft}
                maxLength={MAX_CHARS}
                onChange={(e) => setDraft(e.currentTarget.value)}
                onKeyDown={onKeyDown}
                placeholder="Ask about notice periods, fees, renewal dates or spend"
                aria-label="Your question"
                description={
                  draft.length > MAX_CHARS - 200
                    ? `${MAX_CHARS - draft.length} characters left`
                    : undefined
                }
                disabled={streaming}
              />
              {streaming ? (
                <Tooltip label="Stop">
                  <ActionIcon
                    size="lg"
                    variant="default"
                    aria-label="Stop the answer"
                    onClick={() => controller.current?.abort()}
                  >
                    <IconPlayerStopFilled size={16} aria-hidden />
                  </ActionIcon>
                </Tooltip>
              ) : (
                <Tooltip label="Send (Enter)">
                  <ActionIcon
                    type="submit"
                    size="lg"
                    variant="filled"
                    aria-label="Send question"
                    disabled={!draft.trim()}
                  >
                    <IconSend size={16} aria-hidden />
                  </ActionIcon>
                </Tooltip>
              )}
            </Group>
            <VisuallyHidden>Press Enter to send and Shift and Enter for a new line.</VisuallyHidden>
          </form>
        </Card>
      </div>

      <SourceDrawer citation={source} onClose={() => setSource(null)} />

      <Modal
        opened={renaming !== null}
        onClose={() => setRenaming(null)}
        title="Rename conversation"
        closeButtonProps={{ 'aria-label': 'Close' }}
      >
        <form
          onSubmit={(event) => {
            event.preventDefault();
            if (!renaming || !newTitle.trim()) return;
            rename.mutate(
              { conversation: renaming, title: newTitle.trim() },
              { onSuccess: () => setRenaming(null) },
            );
          }}
        >
          <Stack gap="md">
            <TextInput
              label="Title"
              value={newTitle}
              onChange={(e) => setNewTitle(e.currentTarget.value)}
              maxLength={200}
              data-autofocus
              required
            />
            <Group justify="flex-end" gap="xs">
              <Button variant="default" onClick={() => setRenaming(null)}>
                Cancel
              </Button>
              <Button type="submit" loading={rename.isPending}>
                Save
              </Button>
            </Group>
          </Stack>
        </form>
      </Modal>
      <ConfirmDialog
        opened={deleting !== null}
        title="Delete conversation"
        confirmLabel="Delete"
        danger
        message={`${deleting ? `"${deleting.title}"` : 'This conversation'} will no longer appear in your list.`}
        onCancel={() => setDeleting(null)}
        onConfirm={() => {
          if (!deleting) return;
          const id = deleting.id;
          archive.mutate(id, {
            onSuccess: () => {
              setDeleting(null);
              if (id === conversationId) select(null);
            },
          });
        }}
        loading={archive.isPending}
      />
    </>
  );
}
