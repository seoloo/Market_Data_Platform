"""``python -m mdp.bi.package`` — Tableau Public 에 올릴 ``.twbx`` 를 만든다 (ADR 0015).

언제 쓰나: 집계 CSV(:mod:`mdp.bi.tableau_export`)를 만든 뒤, 통합 문서에 CSV 를 담아 한 파일로
묶을 때.
읽고 쓰는 것: 읽기 — ``tableau/data/*.csv``, ``manifest.json``. 쓰기 —
``tableau/dist/mdp.twbx``(Git 밖).

[이유] ``.twbx`` 는 누구나 내려받는 파일이다. 묶기 전에 (1) CSV 가 내보내기가 남긴 SHA-256 과
같은지,
       (2) 종목 코드, 가격 열이 없는지 다시 훑고(:func:`mdp.bi.tableau_export.guard_public`), (3)
       통합 문서가
       쓰는 CSV 외의 파일이 폴더에 섞이지 않았는지 본다. 하나라도 어긋나면 파일을 만들지 않는다.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import zipfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Final

from mdp.bi.tableau_export import (
    DEFAULT_OUT,
    REPO_ROOT,
    ExportError,
    GuardError,
    Table,
    guard_public,
)
from mdp.bi.workbook import SOURCES, Source, build_workbook

__all__ = ["PackageError", "build_package", "main"]

DIST_PATH: Final = REPO_ROOT / "tableau" / "dist" / "mdp.twbx"
PACKED_DIRECTORY: Final = "Data/mdp"
"""``.twbx`` 안에서 CSV 를 담는 폴더 — 통합 문서가 이 폴더를 가리키게 다시 만든다."""


class PackageError(ExportError):
    """[쓰임] CSV 가 내보내기가 남긴 것과 다르거나 공개 점검에 걸렸다 — 묶지 않는다."""


def _read_table(path: Path, source: Source) -> Table:
    """[쓰임] CSV 를 읽는다. 통합 문서가 숫자로 선언한 열은 숫자로 바꿔, 줄 수 같은 여섯 자리 수가
    종목 코드로 오해받지 않게 한다 — 글자 열만 종목 코드 모양을 검사한다."""
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle)
        columns = tuple(next(reader))
        numeric = {c.name for c in source.cols if c.datatype in ("integer", "real")}
        if set(columns) != {c.name for c in source.cols}:
            raise PackageError(f"{path.name}: 열이 통합 문서와 다르다: {columns}")
        rows: list[tuple[object, ...]] = [
            tuple(float(v) if name in numeric else v for name, v in zip(columns, row, strict=True))
            for row in reader
        ]
    return Table(path.stem, columns, rows)


def build_package(data: Path, out: Path) -> dict[str, Any]:
    """[쓰임] CSV 를 점검하고 ``out`` 에 ``.twbx`` 를 쓴다. 담은 파일과 크기를 돌려준다."""
    manifest = json.loads((data / "manifest.json").read_text(encoding="utf-8"))
    needed = [f"{s.csv}.csv" for s in SOURCES]
    present = sorted(p.name for p in data.glob("*.csv"))
    if present != sorted(needed):
        raise PackageError(f"CSV 목록이 통합 문서와 다르다: {present} != {sorted(needed)}")
    tables: list[Table] = []
    for name in needed:
        path = data / name
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        expected = manifest["files"][path.stem]["sha256"]
        if digest != expected:
            raise PackageError(f"{name} 이(가) 내보내기 뒤에 바뀌었다 (SHA-256 다름)")
        tables.append(_read_table(path, next(x for x in SOURCES if x.csv == path.stem)))
    try:
        guard_public(tables)
    except GuardError as exc:
        raise PackageError(str(exc)) from exc
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("mdp.twb", build_workbook(manifest, PACKED_DIRECTORY))
        for name in needed:
            archive.write(data / name, f"{PACKED_DIRECTORY}/{name}")
    return {"path": str(out), "bytes": out.stat().st_size, "files": needed}


def main(argv: Sequence[str] | None = None) -> int:
    """[쓰임] 명령줄 실행."""
    from mdp.logs import log_json, setup_cli_logging

    setup_cli_logging()
    parser = argparse.ArgumentParser(prog="python -m mdp.bi.package")
    parser.add_argument("--data", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--out", type=Path, default=DIST_PATH)
    args = parser.parse_args(argv)
    try:
        log_json(event="packaged", **build_package(args.data, args.out))
    except ExportError as exc:
        log_json(event="package_failed", reason=str(exc))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
