"""MDP 국내 주식 매일 — 그날 받기 → Silver → Silver 검산 → Gold → Gold 검산 → 스트림 봉, 대사,
복사 → 상태 화면 (K-6).

언제 도나:
- 예약: 평일 20:30 (한국 시각) — 장 후 시간외(~ 20:00)까지 끝난 뒤 그날을 돌린다.
  처음에는 꺼져 있다.
  휴장일이면 받기가 빈 날로 끝나고 나머지는 그대로 돈다(멱등).
- 수동: ``airflow dags trigger mdp_kr_daily -c '{"day": "2026-10-27"}'``.
  이미 받은 날을 다시 만들기만 하려면 ``"fetch": false``, 그날 스트림을 안 돌렸으면
  ``"reconcile": false``.

작업 (평소와 **같은 명령**을 부른다):

| 작업 | 어디서 | 명령 |
|---|---|---|
| ``bronze_holiday``, ``_daily``, ``_minute`` | Airflow 안 | ``bronze.kis --start D --end D`` |
| ``silver``, ``gold`` | Spark 컨테이너 | Bronze 전체로 표를 다시 만든다 |
| ``check_silver`` | Airflow 안 | DuckDB 로 Silver 검산 (실패하면 Gold 를 만들지 않음) |
| ``check_gold`` | Airflow 안 | DuckDB 로 Gold 재계산 (실패하면 대사, 복사로 가지 않음) |
| ``stream`` | Spark, compose 네트워크 | ``stream.kis_bars --finalize-date D`` (available-now) |
| ``reconcile`` | Spark 컨테이너 | ``reconcile.kis_daily --date D`` (스트림 봉 ↔ 배치 분봉) |
| ``serve`` | Airflow 안 | Gold → PostgreSQL 복사, 체크섬 |
| ``report`` | Airflow 안 | ``ui.report`` (상태 화면) |

[이유] 검산을 둘로 나눈 것: Silver 를 새로 만든 직후의 Gold 는 아직 전날까지라, 이때 Gold 까지
       맞대면 새 날이 들어올 때마다 실패한다. Silver 는 Gold 를 만들기 전에, Gold 는 만든 뒤에 본다.
       받기는 아직 받을 수 없는 단위가 있으면 종료 코드 2 로 실패해 30 분마다 다시 시도한다.
       ``fetch`` 가 꺼지면 종료 코드 99 로 '건너뜀' 이 되고, Silver 는 앞 작업이 실패만 아니면 돈다.
       스트림 봉, 대사는 그날 실시간 받기(``kis-capture``)가 돌았을 때만 뜻이 있어 따로 끌 수
       있게 했다 — 꺼도 복사, 상태 화면은 돈다. 스트림 봉은 원문 토픽에서 '그때까지 받은 것' 을
       한 번에 처리하고(``available-now``), 마감 봉처럼 워터마크가 닫지 못한 마지막 창은
       ``--finalize-date`` 가 확정한다(docs/SAMPLE.md).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import pendulum
from airflow.providers.standard.operators.bash import BashOperator
from airflow.providers.standard.operators.python import ShortCircuitOperator
from airflow.sdk import DAG, Param
from mdp_dag_common import spark_task

from mdp.orchestrate.window import mdp_kr_day

DAY = "{{ mdp_kr_day(params, logical_date) }}"
SKIP_FETCH = "{% if not params.fetch %}echo 'fetch=false - 받기 건너뜀'; exit 99; {% endif %}"
WAIT_FOR_DATA: dict[str, Any] = {"retries": 6, "retry_delay": timedelta(minutes=30)}
"""그날 자료가 다 나올 때까지 — 30 분마다, 최대 3 시간 (나오는 시각은 확인 필요)."""


def _bronze(kind: str, *, symbols: bool = True) -> BashOperator:
    """[쓰임] 그날 한 종류 받기 작업."""
    symbol_arg = " --symbols {{ params.symbols }}" if symbols else ""
    return BashOperator(
        task_id=f"bronze_{kind}",
        bash_command=(
            f"{SKIP_FETCH}python -m mdp.bronze.kis --kind {kind}{symbol_arg}"
            f" --start {DAY} --end {DAY} --require-all"
        ),
        **WAIT_FOR_DATA,
    )


def _reconcile_wanted(**context: Any) -> bool:
    """[쓰임] 매개변수 ``reconcile`` 이 켜졌을 때만 스트림 봉, 대사로 간다."""
    return bool(context["params"]["reconcile"])


with DAG(
    dag_id="mdp_kr_daily",
    description="국내 주식 그날 받기 → Silver → 검산 → Gold → 검산 → 대사, 복사 → 상태 화면",
    schedule="30 20 * * 1-5",
    start_date=datetime(2026, 12, 21, tzinfo=pendulum.timezone("Asia/Seoul")),
    catchup=False,
    max_active_runs=1,
    default_args={"retries": 2, "retry_delay": timedelta(minutes=5)},
    params={
        "day": Param("", type="string", description="YYYY-MM-DD (비우면 실행 시각의 한국 날짜)"),
        "symbols": Param("005930,000660,069500", type="string", description="쉼표로 — 받을 종목"),
        "fetch": Param(True, type="boolean", description="받기 (끄면 있는 Bronze 로만)"),
        "reconcile": Param(
            True, type="boolean", description="스트림 대사 (그날 스트림이 돌았을 때)"
        ),
    },
    user_defined_macros={"mdp_kr_day": mdp_kr_day},
    tags=["mdp", "kr"],
) as dag:
    bronze = [_bronze("holiday", symbols=False), _bronze("daily"), _bronze("minute")]
    silver = spark_task("silver", "python -m mdp.silver.kr_stocks", trigger_rule="none_failed")
    check_silver = BashOperator(
        task_id="check_silver", bash_command="python -m mdp.query.check_kr --layer silver"
    )
    gold = spark_task("gold", "python -m mdp.gold.kr_stocks")
    check_gold = BashOperator(
        task_id="check_gold", bash_command="python -m mdp.query.check_kr --layer gold"
    )
    want_reconcile = ShortCircuitOperator(
        task_id="want_reconcile",
        python_callable=_reconcile_wanted,
        ignore_downstream_trigger_rules=False,
    )
    stream = spark_task(
        "stream",
        "python -m mdp.stream.kis_bars --trigger available-now --checkpoint-name daily"
        f" --finalize-date {DAY}",
        kafka=True,
    )
    reconcile = spark_task("reconcile", f"python -m mdp.reconcile.kis_daily --date {DAY}")
    serve = BashOperator(task_id="serve", bash_command="python -m mdp.serve.kr_daily")
    report = BashOperator(
        task_id="report", bash_command="python -m mdp.ui.report", trigger_rule="none_failed"
    )

    bronze >> silver >> check_silver >> gold >> check_gold
    check_gold >> want_reconcile >> stream >> reconcile >> report
    check_gold >> serve >> report
