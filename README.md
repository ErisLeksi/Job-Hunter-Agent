# 🎯 Job-Hunter-Agent

An automated four-stage job-hunting pipeline built in Python to collect, filter, evaluate, and alert on early-career software roles across Canada and North America.

---

## 📌 Overview

`Job-Hunter-Agent` runs a decoupled four-stage pipeline backed by SQLite (`jobs.db`) for deduplication and run state, Google GenAI (`gemini-3.5-flash-lite`) for semantic evaluation against `profile.json`, and Telegram for real-time match alerts:

1. **Ingestion (`collector.py`)** — Pulls listings from LinkedIn, Indeed, Glassdoor, Google for Jobs, Wellfound, Canada Job Bank's Atom feed, and Greenhouse ATS boards, deduplicating by URL in SQLite.
2. **Tier-1 Heuristic Filter (`matcher.py`)** — Applies fast deterministic rules and regex checks across indexed listings to prune irrelevant roles and seniority mismatches before calling the LLM.
3. **Tier-2 AI Evaluator (`aiEvaluator.py`)** — Evaluates qualifying Tier-1 candidates against `profile.json` and full job descriptions using structured JSON output (`gemini-3.5-flash-lite`) to score fit and catch dealbreakers.
4. **Telegram Dispatch (`notifier.py`)** — Sends alerts for high-scoring, un-notified roles (`score >= 80`) and marks them notified so duplicates aren't resent.

Orchestration in `main.py` runs all four stages sequentially with UTF-8 logging (`agent.log`), stale/active lockfile protection (`.pipeline.lock`), and fault-tolerant stage continuation.

---

## 📐 Architecture

```text
[7 Job Boards & Feeds]
         │
         ▼
   collector.py ──▶ jobs.db (SQLite)
                        │
                        ▼
                    matcher.py (Tier-1 Heuristics)
                        │
                        ▼
                  aiEvaluator.py (Gemini 3.5 Flash-Lite)
                        │
                        ▼
                    notifier.py ──▶ Telegram Alerts
```

---

## 🌐 Target Sources

| Source | Method |
| :--- | :--- |
| LinkedIn, Indeed, Glassdoor | `python-jobspy` |
| Google for Jobs | Search parser |
| Wellfound | Web parser |
| Canada Job Bank | Atom XML feed |
| Greenhouse ATS | Public REST API |

---

## 🛠️ Tech Stack

- **Language:** Python 3.10+
- **Database:** SQLite (`jobs.db`)
- **AI Evaluation:** `google-genai` (`gemini-3.5-flash-lite`) + Pydantic schemas
- **Notifications:** Telegram Bot API
- **Scheduling:** Windows Task Scheduler

---

## 🚀 Setup & Usage

1. Install dependencies and configure your `.env` (Gemini API key, Telegram bot token/chat ID) and `profile.json`.
2. Run the full pipeline manually:
   ```cmd
   python main.py
   ```
3. **Automated Scheduling:** Scheduled to run automatically via Windows Task Scheduler (`python main.py` with working directory set to the project folder), logging runs to `agent.log`.