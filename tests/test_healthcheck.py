import tempfile
import unittest
from pathlib import Path

from agentic_rag.runtime.healthcheck import is_worker_process, worker_is_ready


class HealthcheckTests(unittest.TestCase):
    def test_worker_process_detection(self):
        self.assertTrue(
            is_worker_process(b"python\x00-m\x00agentic_rag.data_platform.worker\x00")
        )
        self.assertFalse(is_worker_process(b"python\x00-m\x00uvicorn\x00"))

    def test_worker_heartbeat_window(self):
        with tempfile.TemporaryDirectory() as directory:
            heartbeat = Path(directory) / "heartbeat"
            heartbeat.touch()
            timestamp = heartbeat.stat().st_mtime

            self.assertTrue(worker_is_ready(heartbeat, now=timestamp + 29))
            self.assertFalse(worker_is_ready(heartbeat, now=timestamp + 30))


if __name__ == "__main__":
    unittest.main()
