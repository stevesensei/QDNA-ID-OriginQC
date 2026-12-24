"""Offline regression tests. These never submit cloud tasks or use QC_API."""

import json
import math
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import numpy as np
from pyqpanda3.core import CPUQVM, QProg, X, measure
from pyqpanda3.intermediate_compiler import convert_originir_string_to_qprog
from pyqpanda3.qcloud import JobStatus

import challenge
import circuits
import devices
import origin_execution as execution
from features import compute_chsh_S, feature_vector_from_session
from seed import seed_to_rng
from verification import verify


def ideal_probs(circuit):
    ir = "\n".join(line for line in circuit.originir().splitlines()
                   if not line.startswith("MEASURE"))
    simulator = CPUQVM()
    simulator.run(convert_originir_string_to_qprog(ir), 1)
    return simulator.result().get_prob_dict()


class CircuitTests(unittest.TestCase):
    def test_replay_and_chsh(self):
        cs = circuits.generate_session_circuits("fixed-seed")
        self.assertEqual(len(cs), 12)
        self.assertEqual([c.metadata["type"] for c in cs], ["bell", "chsh", "rand"] * 4)
        self.assertEqual({c.metadata["choice"] for c in cs if c.metadata["type"] == "chsh"}, {0, 1, 2, 3})
        self.assertEqual([c.originir() for c in cs],
                         [c.originir() for c in circuits.generate_session_circuits("fixed-seed")])
        pairs = [(c.metadata["choice"], ideal_probs(c)) for c in cs if c.metadata["type"] == "chsh"]
        self.assertAlmostEqual(compute_chsh_S(pairs), 2 * math.sqrt(2), places=12)
        self.assertAlmostEqual(ideal_probs(cs[0])["00"], 0.5)

    def test_random_circuits_match_original_matrix_and_rng_order(self):
        # Independent two-qubit matrix oracle for the public Qiskit circuit semantics.
        cnot = np.eye(4, dtype=complex)[[0, 3, 2, 1]]
        identity = np.eye(2)
        for seed in ("a", "b", "third-seed"):
            rng = seed_to_rng(seed)
            shuffled = [0, 1, 2, 3]
            rng.shuffle(shuffled)
            cs = circuits.generate_session_circuits(seed)
            for c in cs[2::3]:
                state = np.array([1, 0, 0, 0], dtype=complex)
                for q in range(2):
                    rx, ry = rng.random() * 2 * math.pi, rng.random() * 2 * math.pi
                    x = np.array([[math.cos(rx / 2), -1j * math.sin(rx / 2)],
                                  [-1j * math.sin(rx / 2), math.cos(rx / 2)]])
                    y = np.array([[math.cos(ry / 2), -math.sin(ry / 2)],
                                  [math.sin(ry / 2), math.cos(ry / 2)]])
                    for gate in (x, y):
                        state = (np.kron(identity, gate) if q == 0 else np.kron(gate, identity)) @ state
                expected = abs(cnot @ state) ** 2
                actual = ideal_probs(c)
                np.testing.assert_allclose([actual.get(f"{i:02b}", 0) for i in range(4)], expected, atol=1e-12)

    def test_bit_order_c1c0(self):
        simulator = CPUQVM()
        simulator.run(QProg() << X(0) << measure(0, 0) << measure(1, 1), 16)
        self.assertEqual(simulator.result().get_counts(), {"01": 16})

    def test_classical_bound_is_not_a_violation(self):
        features = feature_vector_from_session([{"00": 256}] * 4, ["chsh"] * 4, [0, 1, 2, 3])
        self.assertEqual(features["chsh_S"], 2)
        self.assertFalse(features["chsh_violation"])


class DeviceTests(unittest.TestCase):
    def test_only_available_hardware(self):
        service = Mock()
        service.backends.return_value = {"QPU": True, "offline": False, "full_amplitude": True, "other_sim": True}
        chip = Mock()
        chip.available_qubits.return_value = [0, 1]
        chip.qubits_num.return_value = 2
        chip.chip_id.return_value = "QPU"
        service.backend.side_effect = lambda name: Mock(chip_info=Mock(
            return_value=chip, side_effect=RuntimeError("only for real QPU backend") if name == "other_sim" else None))
        with patch.object(devices, "get_runtime_service", return_value=service):
            self.assertEqual([d["name"] for d in devices.list_real_devices()], ["QPU"])
            with self.assertRaises(RuntimeError):
                devices.pick_best_device("offline")

    def test_connected_pair(self):
        chip = Mock()
        chip.available_qubits.return_value = [3, 4, 7]
        chip.get_chip_topology.return_value = [[7, 4], [4, 3], [0, 1]]
        with patch.dict(os.environ, {"QDNA_QUBITS": ""}):
            self.assertEqual(devices.select_qubits(chip), [3, 4])
            self.assertEqual(devices.select_qubits(chip, [7, 4]), [7, 4])
            for pair in ([3, 7], [3, 3], [0, 1], [3]):
                with self.assertRaises(ValueError):
                    devices.select_qubits(chip, pair)

    def test_secret_redaction(self):
        with patch.object(devices, "api_key", return_value="test-secret"):
            self.assertEqual(devices.safe_error(RuntimeError("bad test-secret")), "bad [REDACTED]")


def cloud_result(status=JobStatus.FINISHED):
    result = Mock()
    result.job_status.return_value = status
    result.get_counts_list.return_value = [{"00": 128, "11": 128}]
    result.error_message.return_value = "server rejected"
    for method in ("mapping_qprog", "mapping_qubit", "src_qubits", "target_cbits", "measure_qubits"):
        getattr(result, method).return_value = []
    return result


class ExecutionTests(unittest.TestCase):
    def test_counts_are_never_reconstructed_or_broadcast(self):
        self.assertEqual(execution.normalize_counts([{"0": 3, "1": 1}], 1, 4), [{"00": 3, "01": 1}])
        self.assertEqual(execution.normalize_counts([{"0x0": 3, "0x3": 1}], 1, 4), [{"00": 3, "11": 1}])
        for counts, size in (([], 1), ([{"00": 4}], 2), ([{}], 1),
                             ([{"00": 0.5, "11": 0.5}], 1), ([{"0x4": 4}], 1),
                             ([{"000": 4}], 1), ([{"00": -1, "11": 5}], 1)):
            with self.assertRaises(RuntimeError):
                execution.normalize_counts(counts, size, 4)

    def test_per_circuit_submission_options_and_callback(self):
        service, job = Mock(), Mock()
        job.job_id.return_value = "job-123"
        job.query.return_value = cloud_result()
        service.backend.return_value.run.return_value = job
        callback = Mock()
        with patch.object(devices, "get_runtime_service", return_value=service):
            counts, metadata = execution.execute("QPU", circuits.generate_session_circuits("s"), 256,
                                                  [3, 4], on_submitted=callback)
        args = service.backend.return_value.run.call_args.args
        self.assertIsInstance(args[0], QProg)
        self.assertEqual(service.backend.return_value.run.call_count, 12)
        self.assertEqual(args[1], 256)
        options = args[2]
        self.assertEqual(options.specified_block(), [3, 4])
        self.assertFalse(options.is_amend())
        self.assertFalse(options.is_optimization())
        self.assertFalse(options.is_prob_counts())
        self.assertEqual(callback.call_count, 12)
        callback.assert_any_call(0, "job-123")
        self.assertIn("probCount", job.query.call_args.kwargs["keys"])
        self.assertEqual(metadata["job_id"], "job-123")
        self.assertEqual(len(counts), 12)

    def test_resume_does_not_submit(self):
        job, service = Mock(), Mock()
        job.job_id.return_value = "existing"
        job.query.return_value = cloud_result()
        with patch.object(devices, "get_runtime_service", return_value=service), \
             patch.object(execution, "QCloudJob", return_value=job):
            execution.execute("QPU", circuits.generate_session_circuits("s"), 256, [3, 4], job_ids=["existing"] * 12)
        service.backend.assert_not_called()

    def test_partial_resume_only_submits_missing_circuits(self):
        job, service = Mock(), Mock()
        job.job_id.return_value = "new-job"
        job.query.return_value = cloud_result()
        service.backend.return_value.run.return_value = job
        callback = Mock()
        with patch.object(devices, "get_runtime_service", return_value=service), \
             patch.object(execution, "QCloudJob", return_value=job) as restore:
            execution.execute("QPU", circuits.generate_session_circuits("s"), 256, [3, 4],
                              job_ids=["old-0", "old-1"] + [None] * 10, on_submitted=callback)
        self.assertEqual([call.args[0] for call in restore.call_args_list], ["old-0", "old-1"])
        self.assertEqual(service.backend.return_value.run.call_count, 10)
        self.assertEqual(callback.call_count, 10)
        callback.assert_any_call(2, "new-job")

    def test_missing_optional_metadata_does_not_discard_counts(self):
        job, service = Mock(), Mock()
        job.job_id.return_value = "existing"
        result = cloud_result()
        result.mapping_qubit.side_effect = IndexError("field was not returned")
        job.query.return_value = result
        with patch.object(devices, "get_runtime_service", return_value=service), \
             patch.object(execution, "QCloudJob", return_value=job):
            counts, metadata = execution.execute("QPU", circuits.generate_session_circuits("s"),
                                                  256, [3, 4], job_ids=["existing"] * 12)
        self.assertEqual(len(counts), 12)
        self.assertIsNone(metadata["tasks"][0]["mapping_qubit"])
        self.assertIn("mapping_qubit", metadata["tasks"][0]["missing_metadata"])
        service.backend.assert_not_called()

    def test_failed_and_timeout_tasks_stop(self):
        job = Mock()
        job.job_id.return_value = "existing"
        job.query.return_value = cloud_result(JobStatus.FAILED)
        with self.assertRaisesRegex(RuntimeError, "server rejected"):
            execution.wait_for_result(job, timeout=1, poll_interval=1)
        job.query.return_value = cloud_result(JobStatus.QUEUING)
        with patch.object(execution.time, "monotonic", side_effect=[0, 2]):
            with self.assertRaises(TimeoutError):
                execution.wait_for_result(job, timeout=1, poll_interval=1)


class SessionTests(unittest.TestCase):
    def test_interrupted_session_keeps_ids_for_continuation(self):
        with tempfile.TemporaryDirectory() as folder:
            previous = os.getcwd()
            os.chdir(folder)
            try:
                with patch.object(devices, "pick_best_device", return_value="QPU"), \
                     patch.object(devices, "get_runtime_service", return_value=Mock()), \
                     patch.object(devices, "select_qubits", return_value=[3, 4]), \
                     patch.object(challenge, "_chip_snapshot", return_value={"chip_id": "QPU"}):
                    def interrupted(*args, **kwargs):
                        kwargs["on_submitted"](0, "already-submitted")
                        raise TimeoutError("test queue timeout")
                    with patch.object(challenge, "execute", side_effect=interrupted):
                        with self.assertRaisesRegex(RuntimeError, "--resume"):
                            challenge.run_session_on_hardware(shots=256, seed="fixed", submission_mode="per_circuit")
                    path = next(Path("qdna_jobs").glob("*.json"))
                    saved = json.loads(path.read_text())
                    self.assertEqual(saved["job_ids"], ["already-submitted"] + [None] * 11)
                    self.assertEqual(saved["state"], "interrupted")
                    self.assertEqual(saved["seed"], "fixed")
                    self.assertIn("test queue timeout", saved["last_error"])
            finally:
                os.chdir(previous)

    def test_signed_session_resume_and_tampering(self):
        with tempfile.TemporaryDirectory() as folder:
            previous = os.getcwd()
            os.chdir(folder)
            try:
                with patch.dict(os.environ, {"QDNA_HMAC_KEY": "offline-test-hmac",
                                              "QDNA_RSA_PRIV_PEM": str(Path(folder) / "keys/private.pem"),
                                              "QDNA_RSA_PUB_PEM": str(Path(folder) / "keys/public.pem")}), \
                     patch.object(devices, "pick_best_device", return_value="QPU"), \
                     patch.object(devices, "get_runtime_service", return_value=Mock()), \
                     patch.object(devices, "select_qubits", return_value=[3, 4]), \
                     patch.object(challenge, "_chip_snapshot", return_value={"chip_id": "QPU"}):
                    def fake_execute(*args, **kwargs):
                        if not any(kwargs.get("job_ids", [])):
                            for index in range(12):
                                kwargs["on_submitted"](index, f"existing-{index}")
                        return ([{"00": 128, "11": 128}] * 12,
                                {"job_id": "existing", "provider": "originq"})
                    with patch.object(challenge, "execute", side_effect=fake_execute):
                        session = challenge.run_session_on_hardware(shots=256, submission_mode="per_circuit")
                        checkpoint = session["checkpoint"]
                        again = challenge.run_session_on_hardware(resume=checkpoint)
                        self.assertEqual(session["raw"], again["raw"])
                    qdna_id = session["raw"]["qdna_id"]
                    self.assertTrue(verify("qdna_sessions", "QPU", qdna_id)["ok"])
                    raw_path = Path(challenge.base_paths(qdna_id, "QPU")[0])
                    raw = json.loads(raw_path.read_text())
                    raw["provenance"]["execution"]["job_id"] = "forged"
                    raw_path.write_text(json.dumps(raw))
                    report = verify("qdna_sessions", "QPU", qdna_id)
                    self.assertFalse(report["ok"])
                    self.assertFalse(report["checks"]["raw_hash_match"])
                    sign_path = Path(challenge.base_paths(qdna_id, "QPU")[2])
                    signatures = json.loads(sign_path.read_text())
                    signatures["signatures"].pop("rsa_sha256_hex")
                    sign_path.write_text(json.dumps(signatures))
                    self.assertFalse(verify("qdna_sessions", "QPU", qdna_id)["ok"])
            finally:
                os.chdir(previous)

    def test_invalid_shots_fail_before_cloud(self):
        for shots in (0, 255, 1025, 256.5, True):
            with self.assertRaises(ValueError):
                challenge.run_session_on_hardware(shots=shots)


if __name__ == "__main__":
    unittest.main()
