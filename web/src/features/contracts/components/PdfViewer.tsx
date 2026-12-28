import 'react-pdf/dist/Page/TextLayer.css';

import { ActionIcon, Group, Paper, Skeleton, Text, Tooltip, VisuallyHidden } from '@mantine/core';
import { useElementSize } from '@mantine/hooks';
import {
  IconChevronLeft,
  IconChevronRight,
  IconZoomIn,
  IconZoomOut,
  IconZoomReset,
} from '@tabler/icons-react';
import workerSrc from 'pdfjs-dist/build/pdf.worker.min.mjs?url';
import { useEffect, useMemo, useRef, useState } from 'react';
import { Document, Page, pdfjs } from 'react-pdf';

import type { SourceBox } from '../api';
import classes from './PdfViewer.module.css';

pdfjs.GlobalWorkerOptions.workerSrc = workerSrc;

export interface PdfHighlight {
  page: number;
  bbox: SourceBox;
  label: string;
}

export interface PdfViewerProps {
  data: Uint8Array;
  page: number;
  onPageChange: (page: number) => void;
  highlight?: PdfHighlight | null;
  title: string;
}

const ZOOM_STEPS = [0.75, 1, 1.25, 1.5, 2];

/**
 * PDF page viewer (react-pdf / pdf.js) with the source quote of the selected value highlighted
 * from its bounding box. Boxes are PDF points with a top-left origin, scaled to the rendered
 * width. The text layer stays selectable so quotes can be copied.
 */
export function PdfViewer({ data, page, onPageChange, highlight, title }: PdfViewerProps) {
  // pdf.js transfers the buffer to its worker, so give it a copy per document.
  const file = useMemo(() => ({ data: new Uint8Array(data) }), [data]);
  const [pageCount, setPageCount] = useState(0);
  const [zoomIndex, setZoomIndex] = useState(1);
  const [pageSize, setPageSize] = useState<{ width: number; height: number } | null>(null);
  const { ref: frameRef, width: frameWidth } = useElementSize();
  const highlightRef = useRef<HTMLDivElement>(null);
  const zoom = ZOOM_STEPS[zoomIndex] ?? 1;
  const renderWidth = Math.max(320, Math.floor((frameWidth || 640) - 32) * zoom);
  const showHighlight = highlight && highlight.page === page;
  const scale = renderWidth / (pageSize?.width ?? highlight?.bbox.pageWidth ?? renderWidth);

  useEffect(() => {
    if (showHighlight) {
      highlightRef.current?.scrollIntoView({ block: 'center', behavior: 'smooth' });
    }
  }, [showHighlight, highlight, scale]);

  const boxes = showHighlight
    ? highlight.bbox.lines && highlight.bbox.lines.length > 0
      ? highlight.bbox.lines
      : [highlight.bbox]
    : [];

  return (
    <section className={classes.viewer} aria-label={`Document viewer: ${title}`}>
      <Group className={classes.toolbar} justify="space-between" gap="xs" wrap="nowrap">
        <Group gap={4} wrap="nowrap">
          <Tooltip label="Previous page">
            <ActionIcon
              variant="default"
              aria-label="Previous page"
              disabled={page <= 1}
              onClick={() => onPageChange(page - 1)}
            >
              <IconChevronLeft size={16} aria-hidden />
            </ActionIcon>
          </Tooltip>
          <Text size="sm" aria-live="polite" data-testid="pdf-page-indicator" miw={96} ta="center">
            Page {page} of {pageCount || '...'}
          </Text>
          <Tooltip label="Next page">
            <ActionIcon
              variant="default"
              aria-label="Next page"
              disabled={pageCount === 0 || page >= pageCount}
              onClick={() => onPageChange(page + 1)}
            >
              <IconChevronRight size={16} aria-hidden />
            </ActionIcon>
          </Tooltip>
        </Group>
        <Group gap={4} wrap="nowrap">
          <Tooltip label="Zoom out">
            <ActionIcon
              variant="default"
              aria-label="Zoom out"
              disabled={zoomIndex === 0}
              onClick={() => setZoomIndex((z) => Math.max(0, z - 1))}
            >
              <IconZoomOut size={16} aria-hidden />
            </ActionIcon>
          </Tooltip>
          <Tooltip label="Fit to width">
            <ActionIcon variant="default" aria-label="Fit to width" onClick={() => setZoomIndex(1)}>
              <IconZoomReset size={16} aria-hidden />
            </ActionIcon>
          </Tooltip>
          <Tooltip label="Zoom in">
            <ActionIcon
              variant="default"
              aria-label="Zoom in"
              disabled={zoomIndex === ZOOM_STEPS.length - 1}
              onClick={() => setZoomIndex((z) => Math.min(ZOOM_STEPS.length - 1, z + 1))}
            >
              <IconZoomIn size={16} aria-hidden />
            </ActionIcon>
          </Tooltip>
        </Group>
      </Group>
      <div
        ref={frameRef}
        className={classes.frame}
        // A scrollable region must be keyboard focusable (axe scrollable-region-focusable).
        // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
        tabIndex={0}
        role="region"
        aria-label={`Page ${page}`}
      >
        <Document
          file={file}
          onLoadSuccess={(pdf) => {
            setPageCount(pdf.numPages);
            if (page > pdf.numPages) onPageChange(1);
          }}
          loading={
            <Skeleton height={720} radius="sm" role="status" aria-label="Loading document" />
          }
          error={
            <Text size="sm" c="dimmed" p="md" role="alert">
              The document could not be displayed. Reload the page to try again.
            </Text>
          }
        >
          <Paper className={classes.page} shadow="sm" radius={0} withBorder>
            <Page
              pageNumber={page}
              width={renderWidth}
              renderAnnotationLayer={false}
              onLoadSuccess={(p) =>
                setPageSize({ width: p.originalWidth, height: p.originalHeight })
              }
              loading={<Skeleton height={renderWidth * 1.41} radius={0} />}
            />
            {boxes.map((box, index) => (
              <div
                key={`${index}-${box.x0}-${box.top}`}
                ref={index === 0 ? highlightRef : undefined}
                className={classes.highlight}
                data-testid="pdf-highlight"
                aria-hidden
                style={{
                  left: box.x0 * scale - 2,
                  top: box.top * scale - 2,
                  width: (box.x1 - box.x0) * scale + 4,
                  height: (box.bottom - box.top) * scale + 4,
                }}
              />
            ))}
          </Paper>
        </Document>
        {showHighlight ? (
          <VisuallyHidden aria-live="polite">
            Source of {highlight.label} highlighted on page {highlight.page}
          </VisuallyHidden>
        ) : null}
      </div>
    </section>
  );
}
