"""rca/api/scheduler.py: uploads wait for answers, one at a time (step 33)."""

from __future__ import annotations

import threading
import time

import pytest

from rca.api.scheduler import Scheduler


def _in_thread(target) -> threading.Thread:
    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    return thread


def test_an_ingest_waits_for_the_answer_in_progress() -> None:
    scheduler = Scheduler()
    started = threading.Event()
    finish_answer = threading.Event()

    def answer() -> None:
        with scheduler.answering():
            finish_answer.wait(5)

    def ingest() -> None:
        with scheduler.ingesting():
            started.set()

    a = _in_thread(answer)
    time.sleep(0.05)
    i = _in_thread(ingest)
    assert not started.wait(0.2)  # still waiting for the answer
    finish_answer.set()
    assert started.wait(2)
    a.join(2), i.join(2)


def test_two_ingests_never_overlap() -> None:
    scheduler = Scheduler()
    running = 0
    most = 0
    lock = threading.Lock()

    def ingest() -> None:
        nonlocal running, most
        with scheduler.ingesting():
            with lock:
                running += 1
                most = max(most, running)
            time.sleep(0.05)
            with lock:
                running -= 1

    threads = [_in_thread(ingest) for _ in range(4)]
    for thread in threads:
        thread.join(5)
    assert most == 1


def test_a_stuck_answer_delays_an_ingest_only_up_to_the_limit() -> None:
    scheduler = Scheduler(max_wait_s=0.2)
    never = threading.Event()

    def stuck() -> None:
        with scheduler.answering():
            never.wait(10)

    _in_thread(stuck)
    time.sleep(0.05)
    start = time.perf_counter()
    with scheduler.ingesting():
        waited = time.perf_counter() - start
    assert 0.15 < waited < 2


def test_a_failed_answer_or_ingest_releases_its_turn() -> None:
    scheduler = Scheduler(max_wait_s=5)
    with pytest.raises(RuntimeError):
        with scheduler.answering():
            raise RuntimeError("model gone")
    with pytest.raises(ValueError):
        with scheduler.ingesting():
            raise ValueError("bad pdf")
    start = time.perf_counter()
    with scheduler.ingesting():
        pass
    assert time.perf_counter() - start < 0.5


def test_answers_do_not_wait_for_each_other_or_for_an_ingest() -> None:
    # Ollama already runs one generation at a time; the scheduler must not add a queue of its own.
    scheduler = Scheduler()
    with scheduler.ingesting():
        with scheduler.answering():
            with scheduler.answering():
                pass


def test_after_one_timed_out_wait_the_queue_does_not_wait_again_for_the_same_stuck_answer() -> None:
    # Review: each queued file waited the full limit again (20 files x 120 s behind a hung answer).
    scheduler = Scheduler(max_wait_s=0.2)
    never = threading.Event()

    def stuck() -> None:
        with scheduler.answering():
            never.wait(10)

    _in_thread(stuck)
    time.sleep(0.05)
    start = time.perf_counter()
    for _ in range(4):
        with scheduler.ingesting():
            pass
    assert time.perf_counter() - start < 0.5  # one wait, not four


def test_once_answers_finish_ingests_wait_for_the_next_answer_again() -> None:
    scheduler = Scheduler(max_wait_s=0.2)
    release = threading.Event()

    def answer(event: threading.Event) -> None:
        with scheduler.answering():
            event.wait(10)

    _in_thread(lambda: answer(release))
    time.sleep(0.05)
    with scheduler.ingesting():  # times out
        pass
    release.set()
    time.sleep(0.05)  # that answer ends: the next one is waited for again
    second = threading.Event()
    _in_thread(lambda: answer(second))
    time.sleep(0.05)
    start = time.perf_counter()
    with scheduler.ingesting():
        pass
    assert time.perf_counter() - start > 0.15
    second.set()


def test_a_full_queue_is_refused_instead_of_holding_a_server_thread() -> None:
    # Review: queued ingests each held one of the server's 40 threads; 45 starved /health.
    from rca.api.scheduler import IngestQueueFull

    scheduler = Scheduler(max_waiting=2)
    hold = threading.Event()
    inside = threading.Event()

    def first() -> None:
        with scheduler.ingesting():
            inside.set()
            hold.wait(5)

    def queued() -> None:
        with scheduler.ingesting():
            pass

    _in_thread(first)
    assert inside.wait(2)
    waiting = [_in_thread(queued) for _ in range(2)]
    time.sleep(0.1)
    with pytest.raises(IngestQueueFull):
        with scheduler.ingesting():
            pass
    hold.set()
    for thread in waiting:
        thread.join(2)
    with scheduler.ingesting():  # room again
        pass
