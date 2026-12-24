"""Native batch protocol tests: no credentials, network or hardware usage."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import challenge
import circuits
import devices
import origin_execution as execution
from pyqpanda3.qcloud import JobStatus
from verification import verify


def batch_result(count=12):
    result = Mock()
    result.job_status.return_value = JobStatus.FINISHED
    # Deliberately distinct results to catch broadcasting or order changes.
    result.get_counts_list.return_value = [{"00": i, "11": 256-i} for i in range(count)]
    for field in ("mapping_qprog", "mapping_qubit", "src_qubits", "target_cbits", "measure_qubits"):
        getattr(result, field).return_value = []
    return result


class BatchTests(unittest.TestCase):
    def setUp(self):
        self.service, self.job = Mock(), Mock()
        self.job.job_id.return_value = "native-batch"
        self.job.query.return_value = batch_result()
        self.service.backend.return_value.run.return_value = self.job
        self.circuits = circuits.generate_session_circuits("batch-regression")

    def test_one_submission_keeps_result_order(self):
        callback = Mock()
        with patch.object(devices, "get_runtime_service", return_value=self.service):
            counts, metadata = execution.execute_batch("QPU", self.circuits, 256, [3, 4], on_submitted=callback)
        self.service.backend.return_value.run.assert_called_once()
        args = self.service.backend.return_value.run.call_args.args
        self.assertEqual(args[0], [c.program for c in self.circuits])
        self.assertEqual(args[2].specified_block(), [3, 4])
        self.assertFalse(args[2].is_prob_counts())
        self.assertEqual([c["00"] for c in counts], list(range(12)))
        self.assertEqual(metadata["job_ids"], ["native-batch"])
        self.assertEqual([t["result_index"] for t in metadata["tasks"]], list(range(12)))
        callback.assert_called_once_with(0, "native-batch")

    def test_incomplete_result_never_falls_back_or_duplicates(self):
        self.job.query.return_value = batch_result(1)
        callback = Mock()
        with patch.object(devices, "get_runtime_service", return_value=self.service):
            with self.assertRaisesRegex(RuntimeError, "1/12"):
                execution.execute_batch("QPU", self.circuits, 256, [3, 4], on_submitted=callback)
        self.service.backend.return_value.run.assert_called_once()
        callback.assert_called_once_with(0, "native-batch")

    def test_resume_never_submits(self):
        with patch.object(devices, "get_runtime_service", return_value=self.service), \
             patch.object(execution, "QCloudJob", return_value=self.job):
            execution.execute_batch("QPU", self.circuits, 256, [3, 4], job_id="native-batch")
        self.service.backend.assert_not_called()

    def test_timeout_retains_submitted_id(self):
        callback = Mock()
        with patch.object(devices, "get_runtime_service", return_value=self.service), \
             patch.object(execution, "wait_for_result", side_effect=TimeoutError("queue")):
            with self.assertRaises(TimeoutError):
                execution.execute_batch("QPU", self.circuits, 256, [3, 4], on_submitted=callback)
        callback.assert_called_once_with(0, "native-batch")
        self.service.backend.return_value.run.assert_called_once()

    def test_wrong_shot_totals_are_rejected(self):
        self.job.query.return_value.get_counts_list.return_value[4] = {"00": 1}
        with patch.object(devices, "get_runtime_service", return_value=self.service):
            with self.assertRaisesRegex(RuntimeError, "total"):
                execution.execute_batch("QPU", self.circuits, 256, [3, 4])

    def test_default_session_batch_checkpoint_and_dual_signatures(self):
        with tempfile.TemporaryDirectory() as folder:
            previous = os.getcwd()
            os.chdir(folder)
            try:
                with patch.dict(os.environ, {"QDNA_HMAC_KEY": "offline-batch-key",
                     "QDNA_RSA_PRIV_PEM": str(Path(folder)/"keys/private.pem"),
                     "QDNA_RSA_PUB_PEM": str(Path(folder)/"keys/public.pem")}), \
                     patch.object(devices, "pick_best_device", return_value="QPU"), \
                     patch.object(devices, "get_runtime_service", return_value=self.service), \
                     patch.object(devices, "select_qubits", return_value=[3, 4]), \
                     patch.object(challenge, "_chip_snapshot", return_value={"chip_id": "QPU"}):
                    out = challenge.run_session_on_hardware(shots=256, seed="batch-regression")
                    path = out["checkpoint"]
                    pending = json.loads(Path(path).read_text())
                    self.assertEqual(pending["submission_mode"], "batch")
                    self.assertEqual(pending["job_ids"], ["native-batch"])
                    self.assertEqual(pending["num_circuits"], 12)
                    report = verify("qdna_sessions", "QPU", out["raw"]["qdna_id"])
                    self.assertTrue(report["ok"])
                    self.assertIs(report["checks"]["hmac_match"], True)
                    with patch.object(execution, "QCloudJob", return_value=self.job):
                        again = challenge.run_session_on_hardware(resume=path)
                    self.assertEqual(out["raw"], again["raw"])
                    self.service.backend.return_value.run.assert_called_once()
            finally:
                os.chdir(previous)

    def test_incomplete_session_keeps_checkpoint_without_signing(self):
        with tempfile.TemporaryDirectory() as folder:
            previous = os.getcwd()
            os.chdir(folder)
            try:
                self.job.query.return_value = batch_result(1)
                with patch.object(devices, "pick_best_device", return_value="QPU"), \
                     patch.object(devices, "get_runtime_service", return_value=self.service), \
                     patch.object(devices, "select_qubits", return_value=[3, 4]), \
                     patch.object(challenge, "_chip_snapshot", return_value={}):
                    with self.assertRaisesRegex(RuntimeError, "--resume"):
                        challenge.run_session_on_hardware(shots=256)
                pending = json.loads(next(Path("qdna_jobs").glob("*.json")).read_text())
                self.assertEqual(pending["job_ids"], ["native-batch"])
                self.assertEqual(pending["state"], "interrupted")
                self.assertFalse(Path("qdna_sessions").exists())
            finally:
                os.chdir(previous)


if __name__ == "__main__":
    unittest.main()
