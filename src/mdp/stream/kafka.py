"""Kafka 보내는 쪽 공통 — 원문 토픽 만들기 · 한 건씩 보내고 세기.

언제 쓰나: 실시간 체결 받기(:mod:`mdp.stream.kis_produce`)와 샘플 재생(:mod:`mdp.sample.replay`)이
           원문 토픽에 쓸 때. Spark 이미지 안 · Kafka 와 같은 네트워크에서.
읽고 쓰는 것: Kafka 토픽(만들기 · 쓰기).

[이유] 받기와 재생이 같은 보내기 설정을 써야 '재생으로 증명한 것' 이 실시간에도 그대로 맞다.
"""

from __future__ import annotations

import time
from collections import Counter
from typing import Any, Final

from mdp.logs import log_json

__all__ = ["RETENTION_MS", "KafkaSender", "ensure_topic"]

RETENTION_MS: Final = 7 * 24 * 3600 * 1000
"""원문 토픽 보관 7 일 — 장 마감 뒤 대사 · 다시 만들기에 넉넉하다."""


def _producer(bootstrap: str) -> Any:
    """[쓰임] Kafka 보내는 쪽 — 모든 복제본 확인(acks=all) · 같은 메시지 두 번 쓰기 방지
              (idempotence).
    [이유] 보내다 재시도해도 토픽에 두 번 들어가지 않게(재생 결함의 '중복' 과 헷갈리지 않게) 한다.
           20 ms 씩 모아 lz4 로 압축해 보낸다."""
    from confluent_kafka import Producer

    return Producer(
        {
            "bootstrap.servers": bootstrap,
            "acks": "all",
            "enable.idempotence": True,
            "linger.ms": 20,
            "compression.type": "lz4",
            "queue.buffering.max.messages": 500_000,
        }
    )


def ensure_topic(
    bootstrap: str, topic: str, *, fresh: bool, retention_ms: int = RETENTION_MS
) -> None:
    """[쓰임] 원문 토픽이 없으면 만든다(파티션 1 · 보관 ``retention_ms``, -1 은 무기한).
    ``fresh`` 면 지우고 새로 만든다.
    [이유] 파티션을 하나로 둬 받은 순서를 Kafka 가 지킨다(단일 PC 라 충분).
           처음부터 다시 할 때는 이전 재생이 섞이지 않게 비운다.
           보관 기간은 **메시지 시각** 기준이라, 지난 날을 그때 시각으로 재생하면 7 일 보관 토픽은
           곧 비워진다(샘플 재생에서 겪음)."""
    from confluent_kafka.admin import AdminClient, NewTopic

    admin = AdminClient({"bootstrap.servers": bootstrap})
    if fresh and topic in admin.list_topics(timeout=10).topics:
        for future in admin.delete_topics([topic]).values():
            future.result()
        for _ in range(50):  # 지우기는 비동기 — 사라질 때까지 기다린다
            if topic not in admin.list_topics(timeout=10).topics:
                break
            time.sleep(0.2)
    if topic in admin.list_topics(timeout=10).topics:
        return
    new = NewTopic(
        topic, num_partitions=1, replication_factor=1, config={"retention.ms": str(retention_ms)}
    )
    for future in admin.create_topics([new]).values():
        future.result()
    log_json(event="topic_created", topic=topic, retention_ms=retention_ms)


class KafkaSender:
    """[쓰임] Kafka 로 한 건씩 보내고 종류별로 센다. 실패가 하나라도 있으면 닫을 때 멈춘다."""

    def __init__(self, bootstrap: str, topic: str, source: str) -> None:
        self.producer = _producer(bootstrap)
        self.topic = topic
        self.headers = [("source", source.encode())]
        self.counts: Counter[str] = Counter()
        self.failed = 0

    def _on_delivery(self, err: Any, _msg: Any) -> None:
        if err is not None:
            self.failed += 1

    def send(self, key: str, payload: bytes, received_ms: int, kind: str) -> None:
        """[쓰임] 한 건 보내기 — 보낼 줄이 꽉 차면 비워질 때까지 기다렸다 다시."""
        while True:
            try:
                self.producer.produce(
                    self.topic,
                    value=payload,
                    key=key,
                    timestamp=received_ms,
                    headers=self.headers,
                    on_delivery=self._on_delivery,
                )
                break
            except BufferError:
                self.producer.poll(0.1)
        self.producer.poll(0)
        self.counts[kind] += 1

    def close(self) -> None:
        """[쓰임] 남은 것을 모두 보내고, 하나라도 실패했으면 멈춘다."""
        remaining = self.producer.flush(60)
        if remaining or self.failed:
            raise RuntimeError(f"Kafka 로 못 보낸 메시지: 남음 {remaining} · 실패 {self.failed}")
