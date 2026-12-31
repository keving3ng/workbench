import sqlite3

AUTHOR_SIGNED_IN = 'actor_authenticated'


def author_signed_in(row: sqlite3.Row) -> bool:
    return AUTHOR_SIGNED_IN in set(row.keys()) and bool(row[AUTHOR_SIGNED_IN])


EVENT_KINDS = (
    'activity',
    'agent_block_classified',
    'agent_closed',
    'answer_reported',
    'artifact_created',
    'ask_resolved',
    'auth_cutover',
    'auth_login',
    'auth_signed_out_everywhere',
    'auth_token_minted',
    'auth_token_revoked',
    'auto_done',
    'block_expired',
    'boardroom_record_created',
    'changes_decided',
    'checkpoint',
    'claim',
    'claim_expired_requeued',
    'claim_recovered',
    'claim_resumed',
    'claim_transferred',
    'comment',
    'completed_at_unknown',
    'completed_retroactively',
    'created',
    'dependencies_released',
    'dependency_added',
    'dependency_backfill_skipped',
    'dispatch',
    'dispatch_failed',
    'document_answer',
    'document_approve',
    'document_created',
    'document_publish',
    'document_reject',
    'document_request_changes',
    'document_revised',
    'document_submit',
    'follow_up_saved',
    'initiative_deferral_recorded',
    'kevin_hold_lifted',
    'kevin_wait_lifted',
    'milestone_created',
    'milestone_updated',
    'prerequisite_held',
    'prerequisite_repointed',
    'priority_migrated',
    'project_category_changed',
    'project_created',
    'project_status_changed',
    'project_updated',
    'release',
    'result_restored',
    'results_due',
    'review_decided',
    'review_withdrawn',
    'schedule_created',
    'schedule_triggered',
    'schedule_updated',
    'schema_warning',
    'slate',
    'stale_wait_reported',
    'status_migrated',
    'step_answered',
    'task_delivered',
    'thread_closed',
    'thread_opened',
    'thread_posted',
    'updated',
    'usage_cap_set',
)
KNOWN_EVENT_KINDS = frozenset(EVENT_KINDS)


def require_event_kind(kind: str) -> None:
    if kind not in KNOWN_EVENT_KINDS:
        raise ValueError(f'Unknown event kind {kind!r}: add it to workbench/event_kinds.py and run '
                         'python3 -m workbench.contract --write')
