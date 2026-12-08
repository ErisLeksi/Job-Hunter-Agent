import json
import os
import sqlite3
import time
from pathlib import Path
from typing import List

import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv
from google import genai
from google.genai import types
from pydantic import BaseModel, Field

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "jobs.db"
PROFILE_PATH = BASE_DIR / "profile.json"
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) JobHunterScout/1.0"
}


class JobEvaluation(BaseModel):
    id: int = Field(description="The exact database ID of the job posting.")
    ai_score: int = Field(
        ge=0,
        le=100,
        description="Semantic fit score (0-100). Score < 60 if any dealbreaker applies.",
    )
    is_qualified: bool = Field(
        description="False if role violates region, degree, or experience dealbreakers."
    )
    reasoning: str = Field(
        description="Concise 1-2 sentence explanation of fit or exact reason for rejection."
    )


class EvaluationBatch(BaseModel):
    evaluations: List[JobEvaluation]


def load_profile() -> dict:
    if not PROFILE_PATH.exists():
        raise FileNotFoundError(f"Missing {PROFILE_PATH}. Create profile.json first.")
    return json.loads(PROFILE_PATH.read_text(encoding="utf-8"))


def fetch_jd_snippet(url: str, max_chars: int = 3500) -> str:
    """Fetches and cleans visible job description text from the posting URL."""
    if not url:
        return "No URL provided."
    try:
        resp = requests.get(url, headers=HEADERS, timeout=12)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")
        for tag in soup(["script", "style", "nav", "footer", "header"]):
            tag.decompose()
        text = " ".join(soup.get_text(separator=" ").split())
        return text[:max_chars] if text else "Empty page content."
    except Exception as exc:
        return f"Could not fetch description ({type(exc).__name__}). Evaluate from title/location."


def get_tier1_candidates(limit: int = 25) -> list[dict]:
    """Fetches un-notified jobs that passed Tier 1 heuristic filtering."""
    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        cur = conn.cursor()
        cur.execute(
            """
            SELECT id, company, title, location, source_portal, original_url, match_score, match_reason
            FROM jobs
            WHERE notified = 0
              AND match_score >= 75
              AND (match_reason IS NULL OR match_reason NOT LIKE '[AI]%')
            ORDER BY match_score DESC
            LIMIT ?
            """,
            (limit,),
        )
        return [dict(row) for row in cur.fetchall()]


def evaluate_batch_with_gemini(
    client: genai.Client, profile: dict, jobs_payload: list[dict]
) -> list[JobEvaluation]:
    prompt = f"""
You are a strict technical career agent evaluating job postings for a candidate.
Compare each job posting (including its scraped job description) against the candidate profile.

CRITICAL RULES:
1. Enforce ALL dealbreakers strictly (e.g., if the description requires 3+ years of experience, PhD/Master's enrollment, or residency in BC/Quebec/Alberta/US-only, set is_qualified=false and ai_score <= 40).
2. Reward strong alignment with the candidate's target roles, tech stack, and allowed regions (Ontario, PEI, Nova Scotia, New Brunswick, Saskatchewan, or Canada Remote) with scores 80-95.
3. Keep reasoning crisp (1-2 sentences) so it displays cleanly on a mobile Telegram alert card.

Candidate Profile:
{json.dumps(profile, indent=2)}

Candidate Jobs to Evaluate:
{json.dumps(jobs_payload, indent=2)}
"""

    response = client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=prompt,
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=EvaluationBatch,
            temperature=0.1,
        ),
    )

    if response.parsed:
        return response.parsed.evaluations

    data = json.loads(response.text)
    return [JobEvaluation(**item) for item in data.get("evaluations", [])]


def update_database(evaluations: list[JobEvaluation]) -> tuple[int, int]:
    approved = 0
    rejected = 0
    with sqlite3.connect(DB_PATH) as conn:
        cur = conn.cursor()
        for ev in evaluations:
            final_score = ev.ai_score if ev.is_qualified else min(ev.ai_score, 45)
            tagged_reason = f"[AI] {ev.reasoning}"
            cur.execute(
                """
                UPDATE jobs
                SET match_score = ?, match_reason = ?
                WHERE id = ?
                """,
                (final_score, tagged_reason, ev.id),
            )
            if final_score >= 80:
                approved += 1
            else:
                rejected += 1
        conn.commit()
    return approved, rejected


def run_ai_evaluator() -> None:
    if not GEMINI_API_KEY:
        raise ValueError("GEMINI_API_KEY is missing in .env")

    profile = load_profile()
    candidates = get_tier1_candidates(limit=25)

    if not candidates:
        print("[*] No new Tier-1 candidates awaiting AI evaluation.")
        return

    print(f"[*] Fetching job descriptions for {len(candidates)} Tier-1 candidates...")
    enriched_jobs = []
    for job in candidates:
        jd_text = fetch_jd_snippet(job["original_url"])
        enriched_jobs.append(
            {
                "id": job["id"],
                "company": job["company"],
                "title": job["title"],
                "location": job["location"],
                "description_excerpt": jd_text,
            }
        )
        time.sleep(0.4)

    client = genai.Client(api_key=GEMINI_API_KEY)
    total_approved = 0
    total_rejected = 0

    # Process in chunks of 10 to stay well within output token & rate limits
    batch_size = 10
    for i in range(0, len(enriched_jobs), batch_size):
        chunk = enriched_jobs[i : i + batch_size]
        print(f"[*] Evaluating batch {i // batch_size + 1} ({len(chunk)} roles) with Gemini...")
        results = evaluate_batch_with_gemini(client, profile, chunk)
        app_count, rej_count = update_database(results)
        total_approved += app_count
        total_rejected += rej_count

    print("=== AI Evaluation Complete ===")
    print(f"AI-Approved High-Signal Roles (>=80): {total_approved}")
    print(f"AI-Disqualified / Downgraded Roles: {total_rejected}")


if __name__ == "__main__":
    run_ai_evaluator()