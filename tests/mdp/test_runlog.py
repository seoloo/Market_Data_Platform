"""실행 기록 시험 — DB 없이 메모리 기록 창구로 시작 · 산출물 · 끝 기록과 실패 처리를 본다."""

from __future__ import annotations

import re
import shutil
import uuid
from datetime import datetime
from pathlib import Path

import pytest

from mdp.runlog.migrate import load_migrations
from mdp.runlog.recorder import (
    REPO_ROOT,
    Artifact,
    RunStart,
    RunStatus,
    code_version,
    params_sha256,
    peak_memory_bytes,
    record_run,
)


class MemoryRecorder:
    """시험용 기록 창구 — 부른 순서대로 사건을 모은다."""

    def __init__(self) -> None:
        self.events: list[tuple[str, object]] = []
        self.finishes: list[tuple[RunStatus, int | None, str | None]] = []

    def start(self, run: RunStart) -> None:
        self.events.append(("start", run))

    def add_artifact(self, run_id: uuid.UUID, artifact: Artifact) -> None:
        self.events.append(("artifact", artifact))

    def finish(
        self,
        run_id: uuid.UUID,
        status: RunStatus,
        finished_at: datetime,
        peak_memory: int | None,
        error: str | None,
    ) -> None:
        self.events.append(("finish", status))
        self.finishes.append((status, peak_memory, error))


def test_record_run_success_writes_start_artifacts_finish() -> None:
    recorder = MemoryRecorder()
    with record_run(recorder, "bronze.kis", {"symbol": "005930"}) as run:
        run.add(Artifact("a.zip", "bronze", "downloaded", 10, "f" * 64))

    kinds = [kind for kind, _ in recorder.events]
    assert kinds == ["start", "artifact", "finish"]
    start = recorder.events[0][1]
    assert isinstance(start, RunStart) and start.job == "bronze.kis"
    assert start.run_id == run.run_id and start.started_at.tzinfo is not None
    status, peak_memory, error = recorder.finishes[-1]
    assert status is RunStatus.SUCCEEDED and error is None
    assert peak_memory is not None and peak_memory > 0


def test_record_run_failure_is_recorded_and_reraised() -> None:
    recorder = MemoryRecorder()
    with pytest.raises(RuntimeError, match="boom"), record_run(recorder, "job", {}):
        raise RuntimeError("boom")
    status, _, error = recorder.finishes[-1]
    assert status is RunStatus.FAILED and error == "RuntimeError: boom"


def test_params_hash_ignores_key_order() -> None:
    assert params_sha256({"a": 1, "b": "x"}) == params_sha256({"b": "x", "a": 1})
    assert params_sha256({"a": 1}) != params_sha256({"a": 2})


def test_code_version_is_commit_or_unknown(tmp_path: Path) -> None:
    assert code_version(tmp_path) == "unknown"  # git 저장소가 아닌 곳
    if shutil.which("git") is None or not (REPO_ROOT / ".git").exists():
        pytest.skip("git 이 없거나 압축본으로 받은 코드 — 커밋 번호를 알 수 없다")
    assert re.fullmatch(r"[0-9a-f]{40}(-dirty)?", code_version())


def test_peak_memory_is_measured_on_windows_and_posix() -> None:
    # Windows 와 리눅스 모두 잴 수 있어야 한다 — None 이면 측정 코드가 조용히 실패한 것
    measured = peak_memory_bytes()
    assert measured is not None and measured > 1_000_000


def test_migration_files_follow_rules(tmp_path: Path) -> None:
    migrations = load_migrations()
    assert [m.version for m in migrations] == sorted(m.version for m in migrations)
    assert migrations[0].filename == "001_pipeline_runs.sql"

    (tmp_path / "001_a.sql").write_text("SELECT 1;", encoding="utf-8")
    (tmp_path / "001_b.sql").write_text("SELECT 2;", encoding="utf-8")
    with pytest.raises(ValueError, match="겹친다"):
        load_migrations(tmp_path)
    (tmp_path / "001_b.sql").unlink()
    (tmp_path / "2_bad.sql").write_text("SELECT 3;", encoding="utf-8")
    with pytest.raises(ValueError, match="이름 규칙"):
        load_migrations(tmp_path)
