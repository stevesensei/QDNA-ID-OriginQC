"""Strict raw-count QCloud execution; no simulation or probability reconstruction."""

import math
import time
from numbers import Integral
from pyqpanda3.qcloud import DataBase, JobStatus, QCloudJob, QCloudOptions

import devices

RESULT_KEYS = ["probCount", "mappingQprog", "mappingQubit", "srcQubits", "targetCbits", "measureQubits"]
EXECUTION_OPTIONS = {"amend_flag": 0, "mapping": True, "optimization": False,
                     "use_cz_pattern": False, "is_prob_counts": False}


def normalize_counts(counts_list, expected: int, shots: int) -> list[dict[str, int]]:
    if len(counts_list) != expected:
        raise RuntimeError(f"Mismatched results: {len(counts_list)} for {expected} circuits.")
    out = []
    for counts in counts_list:
        normalized = {}
        for key, value in counts.items():
            key = str(key).strip()
            # Live 0.5.1 QPU responses can retain hex keys even with DataBase.Binary.
            if key.startswith("0x"):
                try:
                    outcome = int(key, 16)
                except ValueError:
                    raise RuntimeError(f"Invalid hexadecimal outcome: {key!r}") from None
                if not 0 <= outcome < 4:
                    raise RuntimeError(f"Outcome outside two-qubit register: {key!r}")
                key = f"{outcome:02b}"
            if not key or any(bit not in "01" for bit in key) or len(key) > 2:
                raise RuntimeError(f"Invalid two-qubit binary outcome: {key!r}")
            if isinstance(value, bool) or not isinstance(value, Integral) or value < 0:
                raise RuntimeError("QCloud did not return nonnegative integer raw counts.")
            key = key.zfill(2)
            normalized[key] = normalized.get(key, 0) + int(value)
        if sum(normalized.values()) != shots:
            raise RuntimeError("Raw count total differs from requested shots; refusing to fabricate counts.")
        out.append(normalized)
    return out


def wait_for_result(job, *, timeout=None, poll_interval=5, stop_event=None, imported=None):
    if timeout is not None and (not math.isfinite(timeout) or timeout <= 0):
        raise ValueError("timeout must be finite and positive")
    if not math.isfinite(poll_interval) or poll_interval <= 0:
        raise ValueError("poll_interval must be finite and positive")
    deadline = None if timeout is None else time.monotonic() + timeout
    while True:
        if imported and imported():
            raise InterruptedError("已收到手动补传结果，停止本地轮询。")
        result = job.query(keys=RESULT_KEYS)
        status = result.job_status()
        if status == JobStatus.FINISHED:
            return result
        if status == JobStatus.FAILED:
            raise RuntimeError(f"QCloud job {job.job_id()} failed: "
                               + devices.safe_error(RuntimeError(result.error_message())))
        if status not in (JobStatus.WAITING, JobStatus.COMPUTING, JobStatus.QUEUING):
            raise RuntimeError(f"QCloud job {job.job_id()} has unexpected status {status}.")
        remaining = poll_interval if deadline is None else deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError(f"QCloud job {job.job_id()} still pending; resume the saved job, do not resubmit.")
        delay = min(poll_interval, remaining)
        if stop_event is None:
            time.sleep(delay)
        else:
            if stop_event.wait(delay):
                raise InterruptedError("已停止本地等待，云端任务未取消，可通过检查点恢复。")


def _submit(backend, programs, shots, options, stop_event):
    if stop_event is not None and stop_event.is_set():
        raise InterruptedError("定时采集已停止，未提交后续任务。")
    return backend.run(programs, shots, options)


def execute(backend_name, circuits, shots, qubits, *, timeout=None, poll_interval=5,
            job_ids=None, on_submitted=None, stop_event=None, imports=None, imported=None):
    service = devices.get_runtime_service()
    saved_ids = list(job_ids or [None] * len(circuits))
    if len(saved_ids) != len(circuits):
        raise ValueError("Saved job IDs must align with the circuit list.")
    options = QCloudOptions(**EXECUTION_OPTIONS, specified_block=qubits)
    deadline = None if timeout is None else time.monotonic() + timeout
    counts, tasks = [], []
    # Explicit compatibility mode: each circuit has its own durable job ID.
    # Never invoke this as an automatic fallback from an incomplete batch.
    for index, circuit in enumerate(circuits):
        if imported and imported():
            raise InterruptedError("收到补传文件，停止后续提交。")
        if imports and index in imports:
            counts.extend(imports[index]["counts"])
            tasks.append(imports[index]["tasks"][0])
            continue
        remaining = None if deadline is None else deadline - time.monotonic()
        if remaining is not None and remaining <= 0:
            raise TimeoutError("Session polling deadline reached; resume saved circuit jobs.")
        if saved_ids[index]:
            job = QCloudJob(saved_ids[index])
        else:
            job = _submit(service.backend(backend_name), circuit.program, shots, options, stop_event)
            saved_ids[index] = job.job_id()
            if on_submitted:
                on_submitted(index, job.job_id())
        result = wait_for_result(job, timeout=remaining, poll_interval=poll_interval,
                                 stop_event=stop_event, imported=imported)
        counts.extend(normalize_counts(result.get_counts_list(DataBase.Binary), 1, shots))
        task = {"circuit_index": index, "job_id": job.job_id(), "job_status": "FINISHED"}
        for field in ("mapping_qprog", "mapping_qubit", "src_qubits", "target_cbits", "measure_qubits"):
            try:
                task[field] = getattr(result, field)()
            except (IndexError, KeyError):
                task[field] = None
                task.setdefault("missing_metadata", []).append(field)
        tasks.append(task)
    metadata = {"provider": "originq", "job_id": saved_ids[0], "job_ids": saved_ids,
                "tasks": tasks, "job_status": "FINISHED", "submission_mode": "per_circuit",
                "physical_qubits_requested": qubits,
                "options": dict(EXECUTION_OPTIONS, specified_block=qubits),
                "bit_order": "c1c0", "counts_source": "raw_integer_counts"}
    if imports:
        metadata["counts_source"] = "mixed_cloud_and_manual"
    return counts, metadata


def execute_batch(backend_name, circuits, shots, qubits, *, timeout=None, poll_interval=5,
                  job_id=None, on_submitted=None, stop_event=None, imported=None):
    """One native cloud job for the entire ordered circuit list.

    Never retry a submission or fall back to per-circuit paid jobs. A successful
    cloud status alone is insufficient: every circuit must have its own counts.
    """
    if not circuits:
        raise ValueError("Cannot submit an empty circuit batch.")
    if ((timeout is not None and (not math.isfinite(timeout) or timeout <= 0))
            or not math.isfinite(poll_interval) or poll_interval <= 0):
        raise ValueError("timeout and poll_interval must be finite and positive")
    service = devices.get_runtime_service()
    if job_id:
        job = QCloudJob(job_id)
    else:
        options = QCloudOptions(**EXECUTION_OPTIONS, specified_block=qubits)
        job = _submit(service.backend(backend_name), [c.program for c in circuits], shots, options, stop_event)
        if on_submitted:
            on_submitted(0, job.job_id())
    result = wait_for_result(job, timeout=timeout, poll_interval=poll_interval,
                             stop_event=stop_event, imported=imported)
    returned = result.get_counts_list(DataBase.Binary)
    if len(returned) != len(circuits):
        raise RuntimeError(f"批量任务 {job.job_id()} 已结束，只收到 {len(returned)}/{len(circuits)} 份计数。"
                           "请在“结果补传”上传同一任务的完整 JSON。未补交付费任务。")
    counts = normalize_counts(returned, len(circuits), shots)
    batch_metadata = {}
    for field in ("mapping_qprog", "mapping_qubit", "src_qubits", "target_cbits", "measure_qubits"):
        try:
            batch_metadata[field] = getattr(result, field)()
        except (IndexError, KeyError):
            batch_metadata[field] = None
            batch_metadata.setdefault("missing_metadata", []).append(field)
    metadata = {"provider": "originq", "job_id": job.job_id(), "job_ids": [job.job_id()],
                "job_status": "FINISHED", "submission_mode": "batch", "batch_size": len(circuits),
                "tasks": [{"circuit_index": i, "result_index": i, "job_id": job.job_id(),
                           "job_status": "FINISHED"} for i in range(len(circuits))],
                "batch_metadata": batch_metadata, "physical_qubits_requested": qubits,
                "options": dict(EXECUTION_OPTIONS, specified_block=qubits),
                "bit_order": "c1c0", "counts_source": "raw_integer_counts"}
    return counts, metadata
