import type { Contract, ContractField, ReviewItem } from '../features/contracts/api';

export const CONTRACT_ID = '01900000-0000-7000-8000-00000000c001';
export const DOCUMENT_ID = '01900000-0000-7000-8000-00000000d001';

export function makeContract(overrides: Partial<Contract> = {}): Contract {
  return {
    id: CONTRACT_ID,
    documentId: DOCUMENT_ID,
    departmentId: '01890000-0000-7000-8000-0000000000aa',
    departmentCode: 'IT',
    departmentName: 'IT',
    filename: 'C01-brightwave-crm-subscription.pdf',
    pageCount: 4,
    familyId: '01900000-0000-7000-8000-00000000f001',
    versionNo: 1,
    versionCount: 1,
    isHead: true,
    status: 'in_review',
    termStatus: 'expiring',
    title: 'Cloud CRM Subscription Agreement',
    contractNumber: 'BW-MSA-2024-001',
    contractType: 'saas',
    documentKind: 'agreement',
    vendorName: 'Brightwave Software Ltd',
    customerName: 'Northwind Holdings Ltd',
    effectiveDate: '2024-03-01',
    endDate: '2027-02-28',
    renewalDate: '2027-02-28',
    noticeDeadline: '2026-11-30',
    autoRenew: true,
    renewalTermMonths: 12,
    noticePeriodDays: 90,
    annualValue: { amount: '48000.0000', currency: 'EUR' },
    paymentTermsDays: 30,
    governingLaw: 'England and Wales',
    minConfidence: 0.8,
    reviewCount: 1,
    modelId: 'claude-sonnet-4-5-20250929',
    promptVersion: 'extract_contract.v1',
    extractionSchemaVersion: 'contract.v1',
    createdAt: '2026-12-28T10:00:00Z',
    updatedAt: '2026-12-28T10:00:00Z',
    ...overrides,
  };
}

let counter = 0;

export function makeField(
  overrides: Partial<ContractField> & Pick<ContractField, 'name'>,
): ContractField {
  counter += 1;
  return {
    id: `01900000-0000-7000-8000-${String(counter).padStart(12, '0')}`,
    contractId: CONTRACT_ID,
    label: overrides.name,
    valueType: 'text',
    key: false,
    value: null,
    page: null,
    quote: null,
    bbox: null,
    confidence: 0,
    confidenceFactors: {},
    modelId: 'claude-sonnet-4-5-20250929',
    promptVersion: 'extract_contract.v1',
    inputHash: 'abc',
    source: 'ai',
    status: 'not_found',
    reviewReasons: [],
    proposedValue: null,
    proposedPage: null,
    proposedQuote: null,
    inherited: null,
    updatedAt: '2026-12-28T10:00:00Z',
    etag: `"etag-${counter}.1"`,
    ...overrides,
  };
}

const BOX = {
  x0: 72,
  top: 200,
  x1: 300,
  bottom: 212,
  lines: [{ x0: 72, top: 200, x1: 300, bottom: 212 }],
  pageWidth: 595,
  pageHeight: 842,
};

export function sampleFields(): ContractField[] {
  return [
    makeField({
      name: 'vendor_name',
      label: 'Vendor',
      value: 'Brightwave Software Ltd',
      page: 1,
      quote: 'Brightwave Software Ltd (the "Supplier")',
      bbox: BOX,
      confidence: 1,
      status: 'verified',
    }),
    makeField({
      name: 'end_date',
      label: 'End date',
      valueType: 'date',
      key: true,
      value: '2027-02-27',
      page: 2,
      quote: 'ends on 28 February 2027',
      bbox: BOX,
      confidence: 0.8,
      status: 'needs_review',
      reviewReasons: ['second_reading_disagrees'],
    }),
    makeField({
      name: 'notice_period_days',
      label: 'Notice period (days)',
      valueType: 'integer',
      key: true,
      value: 90,
      page: 2,
      quote: 'at least ninety (90) days before the end of the then-current term',
      bbox: BOX,
      confidence: 1,
      status: 'verified',
    }),
    makeField({
      name: 'governing_law',
      label: 'Governing law',
      status: 'needs_review',
      reviewReasons: ['quote_not_found'],
      proposedValue: 'Germany',
      proposedQuote: 'governed by German law',
    }),
  ];
}

export function makeReviewItem(field: ContractField): ReviewItem {
  return {
    field,
    contractId: CONTRACT_ID,
    contractTitle: 'Cloud CRM Subscription Agreement',
    vendorName: 'Brightwave Software Ltd',
    versionNo: 1,
    documentId: DOCUMENT_ID,
    departmentId: '01890000-0000-7000-8000-0000000000aa',
    departmentName: 'IT',
    filename: 'C01-brightwave-crm-subscription.pdf',
    createdAt: '2026-12-28T10:00:00Z',
  };
}

/** Array element that must exist (keeps tests free of non-null assertions). */
export function at<T>(items: T[], index: number): T {
  const item = items[index];
  if (item === undefined) throw new Error(`no item at ${index}`);
  return item;
}
