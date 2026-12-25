"""Immutable workflow releases. All draft checks and writes use the same SQLite transaction."""
from __future__ import annotations

import json
import sqlite3
from typing import TYPE_CHECKING

from app.domain.versioning import capture, compare, definition, revision
from app.domain.workflow_edits import Edits, apply_edits
from app.models import Workflow, new_id
from app.storage.base import VaultCipher, utc_now_iso


class VersionConflict(ValueError):
    pass


def init_workflow_version_schema(conn: sqlite3.Connection) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS workflow_versions (
            id TEXT PRIMARY KEY,
            workflow_id TEXT NOT NULL REFERENCES workflows(id) ON DELETE CASCADE,
            version_number INTEGER NOT NULL,
            revision TEXT NOT NULL,
            workflow_name TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT '',
            step_count INTEGER NOT NULL,
            dependency_count INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            snapshot_enc TEXT NOT NULL,
            UNIQUE(workflow_id, version_number),
            UNIQUE(workflow_id, revision)
        )
    """)


def version_number_for(conn: sqlite3.Connection, workflow_id: str, version_id: str) -> int:
    row = conn.execute(
        "SELECT version_number FROM workflow_versions WHERE workflow_id = ? AND id = ?",
        (workflow_id, version_id),
    ).fetchone()
    if not row:
        raise ValueError("发布版本不存在或不属于此流程")
    return row["version_number"]


def load_release(conn: sqlite3.Connection, workflow_id: str, version_id: str,
                 cipher: VaultCipher) -> tuple[dict[str, Workflow], int]:
    row = conn.execute(
        "SELECT revision, snapshot_enc, created_at, version_number FROM workflow_versions WHERE workflow_id = ? AND id = ?",
        (workflow_id, version_id),
    ).fetchone()
    if not row:
        raise ValueError("发布版本不存在或不属于此流程")
    try:
        payload = json.loads(cipher.decrypt(row["snapshot_enc"]))
        definitions = payload["definitions"]
        if (payload["format"] != 1 or payload["workflow_id"] != workflow_id or payload["id"] != version_id
                or workflow_id not in definitions or revision(definitions) != row["revision"]):
            raise ValueError
        return {
            wid: Workflow(**data, id=wid, created_at=row["created_at"], updated_at=row["created_at"],
                          webhook_token="", hotkey=None)
            for wid, data in definitions.items()
        }, row["version_number"]
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError) as exc:
        raise VersionConflict("版本快照损坏或密钥不匹配，已停止加载") from exc


_SUMMARY = "id, version_number, created_at, workflow_name, note, step_count, dependency_count"


def _step_count(steps: list[dict]) -> int:
    stack = list(steps)
    count = 0
    while stack:
        step = stack.pop()
        stack.extend(step["children"])
        stack.extend(step["else_children"])
        count += 1
    return count


class WorkflowVersionRepositoryMixin:
    def _capture_draft(self, conn, workflow_id):
        def get_workflow(wid: str):
            row = conn.execute("SELECT * FROM workflows WHERE id = ?", (wid,)).fetchone()
            return self._row_to_workflow(row) if row else None

        workflow = get_workflow(workflow_id)
        if not workflow:
            raise KeyError("工作流不存在")
        definitions, error = capture(workflow, get_workflow)
        return workflow, definitions, error

    def list_workflow_versions(self, workflow_id: str) -> dict:
        with self._tx() as conn:
            conn.execute("BEGIN")
            workflow, definitions, error = self._capture_draft(conn, workflow_id)
            digest = revision(definitions)
            rows = conn.execute(
                f"""SELECT {_SUMMARY}, revision = ? AS matches_draft
                    FROM workflow_versions WHERE workflow_id = ? ORDER BY version_number DESC""",
                (digest, workflow_id),
            )
            return {"draft_revision": digest, "edit_revision": workflow.edit_revision, "publish_error": error,
                    "versions": [{**dict(r), "matches_draft": bool(r["matches_draft"] and not error)} for r in rows]}

    def publish_workflow(self, workflow_id: str, expected_revision: str, note: str = "") -> dict:
        with self._tx() as conn:
            conn.execute("BEGIN IMMEDIATE")
            _, definitions, error = self._capture_draft(conn, workflow_id)
            digest = revision(definitions)
            if expected_revision != digest:
                raise VersionConflict("草稿或子流程已经变化，请刷新版本列表后再发布")
            if error:
                raise ValueError(error)
            existing = conn.execute(
                f"SELECT {_SUMMARY} FROM workflow_versions WHERE workflow_id = ? AND revision = ?",
                (workflow_id, digest),
            ).fetchone()
            if existing:
                load_release(conn, workflow_id, existing["id"], self._cipher)
                return {**dict(existing), "matches_draft": True}
            number = conn.execute(
                "SELECT COALESCE(MAX(version_number), 0) + 1 FROM workflow_versions WHERE workflow_id = ?",
                (workflow_id,),
            ).fetchone()[0]
            version_id = new_id("ver")
            payload = {"format": 1, "workflow_id": workflow_id, "id": version_id, "definitions": definitions}
            encrypted = self._cipher.encrypt(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
            root = definitions[workflow_id]
            summary = {"id": version_id, "version_number": number, "created_at": utc_now_iso(),
                       "workflow_name": root["name"], "note": note.strip(),
                       "step_count": _step_count(root["steps"]), "dependency_count": len(definitions) - 1}
            conn.execute(
                f"""INSERT INTO workflow_versions ({_SUMMARY}, workflow_id, revision, snapshot_enc)
                    VALUES (:id, :version_number, :created_at, :workflow_name, :note, :step_count,
                            :dependency_count, :workflow_id, :revision, :snapshot)""",
                {**summary, "workflow_id": workflow_id, "revision": digest, "snapshot": encrypted},
            )
            return {**summary, "matches_draft": True}

    def get_workflow_version_number(self, workflow_id: str, version_id: str) -> int:
        with self._tx() as conn:
            return version_number_for(conn, workflow_id, version_id)

    def get_workflow_release(self, workflow_id: str, version_id: str) -> tuple[dict[str, Workflow], int]:
        with self._tx() as conn:
            return load_release(conn, workflow_id, version_id, self._cipher)

    def get_workflow_bundle(self, workflow_id: str, version_id: str) -> dict[str, Workflow]:
        return self.get_workflow_release(workflow_id, version_id)[0]

    def compare_workflow_version(self, workflow_id: str, version_id: str) -> dict:
        with self._tx() as conn:
            conn.execute("BEGIN")
            _, definitions, _ = self._capture_draft(conn, workflow_id)
            frozen, _ = load_release(conn, workflow_id, version_id, self._cipher)
            return compare(workflow_id, {k: definition(w) for k, w in frozen.items()}, definitions)

    def restore_workflow_version(self, workflow_id: str, version_id: str, expected_revision: str) -> Workflow:
        with self._tx() as conn:
            conn.execute("BEGIN IMMEDIATE")
            workflow, definitions, _ = self._capture_draft(conn, workflow_id)
            if expected_revision != revision(definitions):
                raise VersionConflict("草稿或子流程已经变化，未覆盖新内容，请刷新后重新比较")
            frozen, _ = load_release(conn, workflow_id, version_id, self._cipher)
            return self._write_workflow(conn, workflow_id, {**definition(frozen[workflow_id]), "hotkey": workflow.hotkey})

    def _checked_draft(self, conn, workflow_id: str, expected_revision: str):
        workflow, definitions, error = self._capture_draft(conn, workflow_id)
        if revision(definitions) != expected_revision:
            raise VersionConflict("草稿或子流程已经变化，请重新生成修改建议")
        if error:
            raise ValueError(error)
        return workflow, definitions

    def proposal_source(self, workflow_id: str, expected_revision: str) -> tuple[Workflow, str]:
        with self._tx() as conn:
            conn.execute("BEGIN")
            workflow, _ = self._checked_draft(conn, workflow_id, expected_revision)
            match = conn.execute(
                "SELECT id FROM workflow_versions WHERE workflow_id = ? AND revision = ?",
                (workflow_id, expected_revision),
            ).fetchone()
            return workflow, match["id"] if match else ""

    def preview_edits(self, workflow_id: str, expected_revision: str, edits, *, render_code=None) -> dict | None:
        # No model call while holding a transaction. Recheck after the model returns.
        with self._tx() as conn:
            conn.execute("BEGIN")
            workflow, before = self._checked_draft(conn, workflow_id, expected_revision)
        if edits is None:
            return None
        proposed = apply_edits(workflow, edits, render_code=render_code)
        after = {**before, workflow_id: definition(proposed)}
        diff = compare(workflow_id, before, after)
        token = self._cipher.encrypt(json.dumps({
            "workflow_id": workflow_id, "base": expected_revision, "result": diff["draft_revision"],
            "edits": edits.model_dump(),
        }))
        diff["draft_revision"] = expected_revision
        return {"steps": after[workflow_id]["steps"], "diff": diff, "token": token}

    def apply_workflow_proposal(self, workflow_id: str, expected_revision: str, token: str, *, render_code=None) -> Workflow:
        try:
            signed = json.loads(self._cipher.decrypt(token))
            if signed["workflow_id"] != workflow_id or signed["base"] != expected_revision:
                raise ValueError
            edits = Edits.model_validate(signed["edits"])
            expected_result = signed["result"]
        except (TypeError, KeyError, ValueError) as exc:
            raise VersionConflict("修改建议已失效，请重新生成") from exc
        with self._tx() as conn:
            conn.execute("BEGIN IMMEDIATE")
            workflow, before = self._checked_draft(conn, workflow_id, expected_revision)
            updated = apply_edits(workflow, edits, render_code=render_code)
            if revision({**before, workflow_id: definition(updated)}) != expected_result:
                raise VersionConflict("修改结果与预览不一致，请重新生成")
            return self._write_workflow(conn, workflow_id, updated.model_dump(mode="json"))
