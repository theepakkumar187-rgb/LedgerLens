// Document upload and job progress over the generated client. Uploads return 202 with a job;
// progress streams from /api/v1/jobs/{id}/events (fetch-based SSE, since EventSource cannot
// send the Authorization header).

import { api, unwrap } from '../../api/client';
import type { components } from '../../api/generated/schema';
import { readSseStream } from '../../api/sse';

export type UploadAccepted = components['schemas']['UploadAccepted'];
export type DocumentDetail = components['schemas']['DocumentDetail'];
export type Job = components['schemas']['JobOut'];

export const ACCEPTED_TYPES = {
  'application/pdf': ['.pdf'],
  'image/png': ['.png'],
  'image/jpeg': ['.jpg', '.jpeg'],
  'image/tiff': ['.tif', '.tiff'],
  'application/vnd.openxmlformats-officedocument.wordprocessingml.document': ['.docx'],
  'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet': ['.xlsx'],
};
export const MAX_UPLOAD_BYTES = 50 * 1024 * 1024;

export async function uploadDocument(file: File, departmentId: string): Promise<UploadAccepted> {
  const form = new FormData();
  form.append('file', file, file.name);
  form.append('departmentId', departmentId);
  return unwrap(
    api.POST('/api/v1/documents', {
      // The generated type describes the multipart fields; the body is sent as FormData.
      body: { file: file.name, departmentId },
      bodySerializer: () => form,
    }),
  );
}

export function getDocument(documentId: string, signal?: AbortSignal): Promise<DocumentDetail> {
  return unwrap(
    api.GET('/api/v1/documents/{document_id}', {
      params: { path: { document_id: documentId } },
      signal,
    }),
  );
}

/** Stream job updates until the job ends (or the signal aborts). */
export async function watchJob(
  jobId: string,
  onUpdate: (job: Job) => void,
  signal: AbortSignal,
): Promise<void> {
  const { data, response } = await api.GET('/api/v1/jobs/{job_id}/events', {
    params: { path: { job_id: jobId } },
    parseAs: 'stream',
    signal,
  });
  if (!response.ok) throw new Error(`job stream failed with ${response.status}`);
  await readSseStream(data as ReadableStream<Uint8Array> | null, (event) => {
    if (event.event === 'job') onUpdate(JSON.parse(event.data) as Job);
  });
}

/** Human label of a pipeline step for progress text. */
export const STEP_LABELS: Record<string, string> = {
  scan: 'Scanning for viruses',
  normalise: 'Preparing the file',
  layout: 'Reading text and layout',
  dedupe: 'Checking for duplicates',
  sections: 'Finding sections',
  classify: 'Classifying the document',
  extract: 'Extracting key terms',
  verify: 'Verifying every quote',
  link: 'Linking to the contract family',
  persist: 'Saving the contract',
  split: 'Looking for separate agreements',
  index: 'Indexing for search',
  'Indexing for search': 'Indexing for search',
  extract_invoice: 'Extracting invoice details',
  check_invoice: 'Checking the invoice',
  persist_invoice: 'Saving the invoice',
  rank_allocation: 'Ranking budget lines',
  allocate: 'Allocating to the budget',
  done: 'Finishing',
};

export const STATUS_REASON_LABELS: Record<string, string> = {
  contract_extracted: 'Contract extracted',
  split_into_agreements:
    'This file holds several agreements. Each one was split out and is processed on its own.',
  cost_approval_required: 'Waiting for an Admin to approve the estimated model cost.',
  classified_invoice:
    'Classified as an invoice. Invoice processing arrives with the invoices module.',
  classified_purchase_order: 'Classified as a purchase order.',
  classified_other: 'Not a contract or invoice.',
  ocr_unavailable: 'No text layer, and OCR is not installed. A person needs to review it.',
  no_text: 'No readable text was found.',
  conversion_unavailable: 'Office files need LibreOffice on the server to be converted.',
  infected: 'The virus scanner rejected this file.',
  encrypted: 'The PDF is password protected.',
  unreadable: 'The file could not be read.',
  too_many_pages: 'The document has too many pages.',
  'ai.recording_missing':
    'Recorded mode has no AI model, and only the bundled sample documents have recorded responses. To read your own documents, set MODEL_PROVIDER=auto and ANTHROPIC_API_KEY in .env and restart.',
  'ai.provider_not_configured': 'The AI provider is not configured.',
};
