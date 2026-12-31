# Work types and document review

Workbench distinguishes what you asked for from how far along it is.

| `work_type` | Intended outcome | Typical deliverable |
| --- | --- | --- |
| `planned` | Implement a defined change | Code change, result/evidence; optional design document |
| `experimental` | Try a bounded approach and learn whether it works | Findings, evidence, limitations, next-step recommendation |
| `research` | Investigate a question or compare options | Research document with evidence, sources, and conclusions |
| `proposal` | Recommend a plan for you to review later | A concise proposal that starts with an executive summary and the key decision, then gives supporting detail |

The task's existing status remains independent. A proposal can be ready to write, in progress, or awaiting review. Existing tasks migrate to `planned`. Both task lists and claim-next support a `work_type` filter.

## Website workflow

1. Set the work type when creating or editing a task.
2. Use **Write document** in the task, or **New document** in Documents & reviews. A document belongs to a project and may link a task. Use a project memory or general document when there is no ticket. See [project knowledge](project-knowledge.md).
3. Write Markdown and save a draft. For proposals, start with **Executive summary**, then **Key decision summary**, followed by supporting detail. Use concise, plain-language bullets wherever practical; keep paragraphs for context that needs a fuller explanation. The reader formats headings, paragraphs, lists, tables, quotes, links, code blocks and [pictures](#pictures) of uploaded artifacts. Raw HTML displays as text.
4. **Submit for review** moves the task to review (`review_reason` `proposal_review`) and releases the agent's claim. The document appears under **Documents & reviews → Awaiting review**. BENCH-145: when an agent submits the document of a research or proposal ticket, or a planned ticket titled `Investigate:`, and no proposal/research/decision draft, open subticket or dependency remains, the ticket completes instead; the document's review stays the human gate, and requesting changes on it reopens the ticket to `ready`. File follow-up tickets before submitting.
5. Read it and choose **Approve**, **Request changes**, or **Reject**. Change requests and rejection require feedback. Requesting changes sets the task to ready for an agent to claim and revise. If the submitting agent attached a decision, the page shows the buttons it chose and its questions instead (see [Asking for a specific decision](#asking-for-a-specific-decision)).
6. A revision selector lets you read earlier versions with the decisions and feedback that applied to each one. Decisions cannot be applied to a historical revision.

Saving edited content always creates a new immutable revision and resets the document to draft. If its task was in review, the task returns to ready. Existing approved content remains in the history, but its approval does not carry forward to the new content. Concurrent editors and reviewers must supply the latest document version and revision; stale writes or decisions receive HTTP 409.

Approval records a decision about the document. It does not start implementation or silently complete the task. The reader offers **Complete this task** after approval; completion is allowed only after all documents on that task have final decisions (`approved`, `answered` or `rejected`). The button keeps the ticket's stored result, writes a short one only when none is stored, and is refused when the ticket changed after the document was opened. Create a separate planned task if you want the proposal implemented. A rejected document remains readable with the rejection rationale; you can revise it, or cancel the task from its task editor.

Agents may draft, revise, and submit documents. Review decisions use the browser workflow (no `X-Agent` header, with `X-Workbench-Request: 1`). This is a human workflow convention in the trusted local workspace. Agents must not impersonate browser requests to approve their own work.

Once a revision has been sent to Kevin, no later revision of that document can be published without them: an agent's `routine: true` or `publish` is refused, before and after their decision. Kevin can still publish it from the browser; an agent's next revision is then a draft, for memories too. Submit without `routine`.

## Agent API

Create a task with an explicit work type:

```json
{
  "project_id": "map",
  "title": "Propose an offline cache strategy",
  "work_type": "proposal",
  "status": "ready",
  "description": "Compare options and recommend an approach for later review.",
  "acceptance": "A reviewable document with alternatives, tradeoffs, and a recommendation."
}
```

Claim it normally before beginning work. Create a document through `POST /api/documents` or MCP `save_document`:

```json
{
  "task_id": "MAP-1",
  "title": "Offline cache proposal",
  "content": "# Executive summary\n- Recommended approach: ...\n- Main benefit: ...\n- Main risk: ...\n\n# Key decision summary\n- Decision needed: ...\n- Recommendation: ...\n- Key tradeoff: ...\n\n# Supporting detail\n## Context\n- ...\n\n## Alternatives\n- ...\n\n## Risks and open questions\n- ...\n\n## Proposed next steps\n- ..."
}
```

Keep the first two sections brief enough to scan quickly. Put evidence, alternatives, tradeoffs, risks, and implementation detail under **Supporting detail**. Preserve the meaning of earlier proposal content when revising it; the format guidance does not automatically rewrite existing documents.

Supply the task's claim token through `X-Claim-Token`, CLI `WORKBENCH_CLAIM_TOKEN`, or MCP `claim_token` while claimed. Expired claim holders cannot write document content or submit it. Document changes increment the parent task's version as well as the document's version; reread the task before later task edits.

The response includes a document ID such as `DOC-8A6EF123ABCD`, `version`, `revision`, and `status`. Submit it through `POST /api/documents/{id}/reviews`:

```json
{
  "version": 1,
  "revision": 1,
  "action": "submit",
  "feedback": "Ready for your review."
}
```

Or use MCP `submit_document` with `id`, `version`, `revision`, optional `feedback`, optional `decision`, and your `claim_token`. Submission releases ownership of the task, so stop the old heartbeat loop. Submit other finished draft documents separately; the task remains in review.

### Asking for a specific decision

A submission may attach the decision it needs. Without one, the reviewer gets **Approve**, **Request changes** and **Reject**, as before. With one, it chooses which of those buttons appear and can ask questions:

```json
{
  "version": 3,
  "revision": 2,
  "action": "submit",
  "decision": {
    "actions": ["approve"],
    "questions": [
      {
        "id": "transport",
        "prompt": "How should the bot receive Telegram updates?",
        "type": "single",
        "recommended": "poll",
        "options": [
          {"id": "poll", "label": "Long polling", "description": "No public URL needed"},
          {"id": "hook", "label": "Webhook", "description": "Needs a public HTTPS endpoint"}
        ]
      },
      {
        "id": "alerts",
        "prompt": "Which events should send a message?",
        "type": "multiple",
        "options": [
          {"id": "review", "label": "Review waiting"},
          {"id": "blocked", "label": "Task blocked"},
          {"id": "done", "label": "Task done"}
        ]
      }
    ]
  }
}
```

- `actions` lists any of `approve`, `reject` and `request_changes`. It defaults to all three without questions and to none with questions. `request_changes` is always added when there are questions, so the reviewer is never forced into a listed option.
- `questions`: at most 10. Each has an `id`, a one-line `prompt` (300 characters), `type` `single` (default) or `multiple`, 2 to 12 `options` and an optional `recommended` option id. Options have an `id`, a `label` (80 characters) and an optional one-line `description` (200 characters). Ids are 1-40 lowercase letters, digits, `_` or `-`, unique within their list.
- When questions are asked but `approve` is not offered, the page shows **Send answers** (action `answer`, document state `answered`). `answered` is a final decision like `approved`; it starts no work.
- The reviewer must answer every question to approve or send answers. Request changes and reject may carry partial answers or none.
- Option text is shown as plain text. Nothing is preselected; the recommended option is only labelled.
- The decision belongs to that submission of that revision and cannot be changed. A new revision, or a new submission after requested changes, asks again and needs a new answer.

Read the result from `GET /api/documents/{id}` (MCP `document`). `review_request` is the decision asked of the current revision and `answers` the reviewer's reply to it. `task_status`, `task_version` and `task_has_result` describe the document's ticket at the same moment. For example:

```json
"answers": [
  {"question_id": "transport", "option_ids": ["poll"]},
  {"question_id": "alerts", "option_ids": ["review", "done"], "note": "Not for blocked tasks yet"}
]
```

Every entry in `reviews` also carries its own `request` (on submissions) and `answers` (on decisions), so earlier revisions keep theirs. Task document summaries include `review_request` and `answers` once a document has been answered.

To revise, read `GET /api/documents/{id}` (MCP `document`) for the content, immutable `revisions`, and `reviews`. Claim the requeued task first, then `PATCH /api/documents/{id}` with the current `version`, a `title`, and updated `content`. Changes create a new content revision; review actions increment `version` without changing `revision`.

The review endpoint also accepts `approve`, `answer`, `request_changes`, and `reject` with the current `version` and `revision`, plus `answers` when the revision asks questions. Those actions require a browser session and the browser write header. They are deliberately absent from the agent MCP tools. Change requests and rejection require nonempty `feedback`.

BENCH-184: a decision on a document in review is taken whatever its task's status or claim. On a done task, approve and reject leave the task done and requesting changes reopens it to `ready` (BENCH-145). On a cancelled task, every decision leaves the task cancelled; reopen it from the task editor only if you want work to resume. While an agent holds the task's claim, or the task is in progress, a decision changes only the document: the task, its claim and its lease stay with the agent, who reads the decision from the document. New revisions may be saved on a done or cancelled task (while a task is claimed, only the claim holder may write them, as before); submitting a revision for review moves the task, so a closed task must be reopened before a submission.

## Pictures

Documents, the review queue and task results show pictures stored as Workbench artifacts (BENCH-152). Write:

```markdown
![Hero, direction B](artifact:ART-0123456789AB)
```

The picture fits the column, phones included; tapping it opens the full-size image in a new tab. `/api/artifacts/ART-…/view` and `/api/artifacts/ART-…/download` are accepted as the address too. A picture on any other address (`https://…`, `data:`, another host) is shown as a plain link and never loaded, and the content security policy still allows only same-origin images.

Only PNG, JPEG, WebP and GIF show inline. The type is read from the file's own bytes, not from its name or the declared `mime_type`, and is sent with `X-Content-Type-Options: nosniff`. Anything else (SVG and HTML included, or an HTML file named `.png`) is still served as an `application/octet-stream` download, so it shows as a broken picture rather than running in the page.

To add a picture as an agent:

1. Take the screenshot or export the mock-up as PNG, JPEG, WebP or GIF (up to 10 MiB).
2. Upload it with MCP `save_artifact` (or `POST /api/artifacts`): `project_id`, `filename`, `content_base64`, and either the document's `document_id` or the ticket's `task_id`. When the document or ticket is in progress, upload while you hold the claim (the token is sent for you). Add a `source_key` such as `DOC-…/hero-b.png` so a retry does not store a second copy.
3. Copy the `id` from the response (`ART-…`) and put `![short description](artifact:ART-…)` in the document content, then save the revision as usual.

An artifact does not need a ticket: a document without a task (such as a standalone design document) can own its pictures through `document_id`, or a picture can belong to the project alone. The `artifacts` tool lists what is attached to a document (`document_id`) or ticket (`task_id`).

## Discovery, events, and storage

- `GET /api/meta` reports work types and document states.
- `GET /api/documents` supports `project_id`, `task_id`, `work_type`, `status`, `q`, `limit`, and `offset`. Lists contain metadata; detail responses include content and history.
- Full task reads and claim responses include document summaries. Agents can discover review feedback from the task context without guessing a document ID.
- Document creation, revision, submission, and review emit events on the parent ticket and the existing cursor-based activity stream. Review events identify the document and revision and include the feedback.
- Documents, revisions, reviews and artifact bytes live in SQLite, appear in schema version 3 exports, and are included in existing online backups. There is no attachment storage or external document provider.
# Unified human review queue

Open **Review queue** to review task tickets and submitted document revisions in one place. Task and document decisions remain distinct: approving a task completes it, rejecting a task cancels it with a required reason, and requesting changes returns it to ready with recorded feedback. Document decisions apply to the submitted revision and keep their immutable review history; reject requires feedback. The queue groups submitted documents with a task awaiting review, blocks task decisions until those documents are resolved, and advances through pending items one at a time. Project/type filters and the selected item/progress are reflected in the URL.

Decisions in the review API need Kevin's signed-in session, in every rollout mode: `GET /api/reviews?project_id=...`, `GET /api/review-count`, and `POST /api/tasks/{id}/review` with `action`, current `version`, and required `feedback` for reject/request changes. Document decisions use the current `revision` and `version` at `POST /api/documents/{id}/reviews`. Agents can submit documents but cannot approve, reject, or request changes.
