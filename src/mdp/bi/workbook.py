"""``python -m mdp.bi.workbook`` — 통합 문서 ``tableau/mdp.twb`` 를 만든다 (ADR 0015).

언제 쓰나: 집계 CSV(:mod:`mdp.bi.tableau_export`)를 만든 뒤, 대시보드 3 개가 든 Tableau 통합
문서가 필요할 때.
          ``tableau/mdp.twb`` 는 손으로 고치지 않고 이 파일을 고쳐서 다시 만든다.
읽고 쓰는 것: 읽기 — ``tableau/data/manifest.json``(캡션에 넣을 숫자). 쓰기 — ``tableau/mdp.twb``
하나.

[이유] 통합 문서 XML 은 길고 같은 모양이 되풀이된다(데이터 소스 9, 시트 12, 대시보드 3). 손으로
고치면 시트마다
       어긋나므로, 시트 정의(열, 행, 색, 계산 필드)를 데이터로 두고 XML 은 한 곳에서 만든다. 계산
       필드 식은
       :mod:`mdp.bi.formulas` 의 것을 그대로 쓴다 — 내보내기가 정답지와 맞춘 식과 같은 문자열이다.
       CSV 는 ``<twb 폴더>/data`` 를 가리킨다(패키지 도구는 ``Data/mdp`` 로 바꿔 담는다).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from mdp.bi import formulas
from mdp.bi.tableau_export import DEFAULT_OUT, MODEL_LABELS, REPO_ROOT

__all__ = ["SHEETS", "SOURCES", "build_workbook", "main"]

TWB_PATH: Final = REPO_ROOT / "tableau" / "mdp.twb"
VERSION: Final = "18.1"
SOURCE_BUILD: Final = "0.0.0 (0000.25.1024.2150)"
DASHBOARD_WIDTH: Final = 1200
DASHBOARD_HEIGHT: Final = 800
PERCENT: Final = "p0.0%"

# 색은 이름마다 하나로 고정한다(대시보드 3 개에서 같은 뜻은 같은 색). 색각 이상에서도 구분되는
# 파랑, 주황, 회색.
COLOR_MODEL: Final = "#1b6ca8"
COLOR_EWMA: Final = "#e08a1e"
COLOR_PRIOR: Final = "#7f7f7f"
COLOR_ALL: Final = "#7f7f7f"
COLOR_SURVIVORS: Final = "#1b6ca8"
PALETTES: Final = {
    "model": {
        MODEL_LABELS["model"]: COLOR_MODEL,
        MODEL_LABELS["ewma"]: COLOR_EWMA,
        MODEL_LABELS["prior_20d"]: COLOR_PRIOR,
    },
    "baseline": {MODEL_LABELS["ewma"]: COLOR_EWMA, MODEL_LABELS["prior_20d"]: COLOR_PRIOR},
    "group": {"전체 종목": COLOR_ALL, "생존 종목": COLOR_SURVIVORS},
}
BAR_COLOR: Final = COLOR_MODEL
DASHBOARD_NAMES: Final = ("생존 편향 분석", "변동성 예측 평가", "데이터 품질")


@dataclass(frozen=True)
class Col:
    """[쓰임] CSV 열 하나 — 이름, 자료형, 역할."""

    name: str
    datatype: str  # string, integer, real
    role: str  # dimension, measure
    caption: str | None = None
    ordinal_dim: bool = False  # 정수 열을 ordinal 차원(연도 등)으로
    fmt: str | None = None

    @property
    def type(self) -> str:
        if self.role == "measure":
            return "quantitative"
        return "ordinal" if self.ordinal_dim else "nominal"


@dataclass(frozen=True)
class Calc:
    """[쓰임] 계산 필드 — :mod:`mdp.bi.formulas` 의 식을 그대로 넣는다. ``aggregate`` 는 식 안에
    SUM 이 있는지."""

    key: str
    caption: str
    formula: str
    fmt: str
    aggregate: bool = True

    @property
    def name(self) -> str:
        digest = hashlib.sha1(self.key.encode()).hexdigest()
        return f"Calculation_{int(digest[:15], 16) % 10**16:016d}"


@dataclass(frozen=True)
class Source:
    """[쓰임] CSV 한 장 = 데이터 소스 하나."""

    csv: str
    caption: str
    cols: tuple[Col, ...]
    calcs: tuple[Calc, ...] = ()

    @property
    def ds_name(self) -> str:
        digest = hashlib.sha1(self.csv.encode()).hexdigest()
        return f"federated.{digest[:28]}"

    @property
    def conn_name(self) -> str:
        digest = hashlib.sha1(("c" + self.csv).encode()).hexdigest()
        return f"textscan.{digest[:28]}"

    def col(self, name: str) -> Col:
        return next(c for c in self.cols if c.name == name)

    def calc(self, key: str) -> Calc:
        return next(c for c in self.calcs if c.key == key)


@dataclass(frozen=True)
class Ref:
    """[쓰임] 선반에 놓는 필드 — ``dim`` 차원, ``sum`` 합계, ``calc`` 계산 필드."""

    kind: str
    key: str


def dim(name: str) -> Ref:
    return Ref("dim", name)


def total(name: str) -> Ref:
    return Ref("sum", name)


def calc(key: str) -> Ref:
    return Ref("calc", key)


@dataclass(frozen=True)
class Sheet:
    """[쓰임] 시트 하나 — 표시 방식(mark), 열, 행, 색, 한 줄 제목."""

    name: str
    title: str
    source: str  # Source.csv
    mark: str  # Line, Bar
    cols: tuple[Ref, ...]
    rows: tuple[Ref, ...]
    color: str | None = None  # 색을 나눌 차원 열
    palette: str | None = None  # PALETTES 의 키
    labels: bool = False
    sort_desc: bool = False
    horizontal: bool = False
    extra: dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------- 데이터 소스
SOURCES: Final[tuple[Source, ...]] = (
    Source(
        "survivorship_yearly",
        "생존 편향 해마다",
        (
            Col("year", "integer", "dimension", "연도", ordinal_dim=True),
            Col("members_at_start", "integer", "measure", "연초 종목 수"),
            Col("delisted_in_year", "integer", "measure", "상장폐지 수"),
            Col("survivors", "integer", "measure", "생존 종목 수"),
            Col("excluded_tiny_price", "integer", "measure"),
            Col("mean_return_all", "real", "measure", "전체 평균 수익률", fmt=PERCENT),
            Col("mean_return_survivors", "real", "measure", "생존 평균 수익률", fmt=PERCENT),
            Col("median_return_all", "real", "measure", "전체 중앙 수익률", fmt=PERCENT),
            Col("median_return_survivors", "real", "measure", "생존 중앙 수익률", fmt=PERCENT),
            Col("survivorship_bias", "real", "measure", "생존 편향(Gold)", fmt=PERCENT),
        ),
        (Calc("bias", "생존 편향(%p)", formulas.TABLEAU_BIAS, PERCENT, aggregate=False),),
    ),
    Source(
        "survivorship_returns",
        "수익률 전체 대 생존",
        (
            Col("year", "integer", "dimension", "연도", ordinal_dim=True),
            Col("group", "string", "dimension", "종목 묶음"),
            Col("mean_return", "real", "measure", "평균 수익률", fmt=PERCENT),
            Col("median_return", "real", "measure", "중앙 수익률", fmt=PERCENT),
        ),
    ),
    Source(
        "vol_month",
        "변동성 평가 월별",
        (
            Col("month", "string", "dimension", "월"),
            Col("model", "string", "dimension", "모델"),
            Col("n_rows", "integer", "measure"),
            Col("sum_sq_err", "real", "measure"),
            Col("sum_abs_err", "real", "measure"),
        ),
        (
            Calc("rmse", "RMSE", formulas.TABLEAU_RMSE, "n0.000"),
            Calc("mae", "MAE", formulas.TABLEAU_MAE, "n0.000"),
        ),
    ),
    Source(
        "vol_bucket",
        "변동성 평가 분위별",
        (
            Col("bucket", "string", "dimension", "실현 변동성 분위"),
            Col("model", "string", "dimension", "모델"),
            Col("n_rows", "integer", "measure"),
            Col("sum_sq_err", "real", "measure"),
            Col("sum_abs_err", "real", "measure"),
        ),
        (
            Calc("rmse", "RMSE", formulas.TABLEAU_RMSE, "n0.000"),
            Calc("mae", "MAE", formulas.TABLEAU_MAE, "n0.000"),
        ),
    ),
    Source(
        "vol_gain_month",
        "RMSE 개선율 월별",
        (
            Col("month", "string", "dimension", "월"),
            Col("baseline", "string", "dimension", "기준 모델"),
            Col("n_rows", "integer", "measure"),
            Col("sum_sq_err_model", "real", "measure"),
            Col("sum_sq_err_base", "real", "measure"),
        ),
        (Calc("gain", "RMSE 개선율", formulas.TABLEAU_GAIN_RMSE, PERCENT),),
    ),
    Source(
        "vol_gain_bucket",
        "RMSE 개선율 분위별",
        (
            Col("bucket", "string", "dimension", "실현 변동성 분위"),
            Col("baseline", "string", "dimension", "기준 모델"),
            Col("n_rows", "integer", "measure"),
            Col("sum_sq_err_model", "real", "measure"),
            Col("sum_sq_err_base", "real", "measure"),
        ),
        (Calc("gain", "RMSE 개선율", formulas.TABLEAU_GAIN_RMSE, PERCENT),),
    ),
    Source(
        "job_runs",
        "작업 실행 기록",
        (
            Col("job", "string", "dimension", "작업"),
            Col("runs", "integer", "measure", "실행 수"),
            Col("succeeded", "integer", "measure"),
            Col("failed", "integer", "measure"),
            Col("running", "integer", "measure"),
            Col("succeeded_seconds", "real", "measure"),
        ),
        (
            Calc("success", "성공률", formulas.TABLEAU_SUCCESS_RATE, PERCENT),
            Calc("seconds", "평균 걸린 시간(초)", formulas.TABLEAU_AVG_SECONDS, "n#,##0.0"),
        ),
    ),
    Source(
        "recon_result",
        "분봉 일봉 대사 결과",
        (
            Col("month", "string", "dimension", "월"),
            Col("result", "string", "dimension"),
            Col("result_label", "string", "dimension", "대사 결과"),
            Col("n_days", "integer", "measure", "종목별 날 수", fmt="n#,##0"),
        ),
    ),
    Source(
        "source_check",
        "두 출처 종가 대조",
        (
            Col("year", "integer", "dimension", "연도", ordinal_dim=True),
            Col("n_days", "integer", "measure", "비교한 날"),
            Col("matched", "integer", "measure", "종가가 같은 날"),
            Col("volume_matched", "integer", "measure"),
            Col("close_rounded", "integer", "measure"),
            Col("volume_rounded", "integer", "measure"),
        ),
        (Calc("match", "종가 일치율", formulas.TABLEAU_MATCH_RATE, "p0%"),),
    ),
)


# ---------------------------------------------------------------- 시트 12 개
SHEETS: Final[tuple[Sheet, ...]] = (
    Sheet(
        "생존_평균수익률",
        "평균 수익률, 전체 종목 대 생존 종목",
        "survivorship_returns",
        "Line",
        (dim("year"),),
        (total("mean_return"),),
        color="group",
        palette="group",
    ),
    Sheet(
        "생존_중앙수익률",
        "중앙 수익률, 전체 종목 대 생존 종목",
        "survivorship_returns",
        "Line",
        (dim("year"),),
        (total("median_return"),),
        color="group",
        palette="group",
    ),
    Sheet(
        "생존_편향",
        "생존 편향(생존 평균 − 전체 평균, %p)",
        "survivorship_yearly",
        "Bar",
        (dim("year"),),
        (calc("bias"),),
        labels=True,
    ),
    Sheet(
        "생존_상장폐지",
        "그 해 상장폐지 종목 수",
        "survivorship_yearly",
        "Bar",
        (dim("year"),),
        (total("delisted_in_year"),),
        labels=True,
    ),
    Sheet(
        "변동성_RMSE_월별",
        "RMSE, 월별 (낮을수록 좋음)",
        "vol_month",
        "Line",
        (dim("month"),),
        (calc("rmse"),),
        color="model",
        palette="model",
    ),
    Sheet(
        "변동성_MAE_월별",
        "MAE, 월별 (낮을수록 좋음)",
        "vol_month",
        "Line",
        (dim("month"),),
        (calc("mae"),),
        color="model",
        palette="model",
    ),
    Sheet(
        "변동성_개선율_월별",
        "RMSE 개선율, 월별 (기준 모델 대비)",
        "vol_gain_month",
        "Line",
        (dim("month"),),
        (calc("gain"),),
        color="baseline",
        palette="baseline",
    ),
    Sheet(
        "변동성_개선율_분위별",
        "RMSE 개선율, 실현 변동성 분위별",
        "vol_gain_bucket",
        "Bar",
        (dim("bucket"), dim("baseline")),
        (calc("gain"),),
        color="baseline",
        palette="baseline",
        labels=True,
    ),
    Sheet(
        "변동성_RMSE_분위별",
        "RMSE, 실현 변동성 분위별",
        "vol_bucket",
        "Bar",
        (dim("bucket"), dim("model")),
        (calc("rmse"),),
        color="model",
        palette="model",
        labels=True,
    ),
    Sheet(
        "변동성_MAE_분위별",
        "MAE, 실현 변동성 분위별",
        "vol_bucket",
        "Bar",
        (dim("bucket"), dim("model")),
        (calc("mae"),),
        color="model",
        palette="model",
        labels=True,
    ),
    Sheet(
        "품질_작업_성공률",
        "작업별 성공률 (성공 / 성공 + 실패)",
        "job_runs",
        "Bar",
        (calc("success"),),
        (dim("job"),),
        labels=True,
        horizontal=True,
    ),
    Sheet(
        "품질_작업_시간",
        "작업별 평균 걸린 시간(초), 성공한 실행",
        "job_runs",
        "Bar",
        (calc("seconds"),),
        (dim("job"),),
        labels=True,
        horizontal=True,
    ),
    Sheet(
        "품질_대사_결과",
        "분봉 ↔ 일봉 대사 결과 분포 (종목별 날)",
        "recon_result",
        "Bar",
        (total("n_days"),),
        (dim("result_label"),),
        labels=True,
        sort_desc=True,
        horizontal=True,
    ),
    Sheet(
        "품질_종가_일치율",
        "두 출처 종가 일치율, 연도별",
        "source_check",
        "Bar",
        (dim("year"),),
        (calc("match"),),
        labels=True,
    ),
)


@dataclass(frozen=True)
class Layout:
    """[쓰임] 대시보드 배치 — 시트 이름을 줄마다 둘씩, 위쪽에 둘 범례(시트, 색 열) 하나."""

    grid: tuple[tuple[str, ...], ...]
    legend: tuple[str, str] | None


LAYOUTS: Final[dict[str, Layout]] = {
    "생존 편향 분석": Layout(
        (("생존_평균수익률", "생존_중앙수익률"), ("생존_편향", "생존_상장폐지")),
        ("생존_평균수익률", "group"),
    ),
    "변동성 예측 평가": Layout(
        (
            ("변동성_RMSE_월별", "변동성_MAE_월별"),
            ("변동성_개선율_월별", "변동성_개선율_분위별"),
            ("변동성_RMSE_분위별", "변동성_MAE_분위별"),
        ),
        ("변동성_RMSE_월별", "model"),
    ),
    "데이터 품질": Layout(
        (("품질_작업_성공률", "품질_작업_시간"), ("품질_대사_결과", "품질_종가_일치율")),
        None,
    ),
}


def _captions(manifest: dict[str, Any]) -> dict[str, str]:
    """[쓰임] 대시보드마다 한 줄 설명 — 숫자는 내보내기가 남긴 ``manifest.json`` 에서
    읽는다(손으로 적지 않는다)."""
    s = manifest["sections"]
    surv, quality, vol = s["survivorship"], s["quality"], s["vol"]
    rmse = vol["rmse"]
    return {
        "생존 편향 분석": (
            f"유가증권시장 보통주 {surv['years'][0]} ~ {surv['years'][1]}년, 상장폐지 종목 포함. "
            "생존 편향 = 생존 종목 평균 − 전체 종목 평균, 연도별 집계"
        ),
        "변동성 예측 평가": (
            f"시험 구간 {vol['test_start']} ~ {vol['test_end']}, {vol['test_rows']:,} 줄. "
            f"RMSE 모델 {rmse['model']:.4f}, EWMA {rmse['ewma']:.4f}, "
            f"직전 20일 {rmse['prior_20d']:.4f}. "
            "분위는 실현 변동성 5 등분"
        ),
        "데이터 품질": (
            f"실행 기록 {quality['pipeline_runs']} 건, 대사 {quality['recon_days']} 종목별 날, "
            f"두 출처 종가 비교 {quality['source_check_days']:,} 종목별 날. 모두 집계 값"
        ),
    }


# ---------------------------------------------------------------- XML 만들기
def _el(
    parent: ET.Element, tag: str, attrs: dict[str, str] | None = None, **named: str
) -> ET.Element:
    """[쓰임] 자식 요소 하나. ``class`` 처럼 파이썬 예약어인 속성 이름은 ``attrs`` 사전으로 준다."""
    return ET.SubElement(parent, tag, {**(attrs or {}), **named})


REMOTE_TYPE: Final = {"string": "129", "integer": "20", "real": "5"}
AGGREGATION: Final = {"string": "Count", "integer": "Sum", "real": "Sum"}


def _datasource(parent: ET.Element, src: Source, directory: str) -> None:
    ds = _el(parent, "datasource", caption=src.caption, inline="true", name=src.ds_name)
    ds.set("version", VERSION)
    connection = _el(ds, "connection", {"class": "federated"})
    named = _el(_el(connection, "named-connections"), "named-connection")
    named.set("caption", src.caption)
    named.set("name", src.conn_name)
    inner = _el(named, "connection", {"class": "textscan"})
    inner.set("directory", directory)
    inner.set("filename", f"{src.csv}.csv")
    inner.set("password", "")
    inner.set("server", "")
    relation = _el(connection, "relation")
    relation.set("connection", src.conn_name)
    relation.set("name", f"{src.csv}.csv")
    relation.set("table", f"[{src.csv}#csv]")
    relation.set("type", "table")
    columns = _el(relation, "columns")
    columns.set("character-set", "UTF-8")
    columns.set("header", "yes")
    columns.set("locale", "en_US")
    columns.set("separator", ",")
    for i, col in enumerate(src.cols):
        item = _el(columns, "column")
        item.set("datatype", col.datatype)
        item.set("name", col.name)
        item.set("ordinal", str(i))
    records = _el(connection, "metadata-records")
    capability = _el(records, "metadata-record", {"class": "capability"})
    for tag, text in (
        ("remote-name", ""),
        ("remote-type", "0"),
        ("parent-name", f"[{src.csv}.csv]"),
        ("remote-alias", ""),
        ("aggregation", "Count"),
        ("contains-null", "true"),
    ):
        _el(capability, tag).text = text
    attributes = _el(capability, "attributes")
    for key, value in (
        ("character-set", '"UTF-8"'),
        ("collation", '"en_US"'),
        ("field-delimiter", '","'),
        ("header-row", '"true"'),
        ("locale", '"en_US"'),
        ("single-char", '""'),
    ):
        attribute = _el(attributes, "attribute", datatype="string", name=key)
        attribute.text = value
    for i, col in enumerate(src.cols):
        record = _el(records, "metadata-record", {"class": "column"})
        for tag, text in (
            ("remote-name", col.name),
            ("remote-type", REMOTE_TYPE[col.datatype]),
            ("local-name", f"[{col.name}]"),
            ("parent-name", f"[{src.csv}.csv]"),
            ("remote-alias", col.name),
            ("ordinal", str(i)),
            ("local-type", col.datatype),
            ("aggregation", AGGREGATION[col.datatype]),
        ):
            _el(record, tag).text = text
        if col.datatype == "string":
            _el(record, "scale").text = "1"
            _el(record, "width").text = "1073741823"
        _el(record, "contains-null").text = "true"
        if col.datatype == "string":
            _el(record, "collation", flag="0", name="LEN_RUS")
    _el(ds, "aliases", enabled="yes")
    for source_col in src.cols:
        _column_def(ds, source_col)
    for source_calc in src.calcs:
        _calc_def(ds, source_calc)
    _palette_style(ds, src)


def _palette_style(ds: ET.Element, src: Source) -> None:
    """[쓰임] 이 데이터 소스를 쓰는 시트의 색 열마다 값별 색을 고정한다. 색 지정은 데이터 소스의
    ``style`` 에 둔다(시트 안에 두면 Tableau 가 무시한다 — 2026.3 에서 확인)."""
    wanted = {(sheet.color, sheet.palette) for sheet in SHEETS if sheet.source == src.csv}
    pairs = sorted((c, p) for c, p in wanted if c and p)
    if not pairs:
        return
    for color_col, _ in pairs:
        _, _, name, kind = _instance(src, dim(color_col))
        instance = _el(
            ds,
            "column-instance",
            {"column": f"[{color_col}]", "derivation": "None", "name": f"[{name}]"},
        )
        instance.set("pivot", "key")
        instance.set("type", kind)
    rule = _el(_el(ds, "style"), "style-rule", element="mark")
    for color_col, palette in pairs:
        enc = _el(rule, "encoding", attr="color", type="palette")
        enc.set("field", f"[{_color_instance(src, color_col)}]")
        for label, color in PALETTES[palette].items():
            _el(_el(enc, "map", to=color), "bucket").text = f'"{label}"'


def _column_def(parent: ET.Element, col: Col) -> ET.Element:
    element = _el(parent, "column")
    if col.caption:
        element.set("caption", col.caption)
    element.set("datatype", col.datatype)
    if col.fmt:
        element.set("default-format", col.fmt)
    element.set("name", f"[{col.name}]")
    element.set("role", col.role)
    element.set("type", col.type)
    return element


def _calc_def(parent: ET.Element, item: Calc) -> None:
    element = _el(parent, "column")
    element.set("caption", item.caption)
    element.set("datatype", "real")
    element.set("default-format", item.fmt)
    element.set("name", f"[{item.name}]")
    element.set("role", "measure")
    element.set("type", "quantitative")
    calculation = _el(element, "calculation", {"class": "tableau"})
    calculation.set("formula", item.formula)


def _instance(src: Source, ref: Ref) -> tuple[str, str, str, str]:
    """[쓰임] 선반 필드 → (원래 열 이름, 파생, 인스턴스 이름, 형태)."""
    if ref.kind == "dim":
        col = src.col(ref.key)
        suffix = "ok" if col.type == "ordinal" else "nk"
        return col.name, "None", f"none:{col.name}:{suffix}", col.type
    if ref.kind == "sum":
        return ref.key, "Sum", f"sum:{ref.key}:qk", "quantitative"
    item = src.calc(ref.key)
    if item.aggregate:
        return item.name, "User", f"usr:{item.name}:qk", "quantitative"
    return item.name, "Sum", f"sum:{item.name}:qk", "quantitative"


def _color_instance(src: Source, name: str) -> str:
    return _instance(src, dim(name))[2]


def _sheet_xml(parent: ET.Element, sheet: Sheet, src: Source) -> None:
    ws = _el(parent, "worksheet", name=sheet.name)
    layout = _el(ws, "layout-options")
    run = _el(_el(_el(layout, "title"), "formatted-text"), "run")
    run.set("fontsize", "11")
    run.text = sheet.title
    table = _el(ws, "table")
    view = _el(table, "view")
    _el(_el(view, "datasources"), "datasource", caption=src.caption, name=src.ds_name)
    deps = _el(view, "datasource-dependencies", datasource=src.ds_name)

    refs: list[Ref] = [*sheet.cols, *sheet.rows]
    if sheet.color:
        refs.append(dim(sheet.color))
    seen: set[str] = set()
    for ref in refs:
        base = _instance(src, ref)[0]
        if base in seen:
            continue
        seen.add(base)
        if ref.kind == "calc":
            _calc_def(deps, src.calc(ref.key))
        else:
            _column_def(deps, src.col(ref.key))
    done: set[str] = set()
    for ref in refs:
        base, derivation, name, kind = _instance(src, ref)
        if name in done:
            continue
        done.add(name)
        _el(
            deps,
            "column-instance",
            {"column": f"[{base}]", "derivation": derivation, "name": f"[{name}]"},
        ).attrib.update({"pivot": "key", "type": kind})
    if sheet.sort_desc:
        dimension = next(r for r in (*sheet.rows, *sheet.cols) if r.kind == "dim")
        measure = next(r for r in (*sheet.rows, *sheet.cols) if r.kind != "dim")
        _el(
            view,
            "sort",
            {
                "class": "computed",
                "column": f"[{src.ds_name}].[{_instance(src, dimension)[2]}]",
                "direction": "DESC",
                "using": f"[{src.ds_name}].[{_instance(src, measure)[2]}]",
            },
        )
    _el(view, "aggregation", value="true")

    style = _el(table, "style")
    if sheet.color and len(sheet.cols) > 1:
        label_rule = _el(style, "style-rule", element="label")
        field = f"[{src.ds_name}].[{_color_instance(src, sheet.color)}]"
        _el(label_rule, "format", attr="display", field=field, value="false")
    worksheet_rule = _el(style, "style-rule", element="worksheet")
    for scope in ("cols", "rows"):
        _el(worksheet_rule, "format", attr="display-field-labels", scope=scope, value="false")
    panes = _el(table, "panes")
    pane = _el(panes, "pane", {"selection-relaxation-option": "selection-relaxation-allow"})
    _el(_el(pane, "view"), "breakdown", value="auto")
    _el(pane, "mark", {"class": sheet.mark})
    encodings = _el(pane, "encodings")
    if sheet.color:
        _el(encodings, "color", column=f"[{src.ds_name}].[{_color_instance(src, sheet.color)}]")
    pane_style = _el(pane, "style")
    mark_style = _el(pane_style, "style-rule", element="mark")
    _el(mark_style, "format", attr="mark-labels-show", value="true" if sheet.labels else "false")
    _el(mark_style, "format", attr="mark-labels-cull", value="true")

    def shelf(refs_: Sequence[Ref]) -> str:
        parts = [f"[{src.ds_name}].[{_instance(src, r)[2]}]" for r in refs_]
        return parts[0] if len(parts) == 1 else "(" + " * ".join(parts) + ")"

    _el(table, "rows").text = shelf(sheet.rows)
    _el(table, "cols").text = shelf(sheet.cols)


def _zone(
    parent: ET.Element, ident: list[int], x: int, y: int, w: int, h: int, **attrs: str
) -> ET.Element:
    ident[0] += 1
    element = _el(parent, "zone")
    element.set("h", str(h))
    element.set("id", str(ident[0]))
    for key, value in attrs.items():
        element.set(key.replace("_", "-"), value)
    element.set("w", str(w))
    element.set("x", str(x))
    element.set("y", str(y))
    return element


def _dashboard_xml(
    parent: ET.Element,
    name: str,
    caption: str,
    sources: dict[str, Source],
    sheets: dict[str, Sheet],
) -> None:
    layout = LAYOUTS[name]
    board = _el(parent, "dashboard", name=name)
    options = _el(_el(_el(board, "layout-options"), "title"), "formatted-text")
    title = _el(options, "run")
    title.set("fontsize", "16")
    title.set("fontalignment", "0")
    title.text = name
    _el(
        board,
        "size",
        {
            "maxheight": str(DASHBOARD_HEIGHT),
            "maxwidth": str(DASHBOARD_WIDTH),
            "minheight": str(DASHBOARD_HEIGHT),
            "minwidth": str(DASHBOARD_WIDTH),
            "sizing-mode": "fixed",
        },
    )
    grid = layout.grid
    used = [sheets[s] for row in grid for s in row]
    boards = _el(board, "datasources")
    for src_name in dict.fromkeys(s.source for s in used):
        _el(boards, "datasource", caption=sources[src_name].caption, name=sources[src_name].ds_name)
    zones = _el(board, "zones")
    ident = [1]
    root = _el(zones, "zone")
    for key, value in (
        ("h", "100000"),
        ("id", "2"),
        ("type-v2", "layout-basic"),
        ("w", "100000"),
        ("x", "0"),
        ("y", "0"),
    ):
        root.set(key, value)
    head_h, cap_h = 6000, 4000
    body_h = 100000 - head_h - cap_h
    row_h = body_h // len(grid)
    legend = layout.legend
    title_w = 62000 if legend else 100000
    # 루트(layout-basic)의 자식은 떠 있는 칸이라 x, y, w, h 가 그대로 지켜진다.
    # 흐름 칸에 두면 Tableau 가 시트의 자연 너비로 줄 칸 너비를 다시 나눈다(2026.3 에서 확인).
    _zone(root, ident, 0, 0, title_w, head_h, type_v2="title")
    if legend:
        sheet_name, color_col = legend
        src = sources[sheets[sheet_name].source]
        _zone(
            root,
            ident,
            title_w,
            0,
            100000 - title_w,
            head_h,
            friendly_name="Color Legend",
            leg_item_layout="horz",
            name=sheet_name,
            pane_specification_id="0",
            param=f"[{src.ds_name}].[{_color_instance(src, color_col)}]",
            show_title="false",
            type_v2="color",
        )
    text = _zone(root, ident, 0, head_h, 100000, cap_h, type_v2="text")
    run = _el(_el(text, "formatted-text"), "run")
    run.set("fontalignment", "0")
    run.set("fontsize", "11")
    run.text = caption
    y = head_h + cap_h
    for row in grid:
        width = 100000 // len(row)
        for i, sheet_name in enumerate(row):
            _zone(root, ident, i * width, y, width, row_h, name=sheet_name)
        y += row_h


def _cards(window: ET.Element) -> None:
    """[쓰임] 숨긴 시트 창의 선반 배치 — 왼쪽(필터, 마크), 위쪽(열, 행, 제목)."""
    cards = _el(window, "cards")
    left = _el(_el(cards, "edge", name="left"), "strip", size="160")
    for kind in ("pages", "filters", "marks"):
        _el(left, "card", type=kind)
    top = _el(cards, "edge", name="top")
    for kind, size in (("columns", "2147483647"), ("rows", "2147483647"), ("title", "31")):
        _el(_el(top, "strip", size=size), "card", type=kind)


def build_workbook(manifest: dict[str, Any], directory: str = "data", active: int = 0) -> str:
    """[쓰임] 통합 문서 XML 글자를 돌려준다. ``directory`` 는 CSV 를 찾을 폴더(통합 문서 기준 상대
    경로)."""
    sources = {s.csv: s for s in SOURCES}
    sheets = {s.name: s for s in SHEETS}
    root = ET.Element("workbook")
    root.set("source-build", SOURCE_BUILD)
    root.set("source-platform", "win")
    root.set("version", VERSION)
    root.set("xmlns:user", "http://www.tableausoftware.com/xml/user")
    prefs = _el(root, "preferences")
    _el(prefs, "preference", name="ui.encoding.shelf.height", value="24")
    _el(prefs, "preference", name="ui.shelf.height", value="26")
    datasources = _el(root, "datasources")
    for src in SOURCES:
        _datasource(datasources, src, directory)
    worksheets = _el(root, "worksheets")
    for sheet in SHEETS:
        _sheet_xml(worksheets, sheet, sources[sheet.source])
    dashboards = _el(root, "dashboards")
    captions = _captions(manifest)
    for name in DASHBOARD_NAMES:
        _dashboard_xml(dashboards, name, captions[name], sources, sheets)
    windows = _el(root, "windows", {"source-height": "30"})
    order = [DASHBOARD_NAMES[active], *(n for i, n in enumerate(DASHBOARD_NAMES) if i != active)]
    for index, name in enumerate(order):
        window = _el(windows, "window", {"class": "dashboard"})
        if index == 0:
            window.set("maximized", "true")
        window.set("name", name)
        viewpoints = _el(window, "viewpoints")
        for sheet_name in dict.fromkeys(n for row in LAYOUTS[name].grid for n in row):
            viewpoint = _el(viewpoints, "viewpoint", name=sheet_name)
            _el(viewpoint, "zoom", type="entire-view")
        _el(window, "active", id="-1")
        device = _el(_el(window, "device-preview"), "device")
        device.set("is-portrait", "true")
        device.set("name", "Generic Phone")
        device.set("type", "Phone")
    for sheet in SHEETS:
        window = _el(windows, "window", {"class": "worksheet"})
        window.set("hidden", "true")
        window.set("name", sheet.name)
        _cards(window)
    ET.indent(root, space="  ")
    body = ET.tostring(root, encoding="unicode")
    return "<?xml version='1.0' encoding='utf-8' ?>\n\n" + body + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    """[쓰임] 명령줄 실행 — ``tableau/mdp.twb`` 를 쓴다."""
    parser = argparse.ArgumentParser(prog="python -m mdp.bi.workbook")
    parser.add_argument("--data", type=Path, default=DEFAULT_OUT, help="CSV, manifest.json 폴더")
    parser.add_argument("--out", type=Path, default=TWB_PATH)
    args = parser.parse_args(argv)
    manifest = json.loads((args.data / "manifest.json").read_text(encoding="utf-8"))
    directory = args.data.resolve().relative_to(args.out.resolve().parent).as_posix()
    args.out.write_text(build_workbook(manifest, directory), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
