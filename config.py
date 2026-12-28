# config.py
"""
Project Title: QDNA-ID: Quantum Device Native Authentication
Developed by: Osamah N. Neamah
Department of Mechatronic Engineering, Graduate Institute, Karabuk University, Karabuk, Turkey

One explicit device selection per schedule, shared by the dashboard sessions.
"""

import argparse
import logging
import os
import time
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from threading import Event, Lock

from apscheduler.schedulers.background import BackgroundScheduler
import devices
from challenge import MAX_SHOTS, MIN_SHOTS, run_session_on_hardware

logger = logging.getLogger("config")


@dataclass(frozen=True)
class Schedule:
    backends: tuple[str, ...]
    minutes: int
    seed: str
    shots: int = 1024
    mode: str = "batch"
    stagger: int = 30

    def __post_init__(self):
        if not self.backends or any(not name.strip() for name in self.backends):
            raise ValueError("请至少选择一台真机。")
        if len(set(self.backends)) != len(self.backends):
            raise ValueError("请勿重复选择同一台设备。")
        if not self.seed.strip():
            raise ValueError("请填写固定种子。")
        if self.minutes < 1 or self.stagger < 0:
            raise ValueError("采集间隔至少为 1 分钟，设备间隔不能为负数。")
        if not MIN_SHOTS <= self.shots <= MAX_SHOTS or self.mode not in ("batch", "per_circuit"):
            raise ValueError("采样次数或提交方式无效。")


class CollectionScheduler:
    def __init__(self):
        self._lock = Lock()
        self._scheduler = None
        self._job = None
        self._plan = None
        self._active = False
        self._current = None
        self._history = deque(maxlen=20)

    def start(self, plan: Schedule, *, immediate=False):
        with self._lock:
            if self._scheduler or self._active:
                raise RuntimeError("已有定时任务正在运行或收尾，请勿重复启动。")
            scheduler = BackgroundScheduler(timezone="UTC")
            stop = Event()
            first = datetime.now(timezone.utc)
            if not immediate:
                first += timedelta(minutes=plan.minutes)
            job = scheduler.add_job(self._dispatch, "interval", minutes=plan.minutes,
                                    args=(plan, stop), next_run_time=first,
                                    max_instances=1, coalesce=True, misfire_grace_time=60)
            scheduler.start()
            self._scheduler, self._job, self._plan, self._stop = scheduler, job, plan, stop

    def stop(self):
        with self._lock:
            scheduler = self._scheduler
            if scheduler is None:
                return
            self._stop.set()
            self._scheduler = self._job = None
        scheduler.shutdown(wait=False)

    def status(self):
        with self._lock:
            return dict(running=self._scheduler is not None, active=self._active,
                        current=self._current, plan=self._plan,
                        next_run=self._job.next_run_time if self._job else None,
                        history=list(self._history))

    def _dispatch(self, plan, stop):
        with self._lock:
            # An executor can still deliver a queued callback after shutdown.
            if stop.is_set() or self._active:
                return
            self._active = True
        try:
            for index, name in enumerate(plan.backends):
                if index and stop.wait(plan.stagger):
                    break
                with self._lock:
                    if stop.is_set():
                        break
                    self._current = name
                try:
                    result = run_session_on_hardware(backend=name, shots=plan.shots, seed=plan.seed,
                                                     submission_mode=plan.mode, stop_event=stop)
                    state, detail = "完成", result["raw"]["qdna_id"]
                except Exception as exc:
                    state, detail = "中断" if stop.is_set() else "失败", devices.safe_error(exc)
                    logger.error("%s: %s", name, detail)
                with self._lock:
                    self._current = None
                    self._history.appendleft({"时间（UTC）": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
                                              "设备": name, "状态": state, "会话编号或原因": detail})
        finally:
            with self._lock:
                self._active = False
                self._current = None


# Module state outlives Streamlit reruns and browser reconnects in the same process.
collector = CollectionScheduler()


def main():
    parser = argparse.ArgumentParser(description="在明确指定的本源真机上定时采集，启动后立即执行首轮。")
    parser.add_argument("--backend", action="append", help="指定设备，可重复传入。默认读取 QDNA_BACKEND。")
    parser.add_argument("--seed", default=os.getenv("QDNA_SEED") or "qdna-baseline-01")
    parser.add_argument("--submission-mode", choices=("batch", "per_circuit"), default="batch")
    args = parser.parse_args()
    names = args.backend or [os.getenv("QDNA_BACKEND", "")]
    try:
        plan = Schedule(tuple(name.strip() for name in names),
                        int(os.getenv("QDNA_RUN_INTERVAL_HOURS", "12")) * 60, args.seed,
                        int(os.getenv("QDNA_SHOTS", "1024")), args.submission_mode,
                        int(os.getenv("QDNA_STAGGER_SECONDS", "30")))
    except ValueError as exc:
        parser.error(str(exc))
    logging.basicConfig(level=logging.INFO)
    collector.start(plan, immediate=True)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        collector.stop()


if __name__ == "__main__":
    main()
