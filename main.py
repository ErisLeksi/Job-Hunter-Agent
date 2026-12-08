import logging
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
LOCK_FILE = BASE_DIR / ".pipeline.lock"
LOG_FILE = BASE_DIR / "agent.log"
LOCK_MAX_AGE_SECONDS = 7200  # 2 hours

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(LOG_FILE, encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)


def _is_pid_running(pid: int) -> bool:
    """Best-effort check for whether a lock-holding PID is still alive."""
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        # Process exists, owned by another user/session
        return True
    except OSError:
        return False


def acquire_lock() -> bool:
    """Prevents overlapping runs unless the lock is stale or belongs to a dead PID."""
    if LOCK_FILE.exists():
        age = time.time() - LOCK_FILE.stat().st_mtime
        raw_pid = LOCK_FILE.read_text(encoding="utf-8").strip()
        pid = int(raw_pid) if raw_pid.isdigit() else -1

        if age < LOCK_MAX_AGE_SECONDS and _is_pid_running(pid):
            logging.warning(
                "Pipeline already running (PID %s, age %.0fs). Exiting.",
                pid,
                age,
            )
            return False

        logging.warning(
            "Removing stale lock file (PID %s, age %.0fs).",
            pid,
            age,
        )
        release_lock()

    LOCK_FILE.write_text(str(os.getpid()), encoding="utf-8")
    return True


def release_lock() -> None:
    """Removes the active execution lock safely."""
    try:
        if LOCK_FILE.exists():
            LOCK_FILE.unlink()
    except OSError as exc:
        logging.warning("Could not remove lock file %s: %s", LOCK_FILE, exc)


def run_stage(script_name: str, stage_label: str) -> bool:
    """Runs a pipeline step as a subprocess with UTF-8 output capture."""
    script_path = BASE_DIR / script_name
    if not script_path.is_file():
        logging.error("[%s] Missing script: %s", stage_label, script_path)
        return False

    logging.info("--- Starting %s (%s) ---", stage_label, script_name)
    start_time = time.perf_counter()

    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"

    try:
        result = subprocess.run(
            [sys.executable, str(script_path)],
            cwd=BASE_DIR,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            check=False,
        )

        for line in result.stdout.splitlines():
            if line.strip():
                logging.info("  [%s] %s", script_name, line)

        for line in result.stderr.splitlines():
            if line.strip():
                logging.warning("  [%s STDERR] %s", script_name, line)

        elapsed = round(time.perf_counter() - start_time, 2)
        if result.returncode == 0:
            logging.info("--- Completed %s in %ss ---", stage_label, elapsed)
            return True

        logging.error(
            "--- Failed %s (exit code %s) in %ss ---",
            stage_label,
            result.returncode,
            elapsed,
        )
        return False

    except Exception:
        elapsed = round(time.perf_counter() - start_time, 2)
        logging.exception("Unexpected error in %s after %ss", stage_label, elapsed)
        return False


def run_pipeline() -> int:
    """Executes the 4-stage Job Hunter Agent pipeline."""
    if not acquire_lock():
        return 1

    pipeline_start = time.perf_counter()
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    logging.info("=" * 50)
    logging.info("Job Hunter Agent started @ %s", timestamp)
    logging.info("=" * 50)

    stage_results: dict[str, bool] = {}

    try:
        stage_results["ingestion"] = run_stage("collector.py", "1. Ingestion")
        if not stage_results["ingestion"]:
            logging.warning("Ingestion had issues; continuing with existing jobs.")

        stage_results["matcher"] = run_stage("matcher.py", "2. Tier-1 Filter")
        if not stage_results["matcher"]:
            logging.warning("Tier-1 filter had issues; continuing to AI evaluator.")

        stage_results["ai"] = run_stage("aiEvaluator.py", "3. Tier-2 AI Evaluator")
        if not stage_results["ai"]:
            logging.warning("AI evaluator had issues; continuing to notifier.")

        stage_results["notifier"] = run_stage("notifier.py", "4. Telegram Notifier")

        return 0 if all(stage_results.values()) else 1

    finally:
        release_lock()
        total_time = round(time.perf_counter() - pipeline_start, 2)
        logging.info("Pipeline finished in %ss.", total_time)


if __name__ == "__main__":
    sys.exit(run_pipeline())