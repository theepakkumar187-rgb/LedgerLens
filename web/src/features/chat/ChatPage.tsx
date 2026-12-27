import { ActionIcon, Card, Group, Stack, Textarea, Tooltip } from '@mantine/core';
import { IconMessageChatbot, IconSend } from '@tabler/icons-react';

import { EmptyState, PageHeader } from '../../components';

export function ChatPage() {
  return (
    <>
      <PageHeader
        title="Chat"
        description="Ask questions about your contracts and invoices. Every answer cites the pages it is based on."
      />
      <Card padding={0}>
        <Stack gap={0} mih={420} justify="space-between">
          <EmptyState
            icon={IconMessageChatbot}
            title="Start a conversation"
            description="Chat with page-cited sources arrives in Phase 5. Answers will only use documents your role and department can see."
          />
          <Group
            p="md"
            gap="xs"
            wrap="nowrap"
            style={{ borderTop: '1px solid var(--ll-border)' }}
            align="flex-end"
          >
            <Textarea
              style={{ flex: 1 }}
              autosize
              minRows={1}
              maxRows={4}
              placeholder="Ask about notice periods, rates or renewal dates"
              aria-label="Message"
              disabled
            />
            <Tooltip label="Available in Phase 5">
              <span>
                <ActionIcon
                  size="lg"
                  variant="filled"
                  color="brand"
                  aria-label="Send message"
                  disabled
                >
                  <IconSend size={16} aria-hidden />
                </ActionIcon>
              </span>
            </Tooltip>
          </Group>
        </Stack>
      </Card>
    </>
  );
}
