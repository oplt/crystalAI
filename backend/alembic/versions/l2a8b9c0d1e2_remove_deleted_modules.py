"""Remove database tables owned by modules deleted from the application.

Revision ID: l2a8b9c0d1e2
Revises: k1f7a8b9c0d1
"""

from collections.abc import Sequence

from alembic import op
from sqlalchemy import inspect
from sqlalchemy import text

revision: str = "l2a8b9c0d1e2"
down_revision: str | Sequence[str] | None = "k1f7a8b9c0d1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


DELETED_MODULE_TABLES = (
    "ai_artifacts",
    "ai_evaluation_run_items",
    "ai_feedback",
    "ai_message_parts",
    "ai_messages",
    "ai_review_items",
    "ai_run_steps",
    "ai_tool_calls",
    "ai_tool_executions",
    "ai_turn_requests",
    "ai_usage_records",
    "ai_workflow_checkpoints",
    "ai_workflow_runs",
    "ai_tool_approvals",
    "ai_runs",
    "ai_evaluation_runs",
    "ai_prompt_versions",
    "ai_evaluation_cases",
    "ai_prompt_templates",
    "ai_evaluation_datasets",
    "ai_conversations",
    "ai_mcp_servers",
    "ai_agent_definitions",
    "calendar_entries",
    "analytics_events",
    "outbox_consumer_receipts",
    "outbox_events",
    "meetings",
    "meeting_action_proposals",
    "meeting_analysis_runs",
    "meeting_analysis_chunks",
    "meeting_decisions",
    "meeting_participants",
    "memory_provider_purge_targets",
    "memory_audit_logs",
    "memory_entities",
    "memory_entity_aliases",
    "memory_entity_links",
    "memory_extraction_receipts",
    "memory_registry",
    "memory_candidate_keys",
    "native_memory_content",
    "native_memory_embeddings",
    "native_memory_entities",
    "native_memory_imports",
    "messaging_installations",
    "messaging_links",
    "messaging_pairs",
    "messaging_jobs",
    "messaging_inbox",
    "messaging_outbound_requests",
    "messaging_receipts",
    "notification_preferences",
    "notifications",
    "notification_deliveries",
    "organizations",
    "organization_members",
    "projects",
    "project_members",
    "project_tasks",
    "rag_embedding_models",
    "rag_conversations",
    "rag_documents",
    "rag_document_revisions",
    "rag_index_versions",
    "rag_ingestion_jobs",
    "rag_queries",
    "rag_retrieval_traces",
    "rag_chunks",
    "rag_chunk_embeddings",
    "rag_messages",
    "speech_deletion_targets",
    "speech_recordings",
    "speech_audio_assets",
    "speech_jobs",
    "speech_segments",
    "speech_transcripts",
    "voice_notes",
    "voice_note_versions",
    "notes",
)


def upgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)
    existing = set(inspector.get_table_names())
    for table in DELETED_MODULE_TABLES:
        if table in existing:
            op.execute(text(f'DROP TABLE IF EXISTS "{table}" CASCADE'))


def downgrade() -> None:
    # Deleted modules have no authoritative schema restoration in this revision.
    return
