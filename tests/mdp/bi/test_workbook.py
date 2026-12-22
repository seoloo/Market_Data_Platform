"""통합 문서 생성, 패키지 도구 — XML 모양, 고정 크기, 공개 점검 (Tableau 없이)."""

from __future__ import annotations

import hashlib
import json
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import pytest

from mdp.bi import package
from mdp.bi.tableau_export import Table, write_csv
from mdp.bi.workbook import (
    DASHBOARD_HEIGHT,
    DASHBOARD_NAMES,
    DASHBOARD_WIDTH,
    LAYOUTS,
    SHEETS,
    SOURCES,
    build_workbook,
)

MANIFEST = {
    "sections": {
        "survivorship": {"years": [2008, 2025]},
        "quality": {"pipeline_runs": 26, "recon_days": 753, "source_check_days": 5724},
        "vol": {
            "test_start": "2023-10-23",
            "test_end": "2026-07-31",
            "test_rows": 514364,
            "rmse": {"model": 0.2338, "ewma": 0.2549, "prior_20d": 0.2763},
        },
    }
}


def _tree(directory: str = "data") -> ET.Element:
    return ET.fromstring(build_workbook(MANIFEST, directory).split("\n", 2)[2])


def test_workbook_is_well_formed_with_three_fixed_size_dashboards() -> None:
    root = _tree()
    boards = root.findall("./dashboards/dashboard")
    assert [b.get("name") for b in boards] == list(DASHBOARD_NAMES)
    for board in boards:
        size = board.find("size")
        assert size is not None
        assert size.get("sizing-mode") == "fixed"
        assert (size.get("minwidth"), size.get("minheight")) == (
            str(DASHBOARD_WIDTH),
            str(DASHBOARD_HEIGHT),
        )
        # 설명 문구는 한 줄 — 줄바꿈이 없다
        text = [z for z in board.iter("zone") if z.get("type-v2") == "text"]
        assert len(text) == 1
        assert "\n" not in "".join(text[0].itertext()).strip()


def test_every_dashboard_sheet_exists_and_dashboards_come_first_in_windows() -> None:
    root = _tree()
    sheet_names = {w.get("name") for w in root.findall("./worksheets/worksheet")}
    assert sheet_names == {s.name for s in SHEETS}
    for layout in LAYOUTS.values():
        for row in layout.grid:
            assert set(row) <= sheet_names
    windows = root.findall("./windows/window")
    assert [w.get("class") for w in windows[:3]] == ["dashboard"] * 3
    assert all(w.get("hidden") == "true" for w in windows[3:])


def test_csv_directory_follows_argument() -> None:
    for directory in ("data", "Data/mdp"):
        dirs = {
            c.get("directory")
            for c in _tree(directory).iter("connection")
            if c.get("class") == "textscan"
        }
        assert dirs == {directory}


def test_calculation_formulas_are_the_verified_ones() -> None:
    root = _tree()
    formulas_in_book = {c.get("formula") for c in root.iter("calculation")}
    for source in SOURCES:
        for item in source.calcs:
            assert item.formula in formulas_in_book


def test_caption_numbers_come_from_manifest() -> None:
    text = build_workbook(MANIFEST)
    assert "0.2338" in text
    assert "514,364" in text


def _write_data(folder: Path, symbol_leak: bool = False) -> None:
    folder.mkdir()
    manifest: dict[str, object] = {"files": {}}
    files: dict[str, object] = {}
    for source in SOURCES:
        rows: list[tuple[object, ...]] = [
            tuple(
                ("005930" if symbol_leak and c.datatype == "string" else 1)
                if c.datatype == "string" or c.datatype == "integer"
                else 1.5
                for c in source.cols
            )
        ]
        files[source.csv] = write_csv(
            Table(source.csv, tuple(c.name for c in source.cols), rows), folder
        )
    manifest["files"] = files
    (folder / "manifest.json").write_text(json.dumps({**MANIFEST, **manifest}), encoding="utf-8")


def test_package_contains_only_the_nine_csvs_and_relative_data_folder(tmp_path: Path) -> None:
    data = tmp_path / "data"
    _write_data(data)
    out = tmp_path / "dist" / "mdp.twbx"
    package.build_package(data, out)
    with zipfile.ZipFile(out) as archive:
        names = sorted(archive.namelist())
        twb = archive.read("mdp.twb").decode("utf-8")
    assert names == sorted(["mdp.twb", *(f"Data/mdp/{s.csv}.csv" for s in SOURCES)])
    assert 'directory="Data/mdp"' in twb


def test_package_refuses_changed_extra_or_symbol_files(tmp_path: Path) -> None:
    data = tmp_path / "data"
    _write_data(data)
    (data / "extra.csv").write_text("symbol\n005930\n", encoding="utf-8")
    with pytest.raises(package.PackageError, match="목록"):
        package.build_package(data, tmp_path / "a.twbx")
    (data / "extra.csv").unlink()
    first = data / f"{SOURCES[0].csv}.csv"
    first.write_bytes(first.read_bytes() + b"")
    first.write_text(first.read_text(encoding="utf-8-sig") + "\n", encoding="utf-8-sig")
    assert hashlib.sha256(first.read_bytes()).hexdigest()
    with pytest.raises(package.PackageError, match="SHA-256"):
        package.build_package(data, tmp_path / "b.twbx")
    leak = tmp_path / "leak"
    _write_data(leak, symbol_leak=True)
    with pytest.raises(package.PackageError, match="종목 코드"):
        package.build_package(leak, tmp_path / "c.twbx")
