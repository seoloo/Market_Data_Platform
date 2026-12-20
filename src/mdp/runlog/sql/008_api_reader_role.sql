-- 조회 API(mdp.api, ADR 0013)가 붙는 읽기 전용 역할. SELECT 만 되고, INSERT · UPDATE · DELETE · DDL 은 거부된다.
-- API 에 버그가 있어도 데이터를 망가뜨릴 수 없게 하기 위해서다. 이미 적용된 이 파일은 고치지 않는다.
--
-- 비밀번호: 마이그레이션을 돌리는 쪽이 환경 변수 MDP_API_PG_PASSWORD 를 세션 설정 mdp.reader_password 로
-- 넘긴다(mdp.runlog.migrate). 없으면 시연용 기본값 — docker-compose.yml 의 MDP_PG_PASSWORD 방식과 같다.
-- 이미 있는 역할의 비밀번호는 바꾸지 않는다(다시 돌려도 같은 결과).
DO $do$
DECLARE
    reader_password text := coalesce(
        nullif(current_setting('mdp.reader_password', true), ''), 'mdp_reader_local_only');
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'mdp_reader') THEN
        EXECUTE format('CREATE ROLE mdp_reader LOGIN PASSWORD %L', reader_password);
    END IF;
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO mdp_reader', current_database());
END
$do$;

-- 만든 사람이 아닌 읽는 사람이 기본값으로 쓰기 못 하게, 세션도 읽기 전용으로 시작한다.
ALTER ROLE mdp_reader SET default_transaction_read_only = on;

GRANT USAGE ON SCHEMA public TO mdp_reader;
-- API 가 읽는 표 둘만 — 다른 표(run_artifacts · schema_migrations)는 주지 않는다.
GRANT SELECT ON gold_kr_daily, pipeline_runs TO mdp_reader;
