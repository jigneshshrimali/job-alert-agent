import hashlib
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
MAX_MATCHES = 10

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

GUJARAT_LOCATIONS = [
    "Ahmedabad, Gujarat, India",
    "Gandhinagar, Gujarat, India",
    "Vadodara, Gujarat, India",
]

GUJARAT_CITIES = ("ahmedabad", "gandhinagar", "vadodara", "gujarat", "gift city")
REMOTE_MARKERS = ("remote", "work from home", "wfh", "anywhere", "distributed")
BLOCKED_ONSITE_CITIES = (
    "bengaluru", "bangalore", "hyderabad", "pune", "mumbai", "chennai",
    "delhi", "ncr", "gurugram", "gurgaon", "noida", "kolkata", "kochi",
    "jaipur", "indore", "coimbatore",
)

BASE_RESUME = """
Jigneshkumar Shrimali (Gandhinagar, Gujarat, India)
Independent Technical & AI Delivery Consultant | Former Delivery Manager (DXFactor Solutions)
Experience: 20+ years in IT across delivery management, project/program leadership, Agile/Scrum/Hybrid, UI/UX, and Comprehensive Risk Management.
AI & Automation: Built 25+ AI, data, and workflow prototypes using Python, REST APIs, MCP, n8n, Gemini, Claude, and ChatGPT.
Location Preference: Strictly Ahmedabad, Gandhinagar, Vadodara (Gujarat) OR Remote (India / Global). No in-office roles outside Gujarat.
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
    trimmed = sorted(seen)[-2000:]
    SEEN_FILE.write_text(json.dumps(trimmed, indent=2), encoding="utf-8")


def make_job_id(prefix: str, value: str) -> str:
    digest = hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]
    return f"{prefix}_{digest}"


def is_allowed_location(title: str, location: str, description: str) -> bool:
    loc = (location or "").lower()
    text = f"{title} {location} {description}".lower()

    has_gujarat = any(k in loc or k in text for k in GUJARAT_CITIES)
    has_remote = any(k in loc or k in text for k in REMOTE_MARKERS)
    has_blocked_city = any(k in loc for k in BLOCKED_ONSITE_CITIES)

    if has_gujarat and not has_blocked_city:
        return True
    if has_remote and not has_blocked_city:
        return True
    return False


# ---------------------------------------------------------
# SOURCE 1: LinkedIn Public Jobs (Last 24 Hours - Free)
# ---------------------------------------------------------
def fetch_linkedin_jobs() -> list[dict]:
    jobs = []
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    }
    search_targets = [
        ("Project Manager", "Ahmedabad, Gujarat, India"),
        ("Delivery Manager", "Ahmedabad, Gujarat, India"),
        ("Project Manager", "Gandhinagar, Gujarat, India"),
        ("Project Manager", "Vadodara, Gujarat, India"),
        ("Delivery Manager Remote", "India"),
        ("Project Manager Remote", "India"),
        ("Scrum Master Remote", "India"),
        ("Program Manager Remote", "India"),
    ]
    for query, loc in search_targets:
        url = "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
        params = {
            "keywords": query,
            "location": loc,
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
                title = title_el.get_text(strip=True)
                company = comp_el.get_text(strip=True) if comp_el else "Unknown"
                location = loc_el.get_text(strip=True) if loc_el else loc
                jobs.append({
                    "id": make_job_id("li", job_url),
                    "title": title,
                    "company": company,
                    "location": location,
                    "source": "LinkedIn",
                    "url": job_url,
                    "description": f"{title} at {company} ({location})",
                })
            time.sleep(1.2)
        except Exception as exc:
            print(f"LinkedIn fetch warning for '{query}' ({loc}): {exc}")
    return jobs


# ---------------------------------------------------------
# SOURCE 2: Adzuna India API (Gujarat + Remote focus)
# ---------------------------------------------------------
def fetch_adzuna_jobs() -> list[dict]:
    app_id = os.environ.get("ADZUNA_APP_ID", "").strip()
    app_key = os.environ.get("ADZUNA_APP_KEY", "").strip()
    if not (app_id and app_key):
        print("INFO: ADZUNA_APP_ID or ADZUNA_APP_KEY not set, skipping Adzuna.")
        return []

    jobs = []
    targets = [
        ("Project Manager", "Ahmedabad"),
        ("Delivery Manager", "Ahmedabad"),
        ("Project Manager", "Vadodara"),
        ("Delivery Manager", "Gujarat"),
        ("Project Manager remote", "India"),
    ]
    for query, where in targets:
        url = "https://api.adzuna.com/v1/api/jobs/in/search/1"
        params = {
            "app_id": app_id,
            "app_key": app_key,
            "what": query,
            "where": where,
            "max_days_old": 2,
            "results_per_page": 25,
        }
        try:
            resp = requests.get(url, params=params, timeout=20)
            resp.raise_for_status()
            for item in resp.json().get("results", []):
                raw_id = str(item.get("id", item.get("redirect_url", "")))
                jobs.append({
                    "id": make_job_id("adz", raw_id),
                    "title": item.get("title", ""),
                    "company": (item.get("company") or {}).get("display_name", "Unknown"),
                    "location": (item.get("location") or {}).get("display_name", where),
                    "source": "Adzuna India",
                    "url": item.get("redirect_url", ""),
                    "description": (item.get("description") or "")[:1500],
                })
        except Exception as exc:
            print(f"Adzuna fetch warning for '{query}' ({where}): {exc}")
    return jobs


# ---------------------------------------------------------
# SOURCE 3: Himalayas Global Remote API (Free, No Key)
# ---------------------------------------------------------
def fetch_remote_jobs() -> list[dict]:
    jobs = []
    cutoff = datetime.now(timezone.utc) - timedelta(hours=48)
    try:
        resp = requests.get("https://himalayas.app/jobs/api?limit=100", timeout=20)
        resp.raise_for_status()
        for item in resp.json().get("jobs", []):
            pub_ts = item.get("pubDate")
            if pub_ts:
                pub_dt = datetime.fromtimestamp(pub_ts, tz=timezone.utc)
                if pub_dt < cutoff:
                    continue
            title = item.get("title", "")
            if not any(k in title.lower() for k in ["manager", "scrum", "delivery", "program", "lead", "pmo"]):
                continue
            url = item.get("applicationLink") or item.get("guid", "")
            jobs.append({
                "id": make_job_id("him", str(item.get("guid") or url or title)),
                "title": title,
                "company": item.get("companyName", "Remote Company"),
                "location": "Remote (Global)",
                "source": "Himalayas Remote",
                "url": url,
                "description": BeautifulSoup(item.get("description") or "", "html.parser").get_text(" ")[:1500],
            })
    except Exception as exc:
        print(f"Remote API warning: {exc}")
    return jobs


# ---------------------------------------------------------
# SOURCE 4: SerpApi Google Jobs (Gujarat + Remote)
# ---------------------------------------------------------
def fetch_serpapi_jobs() -> list[dict]:
    api_key = os.environ.get("JOB_API_KEY", "").strip()
    if not api_key:
        return []

    jobs = []
    queries = [
        ("IT Project Manager OR Delivery Manager", "Ahmedabad, Gujarat, India"),
        ("Project Manager OR Scrum Master", "Vadodara, Gujarat, India"),
        ("Delivery Manager OR Program Manager Remote", "India"),
    ]
    for query, location in queries:
        params = {
            "engine": "google_jobs",
            "q": query,
            "location": location,
            "chips": "date_posted:3days",
            "api_key": api_key,
        }
        try:
            resp = requests.get("https://serpapi.com/search.json", params=params, timeout=25)
            resp.raise_for_status()
            for item in resp.json().get("jobs_results", []):
                apply_opts = item.get("apply_options") or []
                url = apply_opts[0].get("link") if apply_opts else item.get("share_link", "")
                if not url:
                    continue
                raw_id = item.get("job_id") or f"{item.get('title')}|{item.get('company_name')}"
                jobs.append({
                    "id": make_job_id("serp", str(raw_id)),
                    "title": item.get("title", ""),
                    "company": item.get("company_name", ""),
                    "location": item.get("location", location),
                    "source": "Google Jobs",
                    "url": url,
                    "description": (item.get("description") or "")[:1500],
                })
        except Exception as exc:
            print(f"SerpApi warning for '{query}' ({location}): {exc}")
    return jobs


# ---------------------------------------------------------
# SOURCE 5: Google Careers (Gujarat / Remote via SerpApi)
# ---------------------------------------------------------
def fetch_google_careers_jobs() -> list[dict]:
    api_key = os.environ.get("JOB_API_KEY", "").strip()
    if not api_key:
        return []

    jobs = []
    queries = [
        'site:google.com/about/careers/applications/jobs/results ("Program Manager" OR "Delivery") ("Ahmedabad" OR "Gandhinagar" OR "Vadodara" OR "Gujarat" OR "Remote")',
        'site:google.com/about/careers/applications/jobs/results ("AI" OR "Technical Program") "Remote" India',
    ]
    for q in queries:
        params = {
            "engine": "google",
            "q": q,
            "tbs": "qdr:w",
            "api_key": api_key,
        }
        try:
            resp = requests.get("https://serpapi.com/search.json", params=params, timeout=25)
            resp.raise_for_status()
            for item in resp.json().get("organic_results", []):
                link = item.get("link", "")
                if "google.com/about/careers/applications/jobs/results" not in link:
                    continue
                title = item.get("title", "").split(" - Google Careers")[0].strip()
                snippet = item.get("snippet", "")
                jobs.append({
                    "id": make_job_id("gcar", link),
                    "title": title,
                    "company": "Google",
                    "location": "Remote / Check Gujarat Eligibility",
                    "source": "Google Careers",
                    "url": link,
                    "description": snippet[:1500],
                })
        except Exception as exc:
            print(f"Google Careers warning for '{q}': {exc}")
    return jobs


def generate_tailored_applications(jobs: list[dict]) -> list[TailoredApplication]:
    if not jobs:
        return []

    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    prompt = f"""
You are an executive job search agent acting on behalf of the candidate below.
Review these pre-filtered jobs across LinkedIn, Adzuna India, Himalayas Remote, Google Jobs, and Google Careers.

Candidate Profile:
{BASE_RESUME}

Target Roles:
{TARGET_ROLES}

Strict Rules:
1. Select up to {MAX_MATCHES} strongest matching senior IT roles (aim for {MAX_MATCHES} matches if enough relevant jobs exist in the input list).
2. LOCATION RULE (NON-NEGOTIABLE): Include ONLY roles in Ahmedabad, Gandhinagar, Vadodara, Gujarat, OR Remote (India/Global). Reject ANY in-office/hybrid role outside Gujarat (Bengaluru, Hyderabad, Pune, Mumbai, Chennai, NCR, Gurugram, Noida, etc.).
3. For each selected job:
   - Extract any HR/recruiter email address if found in the description (otherwise "").
   - Write a crisp email subject line and personalized cover email tailored to that company and role.
   - Generate a tailored resume summary (no target-role header line; only mention remote readiness if the role is remote).

Candidate Jobs (JSON):
{json.dumps(jobs[:60], ensure_ascii=False)}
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
    return [m for m in parsed.matches if m.url][:MAX_MATCHES]


def create_gmail_drafts_and_digest(matches: list[TailoredApplication], total_scanned: int) -> None:
    gmail_user = os.environ["GMAIL_USER"]
    app_password = os.environ["GMAIL_APP_PASSWORD"]
    to_email = os.environ["TO_EMAIL"]
    drafts_created = 0

    if matches:
        try:
            imap = imaplib.IMAP4_SSL("imap.gmail.com")
            imap.login(gmail_user, app_password)

            digest_lines = [
                f"Found {len(matches)} matching roles (target: {MAX_MATCHES} | scanned {total_scanned} Gujarat/Remote jobs).\n",
                "Tailored Cover Emails & Resumes saved in Gmail Drafts.\n",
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
                status, _ = imap.append(
                    '"[Gmail]/Drafts"',
                    "",
                    imaplib.Time2Internaldate(time.time()),
                    msg.as_bytes(),
                )
                if status == "OK":
                    drafts_created += 1

                digest_lines.append(f"{idx}. {job.title} — {job.company} ({job.location}) [{job.source}]")
                digest_lines.append(f"   Apply: {job.url}\n")

            imap.logout()
            subject = f"Job Hunter Agent: {len(matches)} Gujarat/Remote Roles ({drafts_created} Drafted)"
        except Exception as exc:
            print(f"IMAP draft warning: {exc}")
            digest_lines = [
                f"Found {len(matches)} matching roles, but IMAP draft creation failed ({exc}).\n"
            ]
            for idx, job in enumerate(matches, 1):
                digest_lines.append(f"{idx}. {job.title} — {job.company} ({job.location}) [{job.source}]")
                digest_lines.append(f"   Apply: {job.url}\n")
            subject = f"Job Hunter Agent: {len(matches)} Matches (Digest Only)"
    else:
        digest_lines = [
            f"Agent completed scan of {total_scanned} Gujarat/Remote jobs. 0 exact senior matches in this run."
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
    print(f"Summary email sent & {drafts_created} drafts created.")


def main() -> None:
    seen = load_seen_jobs()

    all_raw = []
    all_raw.extend(fetch_linkedin_jobs())
    all_raw.extend(fetch_adzuna_jobs())
    all_raw.extend(fetch_remote_jobs())
    all_raw.extend(fetch_serpapi_jobs())
    all_raw.extend(fetch_google_careers_jobs())

    unique_new = []
    seen_signatures = set()
    for job in all_raw:
        jid = job.get("id")
        sig = f"{job.get('title', '').lower()}|{job.get('company', '').lower()}"
        if not jid or jid in seen or sig in seen_signatures:
            continue
        seen_signatures.add(sig)
        unique_new.append(job)

    filtered_new = [
        j for j in unique_new
        if is_allowed_location(j.get("title", ""), j.get("location", ""), j.get("description", ""))
    ]

    print(
        f"Total fetched: {len(all_raw)} | Unique unseen: {len(unique_new)} "
        f"| Gujarat/Remote only: {len(filtered_new)}"
    )

    matches = generate_tailored_applications(filtered_new) if filtered_new else []
    print(f"Matched & Tailored by Gemini (max {MAX_MATCHES}): {len(matches)}")

    create_gmail_drafts_and_digest(matches, total_scanned=len(filtered_new))

    for j in unique_new:
        seen.add(j["id"])
    save_seen_jobs(seen)


if __name__ == "__main__":
    main()