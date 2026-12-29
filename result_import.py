"""Validate OriginQ exports against a local checkpoint, without cloud access."""

import hashlib
import json
from decimal import Decimal
from pathlib import Path

from origin_execution import normalize_counts


def _unique_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("JSON 存在重复字段。")
    return obj


def _counts(result, shots):
    if not isinstance(result, dict):
        raise ValueError("缺少子任务测量结果。")
    keys, values = result.get("key"), result.get("value")
    if (not isinstance(keys, list) or not isinstance(values, list) or not keys
            or len(keys) != len(values) or any(k not in ("00", "01", "10", "11") for k in keys)
            or len(set(keys)) != len(keys)):
        raise ValueError("测量态必须为不重复的二比特标签，且与测量值一一对应。")
    if any(type(x) not in (Decimal, int) or not Decimal(x).is_finite() for x in values):
        raise ValueError("测量值必须为有限数值。")
    if all(type(x) is int for x in values) and sum(values) == shots:
        counts, source = values, "manual_integer_counts"
    else:
        # The portal exports probabilities to seven decimal places. At <=1024
        # shots this tolerance is much smaller than half a count interval.
        counts, source = [], "manual_probability_counts"
        for value in values:
            if not 0 <= value <= 1:
                raise ValueError("概率超出范围或整数计数与 shots 不符。")
            scaled = Decimal(value) * shots
            count = round(scaled)
            if abs(scaled - count) > Decimal("0.0000001") * shots:
                raise ValueError("概率无法按检查点的 shots 唯一还原，请核对原始导出文件。")
            counts.append(count)
    return normalize_counts([dict(zip(keys, counts))], 1, shots)[0], source


def parse_export(data: bytes, pending: dict):
    if len(data) > 2_000_000:
        raise ValueError("任务结果文件不能超过 2 MB。")
    obj = json.loads(data.decode("utf-8-sig"), parse_float=Decimal, object_pairs_hook=_unique_object)
    if not isinstance(obj, dict) or obj.get("status") != "Completed":
        raise ValueError("仅支持本源量子已完成（Completed）的任务 JSON。")
    job_id = obj.get("taskId")
    ids = pending["job_ids"]
    if not isinstance(job_id, str) or not job_id or ids.count(job_id) != 1:
        raise ValueError(f"文件任务编号 {job_id} 与所选会话不匹配。")
    slot = ids.index(job_id)
    batch = pending["submission_mode"] == "batch"
    size = len(pending["circuits_originir"]) if batch else 1
    entries = obj.get("subTaskList")
    if not isinstance(entries, list) or len(entries) != size:
        raise ValueError(f"任务 {job_id} 应有 {size} 份子任务结果，请下载完整文件。")
    indexed = {entry.get("taskId"): entry for entry in entries if isinstance(entry, dict)}
    digest = hashlib.sha256(data).hexdigest()
    counts, tasks = [], []
    for index in range(size):
        sub_id = f"{job_id}#{index + 1}"
        if sub_id not in indexed:
            raise ValueError(f"子任务编号重复、缺失或不匹配，缺少 {sub_id}。")
        vector, source = _counts(indexed[sub_id].get("result"), pending["shots"])
        counts.append(vector)
        tasks.append({"job_id": job_id, "job_status": "FINISHED", "subtask_id": sub_id,
                      "circuit_index": index if batch else slot, "result_index": index,
                      "counts_source": source, "export_sha256": digest})
    return slot, {"counts": counts, "tasks": tasks}


def load_exports(path: Path, pending: dict):
    results = {}
    for file in path.glob("*.json"):
        slot, entry = parse_export(file.read_bytes(), pending)
        if slot in results:
            raise ValueError("同一任务存在多份补传文件。")
        results[slot] = entry
    return results


def combine_exports(pending, imports):
    ids = pending["job_ids"]
    if not all(ids) or set(imports) != set(range(len(ids))):
        raise ValueError("尚未收齐所有任务。")
    ordered = [imports[i] for i in range(len(ids))]
    tasks = [task for item in ordered for task in item["tasks"]]
    sources = {task["counts_source"] for task in tasks}
    execution = {"provider": "originq", "job_id": ids[0], "job_ids": ids,
                 "submission_mode": pending["submission_mode"], "job_status": "FINISHED",
                 "tasks": tasks, "physical_qubits_requested": pending["qubits"],
                 "bit_order": "c1c0", "result_origin": "manual_export",
                 "counts_source": next(iter(sources)) if len(sources) == 1 else "manual_mixed",
                 "missing_metadata": ["mapping_qprog", "mapping_qubit", "measure_qubits"]}
    if pending["submission_mode"] == "batch":
        execution["batch_size"] = len(tasks)
    return [vector for item in ordered for vector in item["counts"]], execution
