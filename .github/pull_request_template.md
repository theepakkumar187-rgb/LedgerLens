## What and why

<!-- One or two sentences. Link the task or feature id. -->

## How it was tested

- [ ] `make lint`
- [ ] `make test`
- [ ] `make eval` (if prompts, models, extraction, retrieval or matching changed)
- [ ] `make e2e` (if UI or API flows changed)

## Checklist

- [ ] Follows `docs/engineering/standards.md`; any deviation has an ADR
- [ ] New routes declare a permission and appear in the permission matrix test
- [ ] Data changes write audit rows in the same transaction
- [ ] Department filtering applied in SQL for new queries over documents, search, chat or exports
- [ ] `backend/openapi.json` regenerated (`make openapi`) and web client regenerated (`make gen-client`)
- [ ] Migrations are backward compatible with the previous release
- [ ] No secrets, document content or prompts in logs or git
- [ ] UI changes meet WCAG 2.1 AA (keyboard, labels, contrast) and pass axe
