"""Run pipeline stages in order and stop if any stage fails."""
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
STEPS = (
    ("Prepare CSV", "prepare_data.py"),
    ("Load raw data into PostgreSQL", "load_postgres.py"),
    ("Transform and validate PostgreSQL", "transform_postgres.py"),
    ("Build customer analytics", "customer_analytics.py"),
)

def run_pipeline(project_root=ROOT):
    log_directory = project_root / "logs"
    log_directory.mkdir(parents=True, exist_ok=True)
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "_" + uuid4().hex[:8]
    log_path = log_directory / f"pipeline_{run_id}.log"
    started = perf_counter()

    with log_path.open("w", encoding="utf-8") as log:
        def report(message):
            print(message, flush=True)
            log.write(message + "\n")
            log.flush()

        report(f"Pipeline started. Log: {log_path}")
        for number, (name, script) in enumerate(STEPS, start=1):
            report(f"\n[{number}/{len(STEPS)}] START: {name}")
            step_started = perf_counter()
            try:
                # Use this same Python interpreter, even if Python isn't on PATH.
                # An argument list handles spaces in paths without shell quoting.
                result = subprocess.run(
                    [sys.executable, "-u", str(project_root / "scripts" / script)],
                    cwd=project_root,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    check=False,
                )
            except (OSError, KeyboardInterrupt) as error:
                report(f"FAILED: {name}: {type(error).__name__}: {error}")
                report("Pipeline stopped. Later steps were not started.")
                return 1

            # These scripts produce small summaries, collected when each step ends.
            if result.stdout:
                report(result.stdout.rstrip())
            elapsed = perf_counter() - step_started
            if result.returncode != 0:
                report(f"FAILED: {name} ({elapsed:.2f}s, exit code {result.returncode})")
                report(f"Pipeline failed after {perf_counter() - started:.2f}s. Later steps were not started.")
                report("Earlier completed steps remain saved; the entire pipeline is not one transaction.")
                return 1
            report(f"PASS: {name} ({elapsed:.2f}s)")

        report(f"\nSUCCESS: all {len(STEPS)} steps passed in {perf_counter() - started:.2f}s.")
        report("Updated PostgreSQL database configured by PGDATABASE.")
    return 0


if __name__ == "__main__":
    raise SystemExit(run_pipeline())
