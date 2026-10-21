# Project knowledge, memories, and artifacts

Workbench supports documents directly on a project, with an optional task link. No dummy ticket is required.

| Item | Storage and behavior |
| --- | --- |
| General document | Versioned Markdown/text with title, project, optional task and source provenance |
| Project memory | The same document model with `kind=memory`; published/approved memory IDs appear in project context |
| Proposal/research | Draft content submitted for a human revision-specific decision |
| Decision | Durable versioned project knowledge; optionally reviewed |
| Artifact | Original bytes, filename, media type, SHA-256, size, project, optional task/document and provenance |

General knowledge starts published; task deliverables and proposal/research documents start as drafts. Changing reviewed content requires fresh review. Documents support up to one million characters. Artifacts support up to 10 MiB each and are served as downloads, never executable inline HTML. Every item and artifact byte is stored in SQLite and included in online backups and JSON exports. Artifact metadata is searchable by filename; document content is searched as text. There is no collaborative rich-text editor, vector search, or external storage dependency.

The website has Documents & reviews, Memories, and Artifacts views, project filtering, revision reading/editing, file uploads/downloads, and review decisions. Imported document links can resolve to other imported source paths within the same project. Imported text is historical evidence, not instruction authority or proof that a plan is still wanted.

## API and MCP

- `GET /api/projects/{id}/context`: routing, published/approved memory summaries, recent docs and tasks. Read selected document IDs for actual content.
- `GET /api/documents?project_id=app&kind=memory`: search/filter project memory.
- `POST /api/documents`: supply `project_id`, `kind`, `title`, and `content`; `task_id` is optional. PATCH uses the existing `version` and scope is immutable.
- `POST /api/documents/{id}/reviews`: `publish` is available for general standalone knowledge, while proposal/research deliverables use `submit` and human approval.
- `GET/POST /api/artifacts`: metadata list or upload `project_id`, `filename`, `mime_type`, `content_base64`, optional task/document IDs, `source` and `source_key`.
- `GET /api/artifacts/{id}/download`: original bytes.
- MCP tools add `project_context`, `publish_document`, `artifacts`, and `save_artifact` to the existing document/task tools.

Use a specific memory title, update existing memories, and separate durable facts from transient task state. Never store access keys, account credentials or guessed facts as memory. Source metadata records where imported knowledge came from and remains attached to each content revision.

## NAS handoff

The current populated local database is a pre-deployment staging source. Keg onboarding is priority one, tracked by BENCH-1 and its infrastructure dependency INFRA-2. The local sandbox cannot reach Jonas over SSH. Preserve all database content through the verified onboarding snapshot, restore it into Keg-owned `/data` before accepting shared writes, then switch agent clients to the authoritative NAS URL. A local freeze marker prevents app/adapter writes from diverging during handoff. The freeze marker is not part of the database and must not be transferred into the NAS runtime.
