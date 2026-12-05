import imaplib
import json
import os
import smtplib
import time
from datetime import datetime, timedelta, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path
from bs4 import BeautifulSoup
from google import genai
import requests
from pydantic import BaseModel

SEEN_FILE = Path("seen_jobs.json")

SEARCH_QUERIES = [
    "IT Project Manager",
    "Technical Project Manager",
    "Delivery Manager",
    "Technical Delivery Manager",
    "Program Manager",
    "Scrum Master",
    "AI Automation Manager",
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

# UPDATE THIS WITH YOUR REAL RESUME DETAILS
BASE_RESUME = """
Jignesh Shrimali
Senior IT Delivery & Project Leadership Professional
Experience: 20+ years in IT | 10+ years managing end-to-end delivery, technical projects, client stakeholders, and cross-functional Agile teams.
Core Skills: Project & Program Management, Agile/Scrum Delivery, Stakeholder Management, AI Automation Workflows, Risk & Release Management, P&L & Client Governance.
Preferred Locations: Ahmedabad, Gandhinagar, Bengaluru, Hyderabad, Remote.
"""


class TailoredApplication(BaseModel):
    title: str
    company: str
    location: str
    source: str
    url: str
    recruiter_email: str
    email_subject: str
    cover_email_body: str
    tailored_resume_text: str


class DigestResult(BaseModel):
    matches: list[TailoredApplication]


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
    trimmed = sorted(seen)[-1500:]
    SEEN_FILE.write_text(json.dumps(trimmed, indent=2), encoding="utf-8")


# ---------------------------------------------------------
# SOURCE 1: LinkedIn Public Jobs (Last 24 Hours - Free)
# ---------------------------------------------------------
def fetch_linkedin_jobs() -> list[dict]:
    jobs = []
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    }
    # f_TPR=r86400 strictly filters LinkedIn for the last 24 hours (86400 seconds)
    for query in SEARCH_QUERIES[:5]:
        url = "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
        params = {
            "keywords": query,
            "location": "India",
            "f_TPR": "r86400",
            "start": 0,
        }
        try:
            resp = requests.get(url, params=params, headers=headers, timeout=15)
            if resp.status_code != 200:
                continue
            soup = BeautifulSoup(resp.text, "html.parser")
            for card in soup.find_all("li"):
                title_el = card.find("h3", class_="base-search-card__title")
                comp_el = card.find("h4", class_="base-search-card__subtitle")
                loc_el = card.find("span", class_="job-search-card__location")
                link_el = card.find("a", class_="base-card__full-link")
                if not (title_el and link_el):
                    continue

                job_url = link_el["href"].split("?")[0]
                job_id = f"li_{job_url.split('-')[-1]}"
                jobs.append({
                    "id": job_id,
                    "title": title_el.get_text(strip=True),
                    "company": comp_el.get_text(strip=True) if comp_el else "Unknown",
                    "location": loc_el.get_text(strip=True) if loc_el else "India",
                    "source": "LinkedIn",
                    "url": job_url,
                    "description": f"{title_el.get_text(strip=True)} at {comp_el.get_text(strip=True) if comp_el else ''} ({loc_el.get_text(strip=True) if loc_el else 'India'})",
                })
            time.sleep(1.5)
        except Exception as exc:
            print(f"LinkedIn fetch warning for '{query}': {exc}")
    return jobs


# ---------------------------------------------------------
# SOURCE 2: Adzuna India API (Aggregates Naukri/Shine/etc.)
# ---------------------------------------------------------
def fetch_adzuna_jobs() -> list[dict]:
    app_id = os.environ.get("ADZUNA_APP_ID", "").strip()
    app_key = os.environ.get("ADZUNA_APP_KEY", "").strip()
    if not (app_id and app_key):
        print("INFO: ADZUNA_APP_ID or ADZUNA_APP_KEY not set, skipping Adzuna.")
        return []

    jobs = []
    for query in ["Project Manager", "Delivery Manager", "Scrum Master", "Program Manager"]:
        url = "https://api.adzuna.com/v1/api/jobs/in/search/1"
        params = {
            "app_id": app_id,
            "app_key": app_key,
            "what": query,
            "max_days_old": 1,
            "results_per_page": 25,
        }
        try:
            resp = requests.get(url, params=params, timeout=20)
            resp.raise_for_status()
            for item in resp.json().get("results", []):
                job_id = f"adz_{item.get('id')}"
                jobs.append({
                    "id": job_id,
                    "title": item.get("title", ""),
                    "company": (item.get("company") or {}).get("display_name", "Unknown"),
                    "location": (item.get("location") or {}).get("display_name", "India"),
                    "source": "Adzuna India",
                    "url": item.get("redirect_url", ""),
                    "description": (item.get("description") or "")[:1500],
                })
        except Exception as exc:
            print(f"Adzuna fetch warning for '{query}': {exc}")
    return jobs


# ---------------------------------------------------------
# SOURCE 3: Himalayas Global Remote API (Free, No Key)
# ---------------------------------------------------------
def fetch_remote_jobs() -> list[dict]:
    jobs = []
    cutoff = datetime.now(timezone.utc) - timedelta(hours=36)
    try:
        resp = requests.get("https://himalayas.app/jobs/api?limit=50", timeout=20)
        resp.raise_for_status()
        for item in resp.json().get("jobs", []):
            pub_ts = item.get("pubDate")
            if pub_ts:
                pub_dt = datetime.fromtimestamp(pub_ts, tz=timezone.utc)
                if pub_dt < cutoff:
                    continue
            title = item.get("title", "")
            if not any(k in title.lower() for k in ["manager", "scrum", "delivery", "program", "lead"]):
                continue
            job_id = f"him_{item.get('guid', title)}"
            jobs.append({
                "id": job_id,
                "title": title,
                "company": item.get("companyName", "Remote Company"),
                "location": "Remote (Global)",
                "source": "Himalayas Remote",
                "url": item.get("applicationLink") or item.get("guid", ""),
                "description": BeautifulSoup(item.get("description") or "", "html.parser").get_text(" ")[:1500],
            })
    except Exception as exc:
        print(f"Remote API warning: {exc}")
    return jobs


# ---------------------------------------------------------
# SOURCE 4: SerpApi Google Jobs (Backup)
# ---------------------------------------------------------
def fetch_serpapi_jobs() -> list[dict]:
    api_key = os.environ.get("JOB_API_KEY", "").strip()
    if not api_key:
        return []

    jobs = []
    for query in ["IT Project Manager", "Delivery Manager", "Scrum Master"]:
        params = {
            "engine": "google_jobs",
            "q": query,
            "location": "India",
            "chips": "date_posted:3days",
            "api_key": api_key,
        }
        try:
            resp = requests.get("https://serpapi.com/search.json", params=params, timeout=25)
            resp.raise_for_status()
            for item in resp.json().get("jobs_results", []):
                posted = ((item.get("detected_extensions") or {}).get("posted_at") or "").lower()
                if posted and not any(w in posted for w in ["hour", "minute", "today", "1 day"]):
                    continue
                apply_opts = item.get("apply_options") or []
                url = apply_opts[0].get("link") if apply_opts else item.get("share_link", "")
                if not url:
                    continue
                job_id = item.get("job_id") or f"serp_{item.get('title')}|{item.get('company_name')}"
                jobs.append({
                    "id": job_id,
                    "title": item.get("title", ""),
                    "company": item.get("company_name", ""),
                    "location": item.get("location", "India"),
                    "source": "Google Jobs",
                    "url": url,
                    "description": (item.get("description") or "")[:1500],
                })
        except Exception as exc:
            print(f"SerpApi warning for '{query}': {exc}")
    return jobs


def generate_tailored_applications(jobs: list[dict]) -> list[TailoredApplication]:
    if not jobs:
        return []

    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    prompt = f"""
You are an executive job search agent acting on behalf of the candidate below.
Review these fresh jobs (posted in the last 24 hours) across LinkedIn, Indian job boards (Adzuna), and Remote portals.

Candidate Profile:
{BASE_RESUME}

Target Roles:
{TARGET_ROLES}

Rules:
1. Pick ONLY relevant senior IT roles (Project/Program/Delivery Manager, Scrum Master, AI Automation Manager, Engagement Manager).
2. Location must be Ahmedabad, Gandhinagar, Bengaluru, Hyderabad, India-wide, or Remote. Exclude US/UK-only on-site roles.
3. For each selected job:
   - Extract any HR/recruiter email address if found in the description (otherwise "").
   - Write a crisp, high-impact email subject line and personalized cover email tailored to that company and role.
   - Generate a tailored version of the candidate's resume (Executive Summary + Key Achievements + Core Skills) matching the job's keywords.

Candidate Jobs (JSON):
{json.dumps(jobs[:35], ensure_ascii=False)}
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


def create_gmail_drafts_and_digest(matches: list[TailoredApplication], total_scanned: int) -> None:
    gmail_user = os.environ["GMAIL_USER"]
    app_password = os.environ["GMAIL_APP_PASSWORD"]
    to_email = os.environ["TO_EMAIL"]

    if matches:
        imap = imaplib.IMAP4_SSL("imap.gmail.com")
        imap.login(gmail_user, app_password)

        digest_lines = [
            f"Found {len(matches)} fresh matching roles (scanned {total_scanned} new jobs across LinkedIn, Adzuna India & Remote boards).\n",
            "Tailored Cover Emails & Resumes have been saved directly in your Gmail DRAFTS folder!\n",
        ]

        for idx, job in enumerate(matches, 1):
            msg = MIMEMultipart()
            msg["From"] = gmail_user
            if job.recruiter_email:
                msg["To"] = job.recruiter_email
            msg["Subject"] = f"[Job Draft] {job.email_subject}"

            draft_body = f"""APPLY URL: {job.url}
SOURCE: {job.source} | COMPANY: {job.company} | LOCATION: {job.location}

==================================================
COVER EMAIL DRAFT
==================================================
{job.cover_email_body}

==================================================
TAILORED RESUME
==================================================
{job.tailored_resume_text}
"""
            msg.attach(MIMEText(draft_body, "plain", "utf-8"))
            imap.append('"[Gmail]/Drafts"', "", imaplib.Time2Internaldate(time.time()), msg.as_bytes())

            digest_lines.append(f"{idx}. {job.title} — {job.company} ({job.location}) [{job.source}]")
            digest_lines.append(f"   Apply: {job.url}\n")

        imap.logout()
        subject = f"Job Hunter Agent: {len(matches)} New Roles Drafted in Gmail"
    else:
        digest_lines = [
            f"Agent completed scan of {total_scanned} new jobs across LinkedIn, Adzuna India & Remote boards. 0 exact senior matches in this run."
        ]
        subject = "Job Hunter Agent: Scan Complete (0 Matches)"

    summary_msg = MIMEMultipart()
    summary_msg["From"] = gmail_user
    summary_msg["To"] = to_email
    summary_msg["Subject"] = subject
    summary_msg.attach(MIMEText("\n".join(digest_lines), "plain", "utf-8"))

    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
        server.login(gmail_user, app_password)
        server.send_message(summary_msg)
    print(f"Summary email sent & {len(matches)} drafts created.")


def main() -> None:
    seen = load_seen_jobs()

    all_raw = []
    all_raw.extend(fetch_linkedin_jobs())
    all_raw.extend(fetch_adzuna_jobs())
    all_raw.extend(fetch_remote_jobs())
    all_raw.extend(fetch_serpapi_jobs())

    unique_new = []
    seen_signatures = set()
    for job in all_raw:
        jid = job.get("id")
        sig = f"{job.get('title', '').lower()}|{job.get('company', '').lower()}"
        if not jid or jid in seen or sig in seen_signatures:
            continue
        seen_signatures.add(sig)
        unique_new.append(job)

    print(f"Total fetched: {len(all_raw)} | Unique unseen (last 24h): {len(unique_new)}")

    matches = generate_tailored_applications(unique_new) if unique_new else []
    print(f"Matched & Tailored by Gemini: {len(matches)}")

    create_gmail_drafts_and_digest(matches, total_scanned=len(unique_new))

    for j in unique_new:
        seen.add(j["id"])
    save_seen_jobs(seen)


if __name__ == "__main__":
    main()