import { Button, Card, Group, TextInput } from '@mantine/core';
import { IconSearch } from '@tabler/icons-react';
import { useEffect, useState, type FormEvent } from 'react';
import { useSearchParams } from 'react-router-dom';

import { EmptyState, PageHeader } from '../../components';

export function SearchPage() {
  const [params, setParams] = useSearchParams();
  const q = params.get('q') ?? '';
  const [value, setValue] = useState(q);
  useEffect(() => setValue(q), [q]);

  const submit = (event: FormEvent) => {
    event.preventDefault();
    const next = value.trim();
    setParams(next ? { q: next } : {});
  };

  return (
    <>
      <PageHeader
        title="Search"
        description="Find words and passages across every contract and invoice you are allowed to see."
      />
      <Card mb="md" padding="md">
        <form role="search" onSubmit={submit}>
          <Group gap="xs" wrap="nowrap">
            <TextInput
              style={{ flex: 1 }}
              value={value}
              onChange={(e) => setValue(e.currentTarget.value)}
              placeholder="For example: termination for convenience"
              aria-label="Search terms"
              leftSection={<IconSearch size={16} aria-hidden />}
            />
            <Button type="submit">Search</Button>
          </Group>
        </form>
      </Card>
      <Card>
        <EmptyState
          icon={IconSearch}
          title={q ? `No results for "${q}"` : 'Search your documents'}
          description="Hybrid keyword and semantic search with page-level results arrives in Phase 5. Results will only include documents your role and department can see."
        />
      </Card>
    </>
  );
}
