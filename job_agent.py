import json
import os
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from google import genai
from pydantic import BaseModel

SEEN_FILE = Path("seen_jobs.json")

TARGET_ROLES = [
    "AI Automation Manager",
    "Project Manager",
    "Delivery Manager",
    "Technical Project Manager",
    "Client Delivery Manager",
    "Client Stakeholder Manager",
]


class MatchedJob(BaseModel):
    title: str
    company: str
    location: str
    url: str
    why_fit: str


class DigestResult(BaseModel):
    matches: list[MatchedJob]


def load_seen_jobs() -> set[str]:
    if not SEEN_FILE.exists():
        return set()
    return set(json.loads(SEEN_FILE.read_text(encoding="utf-8")))


def save_seen_jobs(seen: set[str]) -> None:
    SEEN_FILE.write_text(json.dumps(sorted(seen), indent=2), encoding="utf-8")


def fetch_candidate_jobs() -> list[dict]:
    # Replace with your chosen job/search API or feed fetcher.
    # Normalize each item to: {"id": ..., "title": ..., "company": ..., "location": ..., "url": ..., "summary": ...}
    return []


def filter_with_gemini(jobs: list[dict]) -> list[MatchedJob]:
    if not jobs:
        return []
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    prompt = f"""
Filter these job postings for a senior/lead manager targeting these roles:
{TARGET_ROLES}

Include lead/engagement/program/delivery/automation management roles that match senior client delivery,
technical project/program management, or AI automation leadership. Exclude junior/individual-contributor
roles or unrelated domains.

Jobs:
{json.dumps(jobs, ensure_ascii=False)}
"""
    response = client.models.generate_content(
        model="gemini-2.5-flash",
        contents=prompt,
        config={
            "response_mime_type": "application/json",
            "response_schema": DigestResult,
        },
    )
    parsed = DigestResult.model_validate_json(response.text)
    return parsed.matches


def send_email(matches: list[MatchedJob]) -> None:
    if not matches:
        return
    gmail_user = os.environ["GMAIL_USER"]
    app_password = os.environ["GMAIL_APP_PASSWORD"]
    to_email = os.environ["TO_EMAIL"]

    lines = ["New matching job postings found:\n"]
    for job in matches:
        lines.append(f"- {job.title} | {job.company} ({job.location})")
        lines.append(f"  Reason: {job.why_fit}")
        lines.append(f"  Link: {job.url}\n")

    msg = MIMEMultipart()
    msg["From"] = gmail_user
    msg["To"] = to_email
    msg["Subject"] = f"Job Alert: {len(matches)} Matching Role(s) Found"
    msg.attach(MIMEText("\n".join(lines), "plain", "utf-8"))

    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
        server.login(gmail_user, app_password)
        server.send_message(msg)


def main() -> None:
    seen = load_seen_jobs()
    raw_jobs = fetch_candidate_jobs()
    new_jobs = [j for j in raw_jobs if j.get("id") and j["id"] not in seen]

    if not new_jobs:
        return

    matches = filter_with_gemini(new_jobs)
    send_email(matches)

    for j in new_jobs:
        seen.add(j["id"])
    save_seen_jobs(seen)


if __name__ == "__main__":
    main()