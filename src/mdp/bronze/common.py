"""Bronze 공통 — 위치 · 체크섬 · 체크섬 목록(매니페스트) · 달 목록.

언제 쓰나: 원천마다의 받기 · 들여오기(:mod:`mdp.bronze.kis` · :mod:`mdp.bronze.imported`)와
           그것을 읽는 Silver 가 같은 규칙을 쓰도록.
읽고 쓰는 것: Bronze 파일(해시 계산을 위해 읽기만) ·
              체크섬 목록 CSV ``manifests/bronze/<원천>.csv``.

[이유] 데이터는 커밋하지 않고 체크섬 목록만 커밋한다(절대 규칙 4) — 누가 다시 받아도 같은
       파일인지 이 목록으로 확인한다. 원천마다 목록 파일은 따로지만 모양 · 정렬 · 원자적
       쓰기는 같다.
"""

from __future__ import annotations

import csv
import hashlib
import os
from collections.abc import Iterable
from datetime import date
from pathlib import Path
from typing import Final

__all__ = [
    "MANIFEST_COLUMNS",
    "REPO_ROOT",
    "default_bronze_root",
    "file_sha256",
    "months_between",
    "read_manifest",
    "write_manifest_entries",
    "write_text_atomic",
]

REPO_ROOT: Final = Path(__file__).resolve().parents[3]
MANIFEST_COLUMNS: Final = ("relative_path", "size_bytes", "sha256")

_CHUNK_BYTES: Final = 1 << 20
"""한 번에 읽는 크기 1 MiB — 큰 파일도 메모리는 이만큼만 쓴다."""


def default_bronze_root() -> Path:
    """[쓰임] ``--root`` 를 주지 않았을 때의 Bronze 위치 — 환경 변수 ``MDP_BRONZE_ROOT`` 또는
              ``<저장소>/data/lake/bronze``.
    [이유] 기본값은 Git 밖(``data/`` 는 .gitignore)이라 실수로 커밋되지 않는다. 큰 원본은 다른
           디스크에 두려고 환경 변수로 바꿀 수 있게 했다."""
    from_env = os.environ.get("MDP_BRONZE_ROOT")
    return Path(from_env) if from_env else REPO_ROOT / "data" / "lake" / "bronze"


def file_sha256(path: Path) -> tuple[str, int]:
    """[쓰임] 디스크 파일의 SHA-256 과 크기를 덩어리씩 읽어 계산한다(메모리는 1 MiB)."""
    digest = hashlib.sha256()
    size_bytes = 0
    with path.open("rb") as stream:
        while block := stream.read(_CHUNK_BYTES):
            digest.update(block)
            size_bytes += len(block)
    return digest.hexdigest(), size_bytes


def write_text_atomic(path: Path, text: str) -> None:
    """[쓰임] 임시 파일에 쓰고 바꿔 끼운다 — 쓰다 끊겨도 반쯤 쓴 파일이 남지 않게."""
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(text, encoding="utf-8", newline="\n")
    temporary.replace(path)


def read_manifest(manifest_path: Path) -> dict[str, tuple[int, str]]:
    """[쓰임] 체크섬 목록 CSV → {상대 경로: (크기, SHA-256)}. 파일이 없으면 빈 사전.
    [이유] 이어 받기가 '이미 받은 것' 을 이 목록으로 판단한다."""
    entries: dict[str, tuple[int, str]] = {}
    if manifest_path.exists():
        with manifest_path.open(encoding="utf-8", newline="") as stream:
            for row in csv.DictReader(stream):
                entries[row["relative_path"]] = (int(row["size_bytes"]), row["sha256"])
    return entries


def write_manifest_entries(manifest_path: Path, rows: Iterable[tuple[str, int, str]]) -> int:
    """[쓰임] 체크섬 목록 CSV 에 (상대 경로, 크기, SHA-256) 줄을 더하거나 고친다.
    바뀐 줄 수를 돌려준다.
    [이유] 경로 순으로 정렬해 두 번 돌려도 같은 파일이 나온다."""
    entries = read_manifest(manifest_path)
    changed_count = 0
    for relative_path, size_bytes, sha256 in rows:
        entry = (size_bytes, sha256)
        if entries.get(relative_path) != entry:
            entries[relative_path] = entry
            changed_count += 1
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    lines = [",".join(MANIFEST_COLUMNS)]
    lines += [f"{path},{size},{sha}" for path, (size, sha) in sorted(entries.items())]
    write_text_atomic(manifest_path, "\n".join(lines) + "\n")
    return changed_count


def months_between(first_month: date, last_month: date) -> list[date]:
    """[쓰임] 두 달 사이(양끝 포함)의 매달 1 일 목록 — 달 단위로 여러 번 받을 때.
    [이유] 날짜가 15 일이어도 그 달 1 일로 맞춰, 같은 달을 두 번 받지 않게."""
    if last_month < first_month:
        raise ValueError(f"끝 달이 첫 달보다 앞이다: {first_month} > {last_month}")
    months: list[date] = []
    year, month = first_month.year, first_month.month
    while (year, month) <= (last_month.year, last_month.month):
        months.append(date(year, month, 1))
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return months
