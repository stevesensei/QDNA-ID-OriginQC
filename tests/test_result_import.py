"""Offline task imports, including the portal's seven-place probabilities."""

import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from pyqpanda3.qcloud import JobStatus

import challenge
import devices
import origin_execution
from circuits import generate_session_circuits
from result_import import parse_export
from verification import verify


def export(job="batch", size=12):
    return {"taskId": job, "status": "Completed", "subTaskList": [
        {"taskId": f"{job}#{i + 1}", "result": {"key": ["00", "01", "10", "11"],
         "value": [0.4921875, 0.0166015, 0.086914, 0.4042968] if i == 0 else [i, 0, 0, 1024-i]}}
        for i in reversed(range(size))]}


def encode(obj):
    return json.dumps(obj).encode()


class ImportTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(folder.name)
        self.enterContext(patch.dict(os.environ, {
            "QDNA_HMAC_KEY": "local-test", "QDNA_RSA_PRIV_PEM": "keys/priv.pem",
            "QDNA_RSA_PUB_PEM": "keys/pub.pem"}))
        self.no_service = self.enterContext(patch.object(devices, "get_runtime_service",
                                                       side_effect=AssertionError("cloud access")))
        self.session = "QDNAID20261224105714_fedc1234"
        self.path = Path("qdna_jobs") / (self.session + ".json")
        self.pending = {"qdna_id": self.session, "backend": "Device", "shots": 1024,
                        "qubits": [0, 1], "spec_version": challenge.PROVENANCE_SPEC_VERSION,
                        "state": "interrupted", "seed": "check", "chip_snapshot": {},
                        "job_ids": ["batch"], "submission_mode": "batch",
                        "circuits_originir": [c.originir() for c in generate_session_circuits("check")]}
        challenge._save_checkpoint(self.path, self.pending)

    def test_order_reconstruction_signature_and_no_overwrite(self):
        payload = encode(export())
        challenge.import_results(self.path, [payload])
        paths = [Path(path) for path in challenge.base_paths(self.session, "Device")]
        before = [p.read_bytes() for p in paths]
        raw = json.loads(before[0])
        self.assertEqual(raw["raw_results"][0], {"00": 504, "01": 17, "10": 89, "11": 414})
        self.assertEqual(raw["raw_results"][11]["00"], 11)
        task = raw["provenance"]["execution"]["tasks"][0]
        self.assertEqual(task["counts_source"], "manual_probability_counts")
        report = verify("qdna_sessions", "Device", self.session)
        self.assertTrue(report["ok"])
        self.assertIs(report["checks"]["hmac_match"], True)
        challenge.import_results(self.path, [payload])
        conflict = export()
        conflict["subTaskList"][0]["result"]["value"] = [12, 0, 0, 1012]
        with self.assertRaises(ValueError):
            challenge.import_results(self.path, [encode(conflict)])
        self.assertEqual(before, [p.read_bytes() for p in paths])
        self.no_service.assert_not_called()

    def test_incomplete_wrong_job_duplicate_invalid_probabilities(self):
        duplicate, invalid, incomplete = export(), export(), export()
        duplicate["subTaskList"][0]["taskId"] = "batch#1"
        invalid["subTaskList"][0]["result"]["value"] = [0.11, 0.89, 0, 0]
        incomplete["subTaskList"][0]["result"]["value"] = [1, 2, 3, 4]
        for bad in [export("wrong"), export(size=1), duplicate, invalid, incomplete,
                    dict(export(), status="Waiting")]:
            with self.assertRaises((ValueError, RuntimeError)):
                challenge.import_results(self.path, [encode(bad)])
        self.assertFalse(Path("qdna_sessions").exists())
        self.assertFalse(Path("qdna_jobs/imports").exists())

    def test_partial_per_circuit_import(self):
        jobs = [f"job{i}" for i in range(12)]
        self.pending.update(job_ids=jobs, submission_mode="per_circuit")
        challenge._save_checkpoint(self.path, self.pending)
        challenge.import_results(self.path, [encode(export(jobs[2], 1))])
        self.assertFalse(list(Path("qdna_sessions").rglob("*_raw.json")))
        challenge.import_results(self.path, [encode(export(j, 1)) for j in jobs if j != jobs[2]])
        self.assertTrue(verify("qdna_sessions", "Device", self.session)["ok"])
        self.no_service.assert_not_called()

    def test_upload_ends_wait_without_replacing_manual_signature(self):
        def wait(*args, **kwargs):
            challenge.import_results(self.path, [encode(export())])
            self.assertTrue(kwargs["imported"]())
            raise InterruptedError()
        with patch.object(challenge, "execute_batch", side_effect=wait):
            out = challenge.run_session_on_hardware(resume=self.path)
        self.assertEqual(out["raw"]["provenance"]["execution"]["result_origin"], "manual_export")
        self.assertEqual(json.loads(self.path.read_bytes())["state"], "stored")

    def test_unlimited_wait(self):
        job, pending, done = Mock(), Mock(), Mock()
        pending.job_status.return_value = JobStatus.COMPUTING
        done.job_status.return_value = JobStatus.FINISHED
        job.query.side_effect = [pending, pending, done]
        with patch.object(origin_execution.time, "sleep") as sleep, \
                patch.object(origin_execution.time, "monotonic", side_effect=[0, 3600, 7200]):
            self.assertIs(origin_execution.wait_for_result(job), done)
            self.assertEqual(sleep.call_count, 2)
