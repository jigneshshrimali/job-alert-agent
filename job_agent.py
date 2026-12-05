import json
import os
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from google import genai
import requests
from pydantic import BaseModel

SEEN_FILE = Path("seen_jobs.json")
SERPAPI_URL = "https://serpapi.com/search.json"

SEARCH_QUERIES = [
    "Delivery Manager",
    "Project Manager",
    "Technical Project Manager",
    "AI Automation Manager",
    "Client Delivery Manager",
]

TARGET_ROLES = [
    "AI Automation Manager",
    "Project Manager",
    "Delivery Manager",
    "Technical Project Manager",
    "Client Delivery Manager",
    "Client Stakeholder Manager",
    "Program Manager",
    "Engagement Manager",
    "Scrum Master",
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
    raw = SEEN_FILE.read_text(encoding="utf-8").strip()
    if not raw:
        return set()
    try:
        data = json.loads(raw)
        return set(data) if isinstance(data, list) else set()
    except json.JSONDecodeError:
        return set()


def save_seen_jobs(seen: set[str]) -> None:
    # Keep the most recent 1,000 IDs so the file stays compact
    trimmed = sorted(seen)[-1000:]
    SEEN_FILE.write_text(json.dumps(trimmed, indent=2), encoding="utf-8")


def extract_apply_link(job: dict) -> str:
    apply_options = job.get("apply_options") or []
    if apply_options and isinstance(apply_options, list):
        link = apply_options[0].get("link")
        if link:
            return link
    return job.get("share_link") or ""


def fetch_candidate_jobs() -> list[dict]:
    api_key = os.environ.get("JOB_API_KEY", "").strip()
    if not api_key:
        print("WARNING: JOB_API_KEY is missing.")
        return []

    jobs_by_id: dict[str, dict] = {}
    location = os.environ.get("JOB_LOCATION", "India").strip()

    for query in SEARCH_QUERIES:
        params = {
            "engine": "google_jobs",
            "q": query,
            "location": location,
            "chips": "date_posted:today",
            "api_key": api_key,
        }
        try:
            resp = requests.get(SERPAPI_URL, params=params, timeout=30)
            resp.raise_for_status()
            payload = resp.json()
        except Exception as exc:
            print(f"Fetch error for query '{query}': {exc}")
            continue

        for item in payload.get("jobs_results", []):
            url = extract_apply_link(item)
            if not url:
                continue

            job_id = item.get("job_id") or f"{item.get('title','')}|{item.get('company_name','')}"
            jobs_by_id[job_id] = {
                "id": job_id,
                "title": item.get("title", ""),
                "company": item.get("company_name", ""),
                "location": item.get("location", ""),
                "via": item.get("via", ""),
                "url": url,
                "summary": (item.get("description") or "")[:600],
            }

    return list(jobs_by_id.values())


def filter_with_gemini(jobs: list[dict]) -> list[MatchedJob]:
    if not jobs:
        return []

    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    prompt = f"""
You are screening job postings for a senior IT delivery and project leadership professional
(20+ years in IT, 10+ years managing delivery, technical projects, client stakeholders, and cross-functional teams).

Preferred locations: Ahmedabad, Gandhinagar, Bengaluru, Hyderabad, or Remote (India / Global).

Target roles:
{TARGET_ROLES}

Select roles that fit senior delivery, technical project/program management, client delivery/stakeholder
management, or AI automation management in the preferred locations or remote. Exclude purely junior/entry
roles, unrelated non-tech roles, or postings with missing/empty URLs.

Candidate jobs (JSON):
{json.dumps(jobs[:30], ensure_ascii=False)}
"""
    response = client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=prompt,
        config={
            "response_mime_type": "application/json",
            "response_schema": DigestResult,
        },
    )
    parsed = DigestResult.model_validate_json(response.text)
    return [m for m in parsed.matches if m.url]


def send_email(matches: list[MatchedJob], total_new: int) -> None:
    send_empty = os.environ.get("SEND_EMPTY_DIGEST", "false").lower() == "true"
    if not matches and not send_empty:
        print("No matching jobs to email.")
        return

    gmail_user = os.environ["GMAIL_USER"]
    app_password = os.environ["GMAIL_APP_PASSWORD"]
    to_email = os.environ["TO_EMAIL"]

    if matches:
        lines = ["New matching job postings found:\n"]
        for job in matches:
            lines.append(f"- {job.title} | {job.company} ({job.location})")
            lines.append(f"  Why fit: {job.why_fit}")
            lines.append(f"  Apply/Link: {job.url}\n")
        subject = f"Job Alert: {len(matches)} Matching Role(s) Found"
    else:
        lines = [f"Workflow ran successfully. Checked {total_new} new job(s), with 0 matches for your target roles."]
        subject = "Job Alert Agent: Test Run Complete (0 Matches)"

    msg = MIMEMultipart()
    msg["From"] = gmail_user
    msg["To"] = to_email
    msg["Subject"] = subject
    msg.attach(MIMEText("\n".join(lines), "plain", "utf-8"))

    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
        server.login(gmail_user, app_password)
        server.send_message(msg)
    print(f"Email sent to {to_email} with subject: {subject}")


def main() -> None:
    seen = load_seen_jobs()
    raw_jobs = fetch_candidate_jobs()
    new_jobs = [j for j in raw_jobs if j.get("id") and j["id"] not in seen]

    print(f"Fetched: {len(raw_jobs)} | New (unseen): {len(new_jobs)}")

    matches = filter_with_gemini(new_jobs) if new_jobs else []
    print(f"Matched by Gemini: {len(matches)}")

    send_email(matches, total_new=len(new_jobs))

    for j in new_jobs:
        seen.add(j["id"])
    save_seen_jobs(seen)
    print(f"Total seen IDs saved: {len(seen)}")


if __name__ == "__main__":
    main()