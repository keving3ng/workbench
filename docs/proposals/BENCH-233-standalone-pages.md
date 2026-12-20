# Proposal: standalone pages with direct URLs for tickets, documents and milestones (BENCH-233)

Status: draft for human review. Approval does not authorize implementation;
each accepted part needs its own `planned` ticket (listed at the end).

## Executive summary

- Today every record opens as a modal on top of a list. A direct link such as
  `/?view=documents&project=workbench#DOC-1A2B3C` loads the documents list and
  then pops the document over it. Kevin does not want that.
- **Recommendation (option A):** tickets, documents (including project
  memories) and milestones get their own full page inside the normal app
  shell, at a path URL:
  - `/tasks/BENCH-233`
  - `/documents/DOC-1A2B3C` (and `/documents/DOC-1A2B3C?revision=2`)
  - `/milestones/BENCH-M1`
- Old hash links keep working: the app rewrites them to the new path on load,
  so links already sent in Telegram, Bullpen results and documents do not break.
- Artifacts, schedules, projects, review-queue items and audit events do **not**
  get standalone pages now (reasons below).
- Create/edit forms, search and sign-in stay as dialogs. Only *viewing* a
  record moves to a page.

## Key decision summary

| Decision | Recommendation |
| --- | --- |
| Which record types | Tickets, documents (incl. memories), milestones. |
| URL shape | Path with a plural type prefix: `/tasks/{id}`, `/documents/{id}`, `/milestones/{id}`. Document revision stays a `revision` query parameter. |
| Why a type prefix | The id alone is ambiguous to the server (`BENCH-M1` vs `BENCH-1`), and a prefix never collides with existing paths such as `/okr` or `/boardroom/asks`. |
| Page or modal | Full page in the app shell (sidebar stays, breadcrumb back to the list). No modal on any viewport. |
| Clicking a row in a list | Navigates to the page (`pushState`); Back returns to the list with filters and scroll position as before (BENCH-162 behaviour kept). |
| Old links (`/#BENCH-233`, `/?view=documents#DOC-…`, `/#BENCH-M1`) | Still open the record: on load the app `replaceState`s to the new path. No server redirect is needed because the fragment never reaches the server. |
| Server change | `GET /tasks/{id}`, `/documents/{id}`, `/milestones/{id}` return the same `index.html` shell as `/`. No new API, no data in the shell, auth unchanged: data still comes from `/api/...` behind the same login. |
| Not signed in | Same as `/` today: the sign-in dialog shows, then the page loads. |
| Unknown id | The page shows "Not found" with a link back to the list (the API already returns 404). |

### Options compared

Recommended option first. Rough mockups, desktop and phone.

**A. Path URL, full page (recommended).** Clean, shareable URL that names the
record; one page per record on every screen size.

![Option A, ticket, desktop](BENCH-233-standalone-pages/a-task-desktop.png)
![Option A, ticket, phone](BENCH-233-standalone-pages/a-task-phone.png)
![Option A, document, desktop](BENCH-233-standalone-pages/a-doc-desktop.png)
![Option A, document, phone](BENCH-233-standalone-pages/a-doc-phone.png)

**B. Keep hash URLs, render a full page instead of a modal.** No server
change, but the URL still carries a view parameter and a fragment
(`/?view=task#BENCH-233`), and link previews and access logs never see the id.
Same page layout as A.

![Option B, ticket, desktop](BENCH-233-standalone-pages/b-task-desktop.png)
![Option B, ticket, phone](BENCH-233-standalone-pages/b-task-phone.png)

**C. Today: modal over the list.** Shown for comparison; this is what the
ticket asks to remove. On a phone the modal fills the screen anyway, and the
list loaded behind it is wasted work for a direct link.

![Today, document modal, desktop](BENCH-233-standalone-pages/c-doc-desktop.png)
![Today, document modal, phone](BENCH-233-standalone-pages/c-doc-phone.png)

## Supporting detail

### Which record types, and why

| Record | Standalone page? | Reason |
| --- | --- | --- |
| Ticket (task) | Yes | Most linked record (Telegram, Bullpen, audit log, dashboard, blocker chips). Detail is long: description, acceptance, activity, documents, pictures. |
| Document / memory | Yes | Long Markdown with revisions and review history; the ticket's example. Memories are documents with `kind=memory` and use the same page. |
| Milestone | Yes | Has its own id and progress view; currently a drawer. Same routing work as tickets. |
| Artifact | No | A file. `GET /api/artifacts/{id}/view` already is its direct URL; it is shown inside its ticket or document. |
| Schedule | No (for now) | Opened only to edit, through a form. Revisit if schedules gain history worth linking. |
| Project | No | Already a list URL (`?project=workbench`). |
| Review-queue item | No | The queue is a workflow over tickets and documents; its cards link to the ticket or document page. |
| Audit event | No | A row in the audit log; links point at the ticket it belongs to. |

### How it works today (code facts)

- `workbench/server.py` serves static files from an exact-path map
  (`STATIC_FILES`); `/` is `index.html`. Any other non-API path is a 404, so
  `/tasks/BENCH-233` does not load today.
- `workbench/static/navigation.js` keeps the open record in the URL fragment
  (`parse` reads `resource` from the hash, `build` writes it back).
- `app.js` `openRouteResource` picks `openDocument`, `openMilestone` or
  `openTask` by id shape, and each opens a `<dialog>`
  (`#task-dialog`, `#document-dialog`, `#milestone-dialog` drawer).
- Hash links are built in `audit.js`, `dashboard.js`, `blockedsections.js` and
  `blockers.js`; Bullpen and Telegram links outside this repo use the same
  hash form.

### What the implementation must keep

- Auth and claim gating unchanged. The shell routes serve only the static
  `index.html`; every record read stays behind the existing `/api/...` auth
  and origin checks. No claim token or other secret appears in the page URL.
- Back/forward and scroll restoration from list → record → Back.
- Document `revision` deep links (`?revision=2`).
- The human-only review controls on documents. Moving the document to a page
  changes no review rule: agents still cannot approve, and approval still
  launches nothing.

### Follow-up implementation tickets (to be filed by a human)

1. **Shell routes and URL parsing.** Serve `index.html` for
   `GET /tasks/{id}`, `/documents/{id}`, `/milestones/{id}`; teach
   `navigation.js` `parse`/`build` the path form and rewrite old hash links
   with `replaceState`. Tests: HTTP route returns the shell (and an `/api`
   path under it still 404s/authorizes as before); node test for
   `parse`/`build` round-trip and old-hash rewrite.
2. **Ticket page.** Render task detail into the main area instead of
   `#task-dialog`; row clicks navigate; Back keeps scroll.
3. **Document page.** Same for documents and memories, including revision
   switching and the review panel.
4. **Milestone page.** Same for milestones (replaces the drawer).
5. **Link builders.** Switch `audit.js`, `dashboard.js`, `blockedsections.js`,
   `blockers.js` and any Bullpen/Telegram link templates to the path form.
   Old hash links still work through step 1, so this can land last.

Each step shows before and after screenshots at desktop and phone width.
