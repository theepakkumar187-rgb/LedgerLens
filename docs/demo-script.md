# LedgerLens demo script

About 20 minutes. Start from a seeded database (`make up && make migrate && make seed && make dev`,
see the README) and open the web app URL that `make dev` printed. All data is synthetic. Without
an API key the model answers are replayed recordings; every step below works that way.

The same flow runs automatically in `web/e2e/demo.spec.ts` (part of `make e2e`).

## 1. Sign in and the dashboard (Admin)

1. **Sign in with single sign-on**, pick **admin** (Avery Admin).
2. The dashboard shows renewals due, contracts by vendor, budget burn per department, value at
   risk and work waiting (review queue, exceptions). Each card links to its list; every chart
   has a **Table** view.

## 2. Upload a contract

1. **Contracts > Upload documents**. Drop `samples/out/contracts/C10-sentinel-endpoint-security.pdf`
   with department **IT**: it was already loaded by the seed, so LedgerLens refuses the duplicate
   and offers **Open existing**.
2. Choose department **Operations** and drop the same file again. The status moves from Queued
   to Done while the worker scans, reads the layout, classifies and extracts it.
3. **Open contract**.

## 3. Fields with quotes, and an edit

1. Each key term shows its value, page, confidence and source. Press **Show source** on
   **Notice period (days)**: the PDF jumps to the page and highlights the quote.
2. Press **Edit** on the notice period, change it, give a reason and **Save**. The field shows
   **Edited**; the **History** tab shows the old and new value, who changed it and why.
3. **Review queue** lists values that failed verification (for example the Corelink end date)
   with the model's proposal; open one and **Confirm value**.

## 4. Renewal alerts

1. **Alerts > Run check now**. The daily check (also scheduled) creates each renewal and notice
   alert once; emails are written to `.local/mail` (or Mailpit with Docker).
2. **Alerts > Rules** (or **Admin > Notification rules**) shows who is told, when and how.

## 5. Budget import

1. Sign in as **finance** (user menu > Sign out first), open **Budget > Import budget** and drop
   `samples/out/budget/budget-fy2027.xlsx`.
2. The wizard shows the merged title, the hidden row and the notes sheet; **Next: map columns**
   (the saved template fills the mapping), **Next: preview** (the duplicate row is flagged), then
   **Commit 30 lines as a new version**. **Versions** compares it with the previous version.
3. **Export monthly burn (CSV)** on the Budget page downloads one row per line and month; the
   export is recorded in the audit log.

## 6. Allocate an invoice by resolving an exception

1. **Exceptions** lists invoices that did not post automatically, with the reason (no project
   code, vendor not confirmed, over budget, needs review).
2. Pick an invoice with **No project code**, press **Review**: the drawer shows the ranked budget
   lines with remaining budget. Close it and press **Confirm** on the row. An over-budget line
   asks for a reason.
3. **Invoices** now shows it as **Posted**; the invoice page highlights the invoice number and
   total on the PDF.

## 7. Search and chat

1. Press <kbd>Cmd</kbd>/<kbd>Ctrl</kbd>+<kbd>K</kbd>, type `failed parts`, Enter. The result opens
   the Atlas maintenance agreement at the page with the passage marked.
2. **Chat**: ask "How fast does the contractor replace failed parts?". The answer streams with a
   citation; click it to open the PDF page with the quote highlighted.
3. Sign in as **viewer.it** and ask "What is the annual rent of the Harbourside office lease?":
   the lease belongs to Operations, so the answer never shows its rent or quotes it.

## 8. Administration (Admin)

1. **Admin > Connectors**: press **Sync now** on **PPM projects** (project codes appear below)
   and on **SharePoint: IT Contracts library** (the files are already in the library, so the
   items show as "Already in library"; **Details** lists runs and items, including token
   refreshes and the deleted file).
2. **Users and roles**: open a user, add a local override with a reason, then revoke it.
3. **Jobs**: every background job with attempts; dead-lettered jobs have a **Retry** button.
4. **Audit log**: filter the action `contract.field_updated` to see the edit from step 3, or
   `user_role.granted` for the override. **Access log** shows who opened which document.
5. **LLM usage**: calls, tokens and spend per prompt against the daily cap.
6. **Retention**: contracts are kept ten years and invoices seven; **Run retention now**
   archives (never deletes) anything older, with an audit row per document.

## 9. Access per role

Sign in as **viewer.ops**: the menu has only Dashboard, Contracts, Vendors, Search and Chat, and
only Operations documents appear anywhere. Opening `/admin` shows the no-access page.
