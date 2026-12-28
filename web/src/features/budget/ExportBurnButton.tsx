import { Button } from '@mantine/core';
import { notifications } from '@mantine/notifications';
import { IconFileSpreadsheet } from '@tabler/icons-react';
import { useMutation } from '@tanstack/react-query';

import { api, unwrap } from '../../api/client';

/** Save a Blob as a file (the API needs the bearer token, so a plain link cannot be used). */
function saveBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function useExportBurn() {
  return useMutation({
    mutationFn: async ({
      fiscalYear,
      departmentId,
    }: {
      fiscalYear?: string;
      departmentId?: string | null;
    }) => {
      const blob = await unwrap(
        api.GET('/api/v1/budget-burn/monthly-export', {
          params: { query: { fiscalYear, departmentId: departmentId ?? undefined } },
          parseAs: 'blob',
        }),
      );
      const filename = `monthly-burn-${fiscalYear ?? 'current'}.csv`;
      saveBlob(blob as unknown as Blob, filename);
      return filename;
    },
    onSuccess: (filename) =>
      notifications.show({
        color: 'teal',
        title: 'Export ready',
        message: `${filename} is downloading. The export is recorded in the audit log.`,
      }),
  });
}

/** Monthly burn per budget line for the CFO, as CSV. Only departments you can see. */
export function ExportBurnButton({
  fiscalYear,
  departmentId,
}: {
  fiscalYear?: string;
  departmentId?: string | null;
}) {
  const exportBurn = useExportBurn();
  return (
    <Button
      size="xs"
      variant="default"
      leftSection={<IconFileSpreadsheet size={14} aria-hidden />}
      loading={exportBurn.isPending}
      onClick={() => exportBurn.mutate({ fiscalYear, departmentId })}
    >
      Export monthly burn (CSV)
    </Button>
  );
}
