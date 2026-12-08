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

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(LOG_FILE, encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)


def acquire_lock() -> bool:
    """Prevents overlapping runs if a previous execution is still active."""
    if LOCK_FILE.exists():
        age = time.time() - LOCK_FILE.stat().st_mtime
        if age < 7200:
            logging.warning(
                "Pipeline is already running (.pipeline.lock exists). Exiting."
            )
            return False
        logging.warning("Found stale lock file (>2h old). Overriding lock.")
    LOCK_FILE.write_text(str(os.getpid()), encoding="utf-8")
    return True


def release_lock() -> None:
    """Removes the active execution lock."""
    if LOCK_FILE.exists():
        LOCK_FILE.unlink()


def run_stage(script_name: str, stage_label: str) -> bool:
    """Executes a pipeline module as a subprocess with UTF-8 output handling."""
    script_path = BASE_DIR / script_name
    if not script_path.exists():
        logging.error("[%s] Missing file: %s", stage_label, script_name)
        return False

    logging.info("--- Starting Stage: %s (%s) ---", stage_label, script_name)
    start_time = time.time()

    try:
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"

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

        if result.stdout.strip():
            for line in result.stdout.strip().splitlines():
                logging.info("  [%s] %s", script_name, line)

        if result.stderr.strip():
            for line in result.stderr.strip().splitlines():
                logging.warning("  [%s STDERR] %s", script_name, line)

        elapsed = round(time.time() - start_time, 2)
        if result.returncode == 0:
            logging.info(
                "--- Completed Stage: %s in %ss ---", stage_label, elapsed
            )
            return True

        logging.error(
            "--- Stage Failed: %s exited with code %s (%ss) ---",
            stage_label,
            result.returncode,
            elapsed,
        )
        return False

    except Exception:
        logging.exception("Unexpected crash during %s", stage_label)
        return False


def run_pipeline() -> None:
    """Runs the end-to-end 4-stage Job Hunter Agent pipeline."""
    if not acquire_lock():
        return

    pipeline_start = time.time()
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    logging.info("==================================================")
    logging.info("Job Hunter Agent Pipeline Started @ %s", timestamp)
    logging.info("==================================================")

    try:
        collected_ok = run_stage("collector.py", "1. Ingestion")
        if not collected_ok:
            logging.warning(
                "Ingestion reported errors, continuing to evaluate existing DB rows..."
            )

        matched_ok = run_stage("matcher.py", "2. Tier-1 Heuristic Filter")
        if not matched_ok:
            logging.warning(
                "Tier-1 filter reported errors, continuing to AI evaluation..."
            )

        ai_ok = run_stage("ai_evaluator.py", "3. Tier-2 AI Reasoning Agent")
        if not ai_ok:
            logging.warning(
                "AI evaluation reported errors, continuing to check un-notified matches..."
            )

        run_stage("notifier.py", "4. Telegram Dispatch")

    finally:
        release_lock()
        total_time = round(time.time() - pipeline_start, 2)
        logging.info("Pipeline cycle finished in %ss.\n", total_time)


if __name__ == "__main__":
    run_pipeline()