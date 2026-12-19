-- 두 번째 원천(코인 체결)을 걷어 내며 쓰지 않게 된 표를 지운다 (2026-12-19).
-- 003 · 005 파일은 저장소에서 뺐다 — 이미 적용한 DB 에서는 이 파일이 그 표를 치우고,
-- 새 DB 에서는 아무 일도 하지 않는다. 적용한 파일을 고치지 않고 새 번호로 바꾼다는 약속을 지킨다.
DROP VIEW IF EXISTS reconcile_daily_latest;
DROP TABLE IF EXISTS reconcile_minutes;
DROP TABLE IF EXISTS reconcile_daily;
DROP TABLE IF EXISTS gold_bars_1m;
