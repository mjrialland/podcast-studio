"""Data access repositories over SQLite."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from typing import Any

from podcast_studio.db.database import Database


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return dict(row)


class StudioRepository:
    """Unified repository for studio entities."""

    def __init__(self, db: Database) -> None:
        self.db = db

    # --- Settings ---
    def get_setting(self, key: str, default: Any = None) -> Any:
        with self.db.connect() as conn:
            row = conn.execute("SELECT value_json FROM settings WHERE key = ?", (key,)).fetchone()
            if row is None:
                return default
            return json.loads(row["value_json"])

    def set_setting(self, key: str, value: Any) -> None:
        now = utc_now()
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO settings (key, value_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json, updated_at = excluded.updated_at
                """,
                (key, json.dumps(value), now),
            )

    def get_all_settings(self) -> dict[str, Any]:
        with self.db.connect() as conn:
            rows = conn.execute("SELECT key, value_json FROM settings").fetchall()
            return {r["key"]: json.loads(r["value_json"]) for r in rows}

    # --- Hosts ---
    def list_hosts(self) -> list[dict[str, Any]]:
        with self.db.connect() as conn:
            rows = conn.execute("SELECT * FROM hosts ORDER BY created_at ASC").fetchall()
            return [self._hydrate_host(dict(r)) for r in rows]

    def get_host(self, host_id: str) -> dict[str, Any] | None:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM hosts WHERE id = ?", (host_id,)).fetchone()
            return self._hydrate_host(dict(row)) if row else None

    def upsert_host(self, host: dict[str, Any]) -> dict[str, Any]:
        now = utc_now()
        created_at = host.get("created_at") or now
        pron_json = json.dumps(host.get("pronunciation_dict", {}))
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO hosts (
                    id, name, description, personality, background, speaking_style,
                    humor_style, habits, opinions, tts_engine, voice_id, preferred_emotion,
                    pronunciation_dict_json, sample_audio_path, avatar_color, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    name = excluded.name,
                    description = excluded.description,
                    personality = excluded.personality,
                    background = excluded.background,
                    speaking_style = excluded.speaking_style,
                    humor_style = excluded.humor_style,
                    habits = excluded.habits,
                    opinions = excluded.opinions,
                    tts_engine = excluded.tts_engine,
                    voice_id = excluded.voice_id,
                    preferred_emotion = excluded.preferred_emotion,
                    pronunciation_dict_json = excluded.pronunciation_dict_json,
                    sample_audio_path = excluded.sample_audio_path,
                    avatar_color = excluded.avatar_color,
                    updated_at = excluded.updated_at
                """,
                (
                    host["id"],
                    host["name"],
                    host.get("description", ""),
                    host.get("personality", ""),
                    host.get("background", ""),
                    host.get("speaking_style", ""),
                    host.get("humor_style", ""),
                    host.get("habits", ""),
                    host.get("opinions", ""),
                    host.get("tts_engine", "orpheus"),
                    host.get("voice_id", "tara"),
                    host.get("preferred_emotion", "conversational"),
                    pron_json,
                    host.get("sample_audio_path"),
                    host.get("avatar_color", "#6366f1"),
                    created_at,
                    now,
                ),
            )
        return self.get_host(host["id"])  # type: ignore[return-value]

    def delete_host(self, host_id: str) -> bool:
        with self.db.transaction() as conn:
            cur = conn.execute("DELETE FROM hosts WHERE id = ?", (host_id,))
            return cur.rowcount > 0

    @staticmethod
    def _hydrate_host(row: dict[str, Any]) -> dict[str, Any]:
        row["pronunciation_dict"] = json.loads(row.pop("pronunciation_dict_json", "{}") or "{}")
        return row

    # --- Voice Casting Samples ---
    def list_voice_samples(self, tts_engine: str | None = None, voice_id: str | None = None) -> list[dict[str, Any]]:
        query = "SELECT * FROM voice_samples WHERE 1=1"
        params: list[Any] = []
        if tts_engine:
            query += " AND tts_engine = ?"
            params.append(tts_engine)
        if voice_id:
            query += " AND voice_id = ?"
            params.append(voice_id)
        query += " ORDER BY created_at DESC"
        with self.db.connect() as conn:
            return [dict(r) for r in conn.execute(query, params).fetchall()]

    def get_voice_sample(self, sample_id: str) -> dict[str, Any] | None:
        with self.db.connect() as conn:
            return _row_to_dict(conn.execute("SELECT * FROM voice_samples WHERE id = ?", (sample_id,)).fetchone())

    def insert_voice_sample(self, sample: dict[str, Any]) -> dict[str, Any]:
        now = sample.get("created_at") or utc_now()
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO voice_samples (
                    id, tts_engine, voice_id, tag, sample_text, audio_path,
                    duration_ms, model_version, backend, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sample["id"],
                    sample["tts_engine"],
                    sample["voice_id"],
                    sample.get("tag", ""),
                    sample["sample_text"],
                    sample["audio_path"],
                    int(sample.get("duration_ms", 0)),
                    sample.get("model_version", ""),
                    sample.get("backend", ""),
                    now,
                ),
            )
        return self.get_voice_sample(sample["id"])  # type: ignore[return-value]

    def delete_voice_sample(self, sample_id: str) -> bool:
        with self.db.transaction() as conn:
            cur = conn.execute("DELETE FROM voice_samples WHERE id = ?", (sample_id,))
            return cur.rowcount > 0

    # --- Collections & Documents ---
    def list_collections(self) -> list[dict[str, Any]]:
        with self.db.connect() as conn:
            rows = conn.execute("SELECT * FROM collections ORDER BY name ASC").fetchall()
            return [dict(r) for r in rows]

    def upsert_collection(self, collection_id: str, name: str, description: str = "") -> dict[str, Any]:
        now = utc_now()
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO collections (id, name, description, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET name = excluded.name, description = excluded.description, updated_at = excluded.updated_at
                """,
                (collection_id, name, description, now, now),
            )
            row = conn.execute("SELECT * FROM collections WHERE id = ?", (collection_id,)).fetchone()
            return dict(row)

    def delete_collection(self, collection_id: str) -> bool:
        with self.db.transaction() as conn:
            cur = conn.execute("DELETE FROM collections WHERE id = ?", (collection_id,))
            return cur.rowcount > 0

    def insert_document(self, doc: dict[str, Any]) -> dict[str, Any]:
        now = utc_now()
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO documents (
                    id, collection_id, filename, title, author, mime_type, file_ext,
                    file_size, sha256, file_path, extracted_json_path, page_count,
                    ocr_used, metadata_json, status, error_message, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    doc["id"],
                    doc.get("collection_id"),
                    doc["filename"],
                    doc["title"],
                    doc.get("author", ""),
                    doc.get("mime_type", ""),
                    doc["file_ext"],
                    int(doc["file_size"]),
                    doc["sha256"],
                    doc["file_path"],
                    doc.get("extracted_json_path"),
                    int(doc.get("page_count", 0)),
                    1 if doc.get("ocr_used") else 0,
                    json.dumps(doc.get("metadata", {})),
                    doc.get("status", "pending"),
                    doc.get("error_message"),
                    now,
                    now,
                ),
            )
        return self.get_document(doc["id"])  # type: ignore[return-value]

    def update_document(self, doc_id: str, **fields: Any) -> dict[str, Any] | None:
        if not fields:
            return self.get_document(doc_id)
        if "metadata" in fields:
            fields["metadata_json"] = json.dumps(fields.pop("metadata"))
        if "ocr_used" in fields:
            fields["ocr_used"] = 1 if fields["ocr_used"] else 0
        fields["updated_at"] = utc_now()
        cols = ", ".join(f"{k} = ?" for k in fields)
        vals = list(fields.values()) + [doc_id]
        with self.db.transaction() as conn:
            conn.execute(f"UPDATE documents SET {cols} WHERE id = ?", vals)
        return self.get_document(doc_id)

    def get_document(self, doc_id: str) -> dict[str, Any] | None:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()
            if not row:
                return None
            d = dict(row)
            d["metadata"] = json.loads(d.pop("metadata_json", "{}") or "{}")
            d["ocr_used"] = bool(d["ocr_used"])
            return d

    def list_documents(self, collection_id: str | None = None) -> list[dict[str, Any]]:
        query = "SELECT * FROM documents"
        params: list[Any] = []
        if collection_id:
            query += " WHERE collection_id = ?"
            params.append(collection_id)
        query += " ORDER BY created_at DESC"
        with self.db.connect() as conn:
            rows = conn.execute(query, params).fetchall()
            out = []
            for row in rows:
                d = dict(row)
                d["metadata"] = json.loads(d.pop("metadata_json", "{}") or "{}")
                d["ocr_used"] = bool(d["ocr_used"])
                out.append(d)
            return out

    def delete_document(self, doc_id: str) -> bool:
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM document_chunks_fts WHERE document_id = ?", (doc_id,))
            cur = conn.execute("DELETE FROM documents WHERE id = ?", (doc_id,))
            return cur.rowcount > 0

    def replace_document_chunks(self, doc_id: str, chunks: list[dict[str, Any]]) -> None:
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM document_chunks WHERE document_id = ?", (doc_id,))
            conn.execute("DELETE FROM document_chunks_fts WHERE document_id = ?", (doc_id,))
            for ch in chunks:
                conn.execute(
                    """
                    INSERT INTO document_chunks (
                        id, document_id, chunk_index, section_title, page_number,
                        chunk_type, content, token_estimate, embedding_blob, embedding_dim, metadata_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        ch["id"],
                        doc_id,
                        int(ch["chunk_index"]),
                        ch.get("section_title", ""),
                        ch.get("page_number"),
                        ch.get("chunk_type", "text"),
                        ch["content"],
                        int(ch.get("token_estimate", 0)),
                        ch.get("embedding_blob"),
                        int(ch.get("embedding_dim", 0)),
                        json.dumps(ch.get("metadata", {})),
                    ),
                )
                conn.execute(
                    "INSERT INTO document_chunks_fts (chunk_id, document_id, section_title, content) VALUES (?, ?, ?, ?)",
                    (ch["id"], doc_id, ch.get("section_title", ""), ch["content"]),
                )

    def get_document_chunks(self, doc_id: str) -> list[dict[str, Any]]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM document_chunks WHERE document_id = ? ORDER BY chunk_index ASC",
                (doc_id,),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["metadata"] = json.loads(d.pop("metadata_json", "{}") or "{}")
                out.append(d)
            return out

    def search_chunks_fts(self, query: str, document_ids: list[str] | None = None, limit: int = 15) -> list[dict[str, Any]]:
        with self.db.connect() as conn:
            sql = """
                SELECT c.*, bm25(document_chunks_fts) AS bm25_score
                FROM document_chunks_fts f
                JOIN document_chunks c ON c.id = f.chunk_id
                WHERE document_chunks_fts MATCH ?
            """
            params: list[Any] = [query]
            if document_ids:
                placeholders = ",".join("?" for _ in document_ids)
                sql += f" AND c.document_id IN ({placeholders})"
                params.extend(document_ids)
            sql += " ORDER BY bm25_score ASC LIMIT ?"
            params.append(limit)
            rows = conn.execute(sql, params).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["metadata"] = json.loads(d.pop("metadata_json", "{}") or "{}")
                out.append(d)
            return out

    # --- Episodes ---
    def create_episode(self, ep: dict[str, Any], document_ids: list[str] | None = None) -> dict[str, Any]:
        now = utc_now()
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO episodes (
                    id, title, topic_prompt, style_preset, script_directions,
                    script_model_id, script_backend_mode, host_ids_json, config_json,
                    research_mode, status, current_stage, episode_dir, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ep["id"],
                    ep["title"],
                    ep.get("topic_prompt", ""),
                    ep.get("style_preset", "conversational_educational"),
                    ep.get("script_directions", ""),
                    ep.get("script_model_id", ""),
                    ep.get("script_backend_mode", "dedicated_on_demand"),
                    json.dumps(ep.get("host_ids", [])),
                    json.dumps(ep.get("config", {})),
                    ep.get("research_mode", "document_only"),
                    ep.get("status", "draft"),
                    ep.get("current_stage", "created"),
                    ep["episode_dir"],
                    now,
                    now,
                ),
            )
            for doc_id in document_ids or []:
                conn.execute(
                    "INSERT OR IGNORE INTO episode_documents (episode_id, document_id) VALUES (?, ?)",
                    (ep["id"], doc_id),
                )
        return self.get_episode(ep["id"])  # type: ignore[return-value]

    def get_episode(self, episode_id: str) -> dict[str, Any] | None:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM episodes WHERE id = ?", (episode_id,)).fetchone()
            if not row:
                return None
            ep = self._hydrate_episode(dict(row))
            doc_rows = conn.execute(
                "SELECT document_id FROM episode_documents WHERE episode_id = ?", (episode_id,)
            ).fetchall()
            ep["document_ids"] = [r["document_id"] for r in doc_rows]
            return ep

    def list_episodes(self) -> list[dict[str, Any]]:
        with self.db.connect() as conn:
            rows = conn.execute("SELECT * FROM episodes ORDER BY created_at DESC").fetchall()
            out = []
            for row in rows:
                ep = self._hydrate_episode(dict(row))
                doc_rows = conn.execute(
                    "SELECT document_id FROM episode_documents WHERE episode_id = ?", (ep["id"],)
                ).fetchall()
                ep["document_ids"] = [r["document_id"] for r in doc_rows]
                out.append(ep)
            return out

    def update_episode(self, episode_id: str, **fields: Any) -> dict[str, Any] | None:
        if not fields:
            return self.get_episode(episode_id)
        if "host_ids" in fields:
            fields["host_ids_json"] = json.dumps(fields.pop("host_ids"))
        if "config" in fields:
            fields["config_json"] = json.dumps(fields.pop("config"))
        document_ids = fields.pop("document_ids", None)
        fields["updated_at"] = utc_now()
        cols = ", ".join(f"{k} = ?" for k in fields)
        vals = list(fields.values()) + [episode_id]
        with self.db.transaction() as conn:
            conn.execute(f"UPDATE episodes SET {cols} WHERE id = ?", vals)
            if document_ids is not None:
                conn.execute("DELETE FROM episode_documents WHERE episode_id = ?", (episode_id,))
                for doc_id in document_ids:
                    conn.execute(
                        "INSERT OR IGNORE INTO episode_documents (episode_id, document_id) VALUES (?, ?)",
                        (episode_id, doc_id),
                    )
        return self.get_episode(episode_id)

    def delete_episode(self, episode_id: str) -> bool:
        with self.db.transaction() as conn:
            cur = conn.execute("DELETE FROM episodes WHERE id = ?", (episode_id,))
            return cur.rowcount > 0

    @staticmethod
    def _hydrate_episode(ep: dict[str, Any]) -> dict[str, Any]:
        ep["host_ids"] = json.loads(ep.pop("host_ids_json", "[]") or "[]")
        ep["config"] = json.loads(ep.pop("config_json", "{}") or "{}")
        return ep

    # --- Jobs ---
    def create_job(self, job: dict[str, Any]) -> dict[str, Any]:
        now = utc_now()
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO jobs (
                    id, episode_id, job_type, status, progress, current_step,
                    checkpoint_json, payload_json, error_message, started_at, finished_at, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    job["id"],
                    job.get("episode_id"),
                    job["job_type"],
                    job.get("status", "queued"),
                    float(job.get("progress", 0.0)),
                    job.get("current_step", "queued"),
                    json.dumps(job.get("checkpoint", {})),
                    json.dumps(job.get("payload", {})),
                    job.get("error_message"),
                    job.get("started_at"),
                    job.get("finished_at"),
                    now,
                    now,
                ),
            )
        return self.get_job(job["id"])  # type: ignore[return-value]

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
            return self._hydrate_job(dict(row)) if row else None

    def list_jobs(self, status: str | None = None, episode_id: str | None = None) -> list[dict[str, Any]]:
        sql = "SELECT * FROM jobs WHERE 1=1"
        params: list[Any] = []
        if status:
            sql += " AND status = ?"
            params.append(status)
        if episode_id:
            sql += " AND episode_id = ?"
            params.append(episode_id)
        sql += " ORDER BY created_at DESC LIMIT 200"
        with self.db.connect() as conn:
            return [self._hydrate_job(dict(r)) for r in conn.execute(sql, params).fetchall()]

    def update_job(self, job_id: str, **fields: Any) -> dict[str, Any] | None:
        if "checkpoint" in fields:
            fields["checkpoint_json"] = json.dumps(fields.pop("checkpoint"))
        if "payload" in fields:
            fields["payload_json"] = json.dumps(fields.pop("payload"))
        fields["updated_at"] = utc_now()
        cols = ", ".join(f"{k} = ?" for k in fields)
        vals = list(fields.values()) + [job_id]
        with self.db.transaction() as conn:
            conn.execute(f"UPDATE jobs SET {cols} WHERE id = ?", vals)
        return self.get_job(job_id)

    @staticmethod
    def _hydrate_job(row: dict[str, Any]) -> dict[str, Any]:
        row["checkpoint"] = json.loads(row.pop("checkpoint_json", "{}") or "{}")
        row["payload"] = json.loads(row.pop("payload_json", "{}") or "{}")
        return row

    # --- Utterance Assets ---
    def upsert_utterance_asset(self, asset: dict[str, Any]) -> dict[str, Any]:
        now = utc_now()
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO utterance_assets (
                    id, episode_id, utterance_id, host_id, voice_id, tts_engine,
                    model_version, text_hash, audio_path, duration_ms, sample_rate,
                    approved, settings_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(episode_id, utterance_id) DO UPDATE SET
                    host_id = excluded.host_id,
                    voice_id = excluded.voice_id,
                    tts_engine = excluded.tts_engine,
                    model_version = excluded.model_version,
                    text_hash = excluded.text_hash,
                    audio_path = excluded.audio_path,
                    duration_ms = excluded.duration_ms,
                    sample_rate = excluded.sample_rate,
                    approved = excluded.approved,
                    settings_json = excluded.settings_json,
                    created_at = excluded.created_at
                """,
                (
                    asset["id"],
                    asset["episode_id"],
                    asset["utterance_id"],
                    asset["host_id"],
                    asset["voice_id"],
                    asset["tts_engine"],
                    asset.get("model_version", ""),
                    asset["text_hash"],
                    asset["audio_path"],
                    int(asset.get("duration_ms", 0)),
                    int(asset.get("sample_rate", 24000)),
                    1 if asset.get("approved") else 0,
                    json.dumps(asset.get("settings", {})),
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM utterance_assets WHERE episode_id = ? AND utterance_id = ?",
                (asset["episode_id"], asset["utterance_id"]),
            ).fetchone()
            d = dict(row)
            d["settings"] = json.loads(d.pop("settings_json", "{}") or "{}")
            d["approved"] = bool(d["approved"])
            return d

    def list_utterance_assets(self, episode_id: str) -> list[dict[str, Any]]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM utterance_assets WHERE episode_id = ? ORDER BY utterance_id ASC",
                (episode_id,),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["settings"] = json.loads(d.pop("settings_json", "{}") or "{}")
                d["approved"] = bool(d["approved"])
                out.append(d)
            return out

    def set_utterance_approved(self, episode_id: str, utterance_id: str, approved: bool) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE utterance_assets SET approved = ? WHERE episode_id = ? AND utterance_id = ?",
                (1 if approved else 0, episode_id, utterance_id),
            )

    # --- Music Assets ---
    def insert_music_asset(self, asset: dict[str, Any]) -> dict[str, Any]:
        now = utc_now()
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO music_assets (
                    id, episode_id, role, prompt, engine, model_version,
                    audio_path, duration_ms, settings_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    asset["id"],
                    asset["episode_id"],
                    asset["role"],
                    asset["prompt"],
                    asset["engine"],
                    asset.get("model_version", ""),
                    asset["audio_path"],
                    int(asset.get("duration_ms", 0)),
                    json.dumps(asset.get("settings", {})),
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM music_assets WHERE id = ?", (asset["id"],)).fetchone()
            d = dict(row)
            d["settings"] = json.loads(d.pop("settings_json", "{}") or "{}")
            return d

    def list_music_assets(self, episode_id: str) -> list[dict[str, Any]]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM music_assets WHERE episode_id = ? ORDER BY created_at ASC",
                (episode_id,),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["settings"] = json.loads(d.pop("settings_json", "{}") or "{}")
                out.append(d)
            return out

    # --- QC Reports & Error Logs ---
    def insert_qc_report(self, report: dict[str, Any]) -> dict[str, Any]:
        now = utc_now()
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO qc_reports (id, episode_id, model_id, report_json, directors_cut_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    report["id"],
                    report["episode_id"],
                    report["model_id"],
                    json.dumps(report["report"]),
                    json.dumps(report.get("directors_cut", {})),
                    now,
                ),
            )
        return report

    def list_qc_reports(self, episode_id: str) -> list[dict[str, Any]]:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM qc_reports WHERE episode_id = ? ORDER BY created_at DESC",
                (episode_id,),
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["report"] = json.loads(d.pop("report_json", "{}") or "{}")
                d["directors_cut"] = json.loads(d.pop("directors_cut_json", "{}") or "{}")
                out.append(d)
            return out

    def log_error(
        self,
        component: str,
        message: str,
        episode_id: str | None = None,
        job_id: str | None = None,
        severity: str = "error",
        details: dict[str, Any] | None = None,
    ) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO error_logs (component, episode_id, job_id, severity, message, details_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (component, episode_id, job_id, severity, message, json.dumps(details or {}), utc_now()),
            )

    def list_errors(self, limit: int = 50) -> list[dict[str, Any]]:
        with self.db.connect() as conn:
            rows = conn.execute("SELECT * FROM error_logs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                d["details"] = json.loads(d.pop("details_json", "{}") or "{}")
                out.append(d)
            return out
