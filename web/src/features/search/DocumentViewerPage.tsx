import { Button, Group, Paper, Text } from '@mantine/core';
import { useQuery } from '@tanstack/react-query';
import { IconArrowLeft, IconFileText } from '@tabler/icons-react';
import { useEffect, useMemo, useState } from 'react';
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom';

import { useSession } from '../../app/auth/sessionContext';
import { PageHeader, PageSkeleton, ProblemAlert, StatusBadge } from '../../components';
import { documentKeys, useDocumentPdf } from '../contracts/api';
import { PdfViewer } from '../contracts/components/PdfViewer';
import { getDocument } from '../documents/api';
import { parseHighlight } from './api';

/** Any document at a page, with the passage highlighted (search results, chat sources). */
export function DocumentViewerPage() {
  const { documentId = '' } = useParams();
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const { can } = useSession();
  const document = useQuery({
    queryKey: documentKeys.detail(documentId),
    queryFn: ({ signal }) => getDocument(documentId, signal),
  });
  const pdf = useDocumentPdf(document.data ? documentId : undefined);
  const requested = Number(params.get('page') ?? '1');
  const [page, setPage] = useState(Number.isFinite(requested) && requested > 0 ? requested : 1);
  useEffect(() => {
    if (Number.isFinite(requested) && requested > 0) setPage(requested);
  }, [requested]);
  const highlightPage = Number.isFinite(requested) && requested > 0 ? requested : 1;
  const box = useMemo(() => parseHighlight(params.get('hl')), [params]);

  if (document.isPending) return <PageSkeleton />;
  if (document.error) {
    return (
      <>
        <PageHeader title="Document" />
        <ProblemAlert error={document.error} onRetry={() => void document.refetch()} />
      </>
    );
  }
  const d = document.data;
  return (
    <>
      <PageHeader
        title={d.classification?.title ?? d.filename}
        badge={<StatusBadge status={d.status} />}
        description={`${d.filename} · ${d.departmentName}${d.pageCount ? ` · ${d.pageCount} pages` : ''}`}
        actions={
          <Group gap="xs">
            <Button
              variant="default"
              leftSection={<IconArrowLeft size={16} aria-hidden />}
              onClick={() => navigate(-1)}
            >
              Back
            </Button>
            {d.contractId && can('contracts:read') ? (
              <Button
                component={Link}
                to={`/contracts/${d.contractId}?page=${page}`}
                leftSection={<IconFileText size={16} aria-hidden />}
              >
                Open contract
              </Button>
            ) : null}
          </Group>
        }
      />
      {pdf.data ? (
        <PdfViewer
          data={pdf.data}
          page={page}
          onPageChange={setPage}
          highlight={box ? { page: highlightPage, bbox: box, label: 'the passage' } : null}
          title={d.filename}
        />
      ) : pdf.error ? (
        <ProblemAlert error={pdf.error} onRetry={() => void pdf.refetch()} />
      ) : (
        <Paper withBorder h={560} radius="md" aria-busy aria-label="Loading document">
          <Text size="sm" c="dimmed" p="md">
            Loading the document
          </Text>
        </Paper>
      )}
    </>
  );
}
