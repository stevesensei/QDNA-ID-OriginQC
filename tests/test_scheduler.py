"""Exercise the real scheduler and dashboard without access to a QPU."""

import os
import sys
import unittest
from datetime import datetime, timezone
from threading import Event
from unittest.mock import Mock, patch

from streamlit.testing.v1 import AppTest

import config
import devices
import origin_execution
from circuits import generate_session_circuits
from pyqpanda3.qcloud import JobStatus


class SchedulerTests(unittest.TestCase):
    def setUp(self):
        self.manager = config.CollectionScheduler()
        self.addCleanup(self.manager.stop)

    def test_empty_selection_and_blank_seed_are_rejected(self):
        for names, seed in [((), "s"), (("",), "s"), (("A",), "  ")]:
            with self.assertRaises(ValueError):
                config.Schedule(names, 1, seed)
        with patch.dict(os.environ, {"QDNA_BACKEND": ""}), patch.object(sys, "argv", ["config.py"]), \
                patch.object(config.collector, "start") as start, patch("sys.stderr"):
            with self.assertRaises(SystemExit):
                config.main()
            start.assert_not_called()

    def test_repeated_rounds_only_run_selected_devices_with_fixed_settings(self):
        plan = config.Schedule(("B", "D"), 8, "experiment-1", 512, "per_circuit", stagger=0)
        with patch.object(config, "run_session_on_hardware", return_value={"raw": {"qdna_id": "id"}}) as run:
            self.manager.start(plan)
            with self.assertRaises(RuntimeError):
                self.manager.start(plan, immediate=True)
            job = self.manager._job
            for _ in range(2):
                job.func(*job.args)
            self.manager.stop()
            # A late callback from the old schedule must not run after restart.
            self.manager.start(plan)
            job.func(*job.args)
            self.assertEqual([c.kwargs["backend"] for c in run.call_args_list], ["B", "D"] * 2)
            for call in run.call_args_list:
                self.assertEqual(call.kwargs["seed"], "experiment-1")
                self.assertEqual(call.kwargs["shots"], 512)
                self.assertEqual(call.kwargs["submission_mode"], "per_circuit")

    def test_stop_during_first_device_skips_remaining_devices(self):
        started, release = Event(), Event()

        def run(**kwargs):
            started.set()
            release.wait(5)
            return {"raw": {"qdna_id": "first"}}

        plan = config.Schedule(("A", "B"), 1, "s", stagger=0)
        with patch.object(config, "run_session_on_hardware", side_effect=run) as runner:
            self.manager.start(plan, immediate=True)
            try:
                self.assertTrue(started.wait(3))
                self.assertEqual(self.manager.status()["current"], "A")
                self.manager.stop()
                self.assertFalse(self.manager.status()["running"])
                self.assertTrue(runner.call_args.kwargs["stop_event"].is_set())
                with self.assertRaises(RuntimeError):
                    self.manager.start(plan)
            finally:
                release.set()
            for _ in range(100):
                if not self.manager.status()["active"]:
                    break
                Event().wait(0.01)
            self.assertFalse(self.manager.status()["active"])
            self.assertEqual(runner.call_count, 1)
            self.assertEqual(self.manager.status()["history"][0]["会话编号或原因"], "first")

    def test_stop_before_batch_or_between_individual_submissions(self):
        stop = Event()
        circuits = generate_session_circuits("offline")
        service = Mock()
        submit = service.backend.return_value.run
        result = submit.return_value.query.return_value
        result.job_status.return_value = JobStatus.FINISHED
        result.get_counts_list.return_value = [{"00": 256}]
        with patch.object(devices, "get_runtime_service", return_value=service):
            with self.assertRaises(InterruptedError):
                origin_execution.execute("A", circuits, 256, [0, 1], stop_event=stop,
                                         on_submitted=lambda *_: stop.set())
            with self.assertRaises(InterruptedError):
                origin_execution.execute_batch("A", circuits, 256, [0, 1], stop_event=stop)
            submit.assert_called_once()
            submit.return_value.query.assert_called_once()

    def test_dashboard_delayed_start_refresh_and_stop_without_connection(self):
        backends = [{"name": name, "num_qubits": 8} for name in ("A", "B")]
        with patch.object(config, "collector", self.manager), \
                patch.object(devices, "list_real_devices", return_value=backends) as discover, \
                patch.object(devices, "api_key", return_value="offline"), \
                patch.object(config, "run_session_on_hardware") as run:
            page = AppTest.from_file("app.py", default_timeout=20).run()
            self.assertTrue(page.button(key="schedule_start").disabled)
            page.multiselect(key="schedule_devices").select("B")
            page.number_input(key="schedule_interval").set_value(8)
            page.selectbox(key="schedule_unit").select("分钟")
            page.text_input(key="schedule_seed").set_value("fixed")
            page.selectbox(key="schedule_mode").select("per_circuit").run()
            page.button(key="schedule_start").click().run()
            status = self.manager.status()
            self.assertEqual(status["plan"], config.Schedule(("B",), 8, "fixed", mode="per_circuit"))
            self.assertGreater((status["next_run"] - datetime.now(timezone.utc)).total_seconds(), 450)
            discover.return_value = []
            page.run()
            self.assertEqual(self.manager.status()["next_run"], status["next_run"])
            page.button(key="schedule_stop").click().run()
            self.assertFalse(page.exception)
            self.assertFalse(self.manager.status()["running"])
            run.assert_not_called()
