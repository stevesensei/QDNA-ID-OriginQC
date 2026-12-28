"""QDNA-ID: native OriginQ real-hardware sessions and resumable cloud jobs.

Original QDNA-ID research and PoC: Osamah N. Neamah, Karabuk University.
"""

import argparse
import hashlib
import json
import logging
import math
import os
import platform
from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path
from typing import Optional
from uuid import uuid4

import devices
from circuits import generate_session_circuits
from origin_execution import execute, execute_batch
from seed import new_session_seed
from storage import store_raw, store_features, store_sign, base_paths, raw_sha256
from features import feature_vector_from_session
from crypto import (hmac_sha256, rsa_sign, public_key_fingerprint_sha256,
                    load_or_create_rsa_from_env, load_hmac_key)

logger = logging.getLogger("challenge")
MIN_SHOTS, MAX_SHOTS = 256, 1024
PROVENANCE_SPEC_VERSION = "3.0.0-originq"


def _runtime_versions() -> dict:
    out = {"python": platform.python_version()}
    for package in ("pyqpanda3", "numpy"):
        out[package] = version(package)
    return out


def _build_provenance(qdna_id, backend_name, shots, seed, execution, chip_snapshot) -> dict:
    basis = {"qdna_id": qdna_id, "seed": seed, "backend": backend_name,
             "shots": shots, "spec": PROVENANCE_SPEC_VERSION,
             "job_id": execution["job_id"]}
    return {"project_title": "QDNA-ID: Quantum Device Native Authentication",
            "developer": "Osamah N. Neamah", "project_namespace": devices.PROJECT_NAME,
            "connection": "QC_API", "channel": devices.active_channel(),
            "provider": "originq", "spec_version": PROVENANCE_SPEC_VERSION,
            "created_at_utc": datetime.strptime(qdna_id[6:20], "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc).isoformat(),
            "provenance_id": hashlib.sha256(json.dumps(basis, sort_keys=True).encode()).hexdigest(),
            "runtime": _runtime_versions(), "execution": execution,
            "chip_snapshot": chip_snapshot,
            "experiment": "public_poc_12_circuits",
            "attestation_scope": "CHSH correlation witness; not remote hardware certification"}


def _sign_payload(qdna_id: str, features: dict, raw_hash: str) -> dict:
    # Bind the raw counts, backend, source circuits and cloud job provenance as well as features.
    msg = json.dumps({"qdna_id": qdna_id, "features": features,
                      "raw_sha256": raw_hash}, sort_keys=True).encode()
    hkey = load_hmac_key()
    hmac_hex = hmac_sha256(hkey, msg).hex() if hkey else None
    priv, pub, meta = load_or_create_rsa_from_env()
    return {"raw_sha256": raw_hash, "hmac_sha256": hmac_hex,
            "rsa_sha256_hex": rsa_sign(priv, msg).hex(),
            "algorithms": {"hmac": "HMAC-SHA256" if hkey else None, "rsa": "RSA-PSS-SHA256"},
            "key_ids": {"hmac": (os.environ.get("QDNA_HMAC_KEY_ID")
                                  or "hmac-" + hashlib.sha256(hkey).hexdigest()[:16]) if hkey else None,
                        "rsa": os.environ.get("QDNA_RSA_KEY_ID")},
            "key_paths": {"private": meta.get("priv_path"), "public": meta.get("pub_path")},
            "pubkey_fingerprint_sha256": public_key_fingerprint_sha256(pub),
            "created_at_utc": datetime.now(timezone.utc).isoformat()}


def _chip_snapshot(chip) -> dict:
    return {"chip_id": chip.chip_id(), "num_qubits": chip.qubits_num(),
            "available_qubits": chip.available_qubits(), "topology": chip.get_chip_topology(),
            "basic_gates": chip.get_basic_gates(),
            "single_qubit_calibration": [
                {"qubit": q.get_qubit_id(), "t1": q.get_t1(), "t2": q.get_t2(),
                 "gate_fidelity": q.get_single_gate_fidelity(),
                 "readout_fidelity": q.get_readout_fidelity()}
                for q in chip.single_qubit_info()],
            "two_qubit_calibration": [{"qubits": q.get_qubits(), "fidelity": q.get_fidelity()}
                                      for q in chip.double_qubits_info()]}


def _save_checkpoint(path: Path, payload: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    temporary.replace(path)


def run_session_on_hardware(*, backend: Optional[str] = None, shots: int = 1024,
                            qubits=None, timeout: float = 1800, poll_interval: float = 5,
                            resume: Optional[str] = None, seed: Optional[str] = None,
                            submission_mode: str = "batch", stop_event=None) -> dict:
    if not math.isfinite(timeout) or timeout <= 0 or not math.isfinite(poll_interval) or poll_interval <= 0:
        raise ValueError("timeout and poll_interval must be finite and positive")
    if resume:
        checkpoint_path = Path(resume)
        pending = json.loads(checkpoint_path.read_text(encoding="utf-8"))
        if (pending.get("spec_version") != PROVENANCE_SPEC_VERSION
                or pending.get("submission_mode") not in ("per_circuit", "batch")
                or not any(pending.get("job_ids", []))):
            raise ValueError("Checkpoint has no submitted OriginQ job. Inspect it before submitting again.")
        backend, shots, qubits = pending["backend"], pending["shots"], pending["qubits"]
        seed, qdna_id = pending["seed"], pending["qdna_id"]
        snapshot = pending["chip_snapshot"]
        submission_mode = pending["submission_mode"]
        # Restoring a finished job does not require a currently operational backend.
        devices.get_runtime_service()
    else:
        if submission_mode not in ("batch", "per_circuit"):
            raise ValueError("submission_mode must be batch or per_circuit")
        if isinstance(shots, bool) or not isinstance(shots, int) or not MIN_SHOTS <= shots <= MAX_SHOTS:
            raise ValueError("shots must be an integer in 256..1024")
        backend = devices.pick_best_device(preferred=backend)
        chip = devices.get_runtime_service().backend(backend).chip_info()
        qubits = devices.select_qubits(chip, qubits)
        snapshot = _chip_snapshot(chip)
        seed = seed or os.environ.get("QDNA_SEED") or new_session_seed()
        qdna_id = "QDNAID" + datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S") + "_" + uuid4().hex[:8]
        checkpoint_path = Path("qdna_jobs") / f"{qdna_id}.json"
        pending = {"spec_version": PROVENANCE_SPEC_VERSION, "qdna_id": qdna_id,
                   "backend": backend, "shots": shots, "seed": seed, "qubits": qubits,
                   "chip_snapshot": snapshot, "job_ids": [None] * (1 if submission_mode == "batch" else 12),
                   "submission_mode": submission_mode, "state": "prepared"}

    circuits = generate_session_circuits(seed)
    expected_jobs = 1 if submission_mode == "batch" else len(circuits)
    if len(pending["job_ids"]) != expected_jobs:
        raise ValueError("Checkpoint job IDs do not match its submission mode; refusing to submit.")
    pending["num_circuits"] = len(circuits)
    source_circuits = [c.originir() for c in circuits]
    if resume and pending.get("circuits_originir") != source_circuits:
        raise ValueError("Checkpoint circuits differ from regenerated circuits; use the original code/SDK.")
    pending["circuits_originir"] = source_circuits
    _save_checkpoint(checkpoint_path, pending)

    def submitted(index, job_id):
        pending["job_ids"][index] = job_id
        pending["state"] = "submitted"
        logger.info("%s slot %d QCloud job %s; resume with --resume %s", submission_mode, index, job_id, checkpoint_path)
        _save_checkpoint(checkpoint_path, pending)

    try:
        if submission_mode == "batch":
            results, execution = execute_batch(backend, circuits, shots, qubits, timeout=timeout,
                                              poll_interval=poll_interval, job_id=pending["job_ids"][0],
                                              on_submitted=submitted, stop_event=stop_event)
        else:
            results, execution = execute(backend, circuits, shots, qubits, timeout=timeout,
                                     poll_interval=poll_interval, job_ids=pending["job_ids"],
                                     on_submitted=submitted, stop_event=stop_event)
    except Exception as exc:
        pending["last_error"] = devices.safe_error(exc)
        pending["state"] = "interrupted" if any(pending["job_ids"]) else "submission_failed"
        _save_checkpoint(checkpoint_path, pending)
        recovery = ("Use --resume to query the saved batch without resubmitting."
                    if submission_mode == "batch" and any(pending["job_ids"]) else
                    "Use --resume to query saved jobs and continue unsubmitted circuits."
                    if any(pending["job_ids"]) else
                    "No task ID returned; inspect platform task history before submitting again.")
        raise RuntimeError(f"{devices.safe_error(exc)} Checkpoint: {checkpoint_path}. "
                           + recovery) from None

    ctypes = [c.metadata["type"] for c in circuits]
    cchoices = [c.metadata.get("choice", -1) for c in circuits]
    raw_obj = {"qdna_id": qdna_id, "timestamp_utc": qdna_id[6:20], "backend": backend,
               "seed": seed, "num_circuits": len(circuits), "shots": shots,
               "circuit_types": ctypes, "circuit_choices": cchoices, "raw_results": results,
               "circuits_originir": source_circuits,
               "provenance": _build_provenance(qdna_id, backend, shots, seed, execution, snapshot)}
    features = feature_vector_from_session(results, ctypes, cchoices)
    signatures = _sign_payload(qdna_id, features, raw_sha256(raw_obj))
    store_raw(qdna_id, backend, raw_obj)
    store_features(qdna_id, backend, {"qdna_id": qdna_id, "backend": backend, "features": features})
    store_sign(qdna_id, backend, {"qdna_id": qdna_id, "backend": backend, "signatures": signatures})
    pending.update(state="stored", raw_file=base_paths(qdna_id, backend)[0])
    _save_checkpoint(checkpoint_path, pending)
    return {"selected_backend": backend, "raw": raw_obj, "features": features,
            "signatures": signatures, "checkpoint": str(checkpoint_path)}


def main():
    parser = argparse.ArgumentParser(description="Run QDNA-ID on real OriginQ hardware using QC_API")
    parser.add_argument("--backend", help="Available OriginQ QPU name (default: QDNA_BACKEND or stable auto-pick)")
    parser.add_argument("--shots", type=int, default=1024, help="256..1024 per circuit")
    parser.add_argument("--seed", help="Fixed circuit seed for comparing independent hardware sessions")
    parser.add_argument("--qubits", help="Connected physical pair, e.g. 0,1 (default: QDNA_QUBITS or stable pair)")
    parser.add_argument("--timeout", type=float, default=1800, help="Polling timeout in seconds")
    parser.add_argument("--poll-interval", type=float, default=5)
    parser.add_argument("--submission-mode", choices=("batch", "per_circuit"), default=None,
                        help="batch: one native job for all circuits (default); per_circuit: legacy mode")
    parser.add_argument("--resume", help="Saved qdna_jobs/*.json; query saved batch, or continue legacy per-circuit jobs")
    parser.add_argument("--list", action="store_true", help="List available real devices without submitting")
    parser.add_argument("--diagnose", action="store_true", help="Connection diagnostics without submitting")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    try:
        if args.diagnose:
            print(json.dumps(devices.diagnose_connection(), indent=2))
        elif args.list:
            print(json.dumps({"devices": devices.list_real_devices()}, indent=2))
        else:
            if args.resume and (args.backend or args.qubits or args.seed or args.submission_mode):
                parser.error("--resume uses saved settings; omit --backend, --qubits, --seed and --submission-mode")
            qubits = [int(q) for q in args.qubits.split(",")] if args.qubits else None
            out = run_session_on_hardware(backend=args.backend, shots=args.shots, qubits=qubits,
                                         timeout=args.timeout, poll_interval=args.poll_interval, resume=args.resume,
                                         seed=args.seed, submission_mode=args.submission_mode or "batch")
            raw = out["raw"]
            print(f"JOB_ID={raw['provenance']['execution']['job_id']}")
            print(f"JOB_IDS={json.dumps(raw['provenance']['execution']['job_ids'])}")
            print(f"CHSH_S={out['features']['chsh_S']}")
            for label, path in zip(("RAW_FILE", "FEATURES_FILE", "SIGN_FILE"),
                                   base_paths(raw["qdna_id"], out["selected_backend"])):
                print(f"{label}={path}")
    except Exception as exc:
        parser.exit(1, devices.safe_error(exc) + "\n")


if __name__ == "__main__":
    main()
