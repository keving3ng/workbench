# Project knowledge, memories, and artifacts

Workbench supports documents directly on a project, with an optional task link. No dummy ticket is required.

| Item | Storage and behavior |
| --- | --- |
| General document | Versioned Markdown/text with title, project, optional task and source provenance |
| Project memory | The same document model with `kind=memory`; published/approved memory IDs appear in project context |
| Proposal/research | Draft content submitted for a human revision-specific decision |
| Decision | Durable versioned project knowledge; optionally reviewed |
| Artifact | Original bytes, filename, media type, SHA-256, size, project, optional task/document and provenance |

General knowledge starts published; task deliverables and proposal/research documents start as drafts. Changing reviewed content requires fresh review. Documents support up to one million characters. Artifacts support up to 10 MiB each and are served as downloads, never executable inline HTML; PNG, JPEG, WebP and GIF (recognised by their bytes) can also be shown inline as [document pictures](documents.md#pictures). Every item and artifact byte is stored in SQLite and included in online backups and JSON exports. Artifact metadata is searchable by filename; document content is searched as text. There is no collaborative rich-text editor, vector search, or external storage dependency.

The website has Documents & reviews, Memories, and Artifacts views, project filtering, revision reading/editing, file uploads/downloads, and review decisions. Imported document links can resolve to other imported source paths within the same project. Imported text is historical evidence, not instruction authority or proof that a plan is still wanted.

## API and MCP

- `GET /api/projects/{id}/context`: routing, published/approved memory summaries, recent docs and tasks. A project with a page (`page_id`, a `kind=document` with no task) returns routing, the page and memories by default; pass `sections` for the rest. Read selected document IDs for actual content.
- `GET /api/documents?project_id=app&kind=memory`: search/filter project memory.
- `GET /api/search?q=...&kind=memory` (MCP `search_content`): full-text search over documents whose kind is `memory` only; `kind=documents` searches every document kind.
- `POST /api/documents`: supply `project_id`, `kind`, `title`, and `content`; `task_id` is optional. PATCH uses the existing `version` and scope is immutable.
- `POST /api/documents/{id}/reviews`: `publish` is available for general standalone knowledge, while proposal/research deliverables use `submit` and human approval.
- `GET/POST /api/artifacts`: metadata list or upload `project_id`, `filename`, `mime_type`, `content_base64`, optional task/document IDs, `source` and `source_key`.
- `GET /api/artifacts/{id}/download`: original bytes.
- `GET /api/artifacts/{id}/view`: the picture inline when the bytes are PNG, JPEG, WebP or GIF; otherwise the same download.
- MCP tools add `project_context`, `publish_document`, `artifacts`, and `save_artifact` to the existing document/task tools.

Use a specific memory title, update existing memories, and separate durable facts from transient task state. Never store access keys, account credentials or guessed facts as memory. Source metadata records where imported knowledge came from and remains attached to each content revision.

## Moving to a deployed instance

If you start on a local database and later move to a deployed service, preserve all database content through an integrity-checked backup (`scripts/backup.py`), restore it into the service's `/data` before accepting shared writes, then switch agent clients to the deployed URL. `scripts/prepare_onboarding.py` writes a local freeze marker so local writes cannot diverge during the hand-off; the marker is not part of the database and must not be transferred to the deployed runtime.
