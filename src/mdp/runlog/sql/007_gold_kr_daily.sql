-- 조회용 국내 주식 하루 봉 (분봉으로 만든 하루 봉 · 일봉 대조). 원본은 Delta 표
-- gold/kr_daily_from_minutes 하나이고, 이것은 그 복사본이다 — BI · 대시보드 · SQL 분석이 읽는다.
-- mdp.serve.kr_daily 가 표 전체를 한 트랜잭션에서 지우고 다시 넣는다(멱등) — 직접 고치지 않는다.
CREATE TABLE gold_kr_daily (
    symbol                text           NOT NULL,
    trade_date            date           NOT NULL,
    m_open                numeric(18, 2) NOT NULL,   -- 분봉으로 만든 시가 (첫 정규 봉)
    m_high                numeric(18, 2) NOT NULL,
    m_low                 numeric(18, 2) NOT NULL,
    m_close               numeric(18, 2) NOT NULL,   -- 마감 동시호가 봉(없으면 마지막 정규 봉) 종가
    has_closing_bar       boolean        NOT NULL,
    m_volume              bigint         NOT NULL,   -- 분봉 거래량 합 (장 후 포함)
    m_after_hours_volume  bigint         NOT NULL,
    raw_open              numeric(18, 2),            -- 일봉 원주가 (없는 날은 NULL)
    raw_high              numeric(18, 2),
    raw_low               numeric(18, 2),
    raw_close             numeric(18, 2),
    raw_volume            bigint,
    adjusted_open         numeric(18, 2),            -- 일봉 수정주가
    adjusted_high         numeric(18, 2),
    adjusted_low          numeric(18, 2),
    adjusted_close        numeric(18, 2),
    adjusted_volume       bigint,
    result                text           NOT NULL
        CHECK (result IN ('match_raw', 'match_adjusted', 'no_closing_bar',
                          'price_basis_differs', 'no_daily', 'other')),
    volume_gap            bigint,                    -- 일봉 거래량 − 분봉 거래량 합
    gold_version          bigint         NOT NULL,   -- 복사한 Delta 표 버전 (계보)
    loaded_run_id         uuid           NOT NULL,   -- 복사한 작업 (pipeline_runs.run_id)
    PRIMARY KEY (symbol, trade_date),
    CHECK (m_low <= m_open AND m_low <= m_close AND m_high >= m_open AND m_high >= m_close)
);
