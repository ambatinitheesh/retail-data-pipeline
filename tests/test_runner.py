import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from test_pipeline import ROOT, module

runner = module("run_pipeline")


class RunnerTests(unittest.TestCase):
    def run_fixture(self, failing_step=None):
        with tempfile.TemporaryDirectory(dir=ROOT, prefix="pipeline test ") as directory:
            root = Path(directory)
            (root / "scripts").mkdir()
            for number, (_, filename) in enumerate(runner.STEPS, start=1):
                # Real subprocesses prove order, working directory, and error propagation.
                script = (
                    "from pathlib import Path\n"
                    f"with Path('executed.txt').open('a') as f: f.write('{number}\\n')\n"
                    f"print('step {number} output')\n"
                    f"raise SystemExit({7 if number == failing_step else 0})\n"
                )
                (root / "scripts" / filename).write_text(script, encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                status = runner.run_pipeline(root)
            executed = (root / "executed.txt").read_text().splitlines()
            logs = list((root / "logs").glob("*.log"))
            self.assertEqual(len(logs), 1)
            return status, executed, logs[0].read_text(encoding="utf-8")

    def test_success_runs_all_steps_in_order(self):
        status, executed, log = self.run_fixture()
        self.assertEqual(status, 0)
        self.assertEqual(
            executed,
            [str(i) for i in range(1, len(runner.STEPS) + 1)],
        )
        self.assertIn("SUCCESS", log)
        self.assertIn(f"step {len(runner.STEPS)} output", log)

    def test_failure_stops_dependent_steps(self):
        for step in range(1, len(runner.STEPS) + 1):
            with self.subTest(step=step):
                status, executed, log = self.run_fixture(failing_step=step)
                self.assertEqual(status, 1)
                self.assertEqual(executed, [str(i) for i in range(1, step + 1)])
                self.assertIn("exit code 7", log)
                self.assertNotIn("SUCCESS", log)


if __name__ == "__main__":
    unittest.main()
