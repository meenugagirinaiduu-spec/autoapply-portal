import base64
import hashlib
import html
import json
import os
import random
import re
import shutil
import time
from urllib.parse import quote

import pandas as pd
import streamlit as st
from selenium import webdriver
from selenium.common.exceptions import TimeoutException
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import Select, WebDriverWait

# ================= PAGE CONFIG =================
st.set_page_config(
    page_title="AutoApply AI — Smart Job Copilot",
    page_icon="🚀",
    layout="wide",
    initial_sidebar_state="collapsed",
)

# ================= MODERN UI STYLING =================
st.markdown(
    """
    <style>
    .block-container {
        padding-top: 1.3rem;
        padding-bottom: 2.5rem;
        max-width: 1240px;
    }
    .hero-card {
        background: linear-gradient(135deg, #0f172a 0%, #1e3a8a 52%, #2563eb 100%);
        padding: 1.45rem 1.9rem;
        border-radius: 16px;
        color: #ffffff;
        margin-bottom: 1.1rem;
        box-shadow: 0 10px 25px rgba(37, 99, 235, 0.18);
    }
    .hero-title {
        font-size: 1.75rem;
        font-weight: 800;
        margin: 0 0 0.25rem 0;
        letter-spacing: -0.02em;
    }
    .hero-sub {
        font-size: 0.93rem;
        color: #dbeafe;
        margin: 0 0 0.8rem 0;
    }
    .step-row {
        display: flex;
        flex-wrap: wrap;
        gap: 0.55rem;
    }
    .step-pill {
        background: rgba(255, 255, 255, 0.14);
        border: 1px solid rgba(255, 255, 255, 0.25);
        padding: 0.26rem 0.72rem;
        border-radius: 999px;
        font-size: 0.8rem;
        font-weight: 600;
        color: #ffffff;
    }
    .card-header {
        font-size: 1.03rem;
        font-weight: 700;
        margin-bottom: 0.15rem;
        color: #1e3a8a;
    }
    .card-hint {
        font-size: 0.78rem;
        color: #64748b;
        margin-bottom: 0.7rem;
    }
    .log-console {
        height: 310px;
        overflow-y: auto;
        background-color: #0f172a;
        color: #e2e8f0;
        padding: 12px 14px;
        border-radius: 10px;
        font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
        font-size: 12.5px;
        line-height: 1.55;
        border: 1px solid #1e293b;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

# ================= SESSION STATE INIT =================
FORM_DEFAULTS = {
    "inp_full_name": "",
    "inp_email": "",
    "inp_password": "",
    "inp_phone": "",
    "inp_current_company": "",
    "inp_current_designation": "",
    "inp_total_exp": 0,
    "inp_current_ctc": "",
    "inp_expected_ctc": "",
    "inp_notice_days": 0,
    "inp_roles": "",
    "inp_locations": "Bengaluru, Hyderabad",
    "inp_min_exp": 0,
    "inp_max_exp": 5,
    "inp_work_modes": ["Hybrid", "Remote"],
    "inp_freshness": "Past 7 Days",
    "inp_apply_mode": "All Jobs (Naukri Direct + External Sites)",
    "inp_blacklist": "",
    "inp_max_jobs": 10,
    "inp_custom_qa": "",
}

for k, v in FORM_DEFAULTS.items():
    if k not in st.session_state:
        st.session_state[k] = v

for key, default in {
    "running": False,
    "logs": [],
    "applied_count": 0,
    "applied_records": [],
    "active_driver": None,
    "status_banner": "",
    "loaded_profile_hash": "",
    "parsed_resume_hash": "",
    "saved_resume_bytes": None,
    "saved_resume_name": "",
    "seen_job_ids": set(),
    "pending_question": None,
    "pending_otp": False,
    "auto_resume_now": False,
    "saved_user_payload": None,
    "last_screenshot": None,
    "naukri_cookies": [],
}.items():
    if key not in st.session_state:
        st.session_state[key] = default


def cleanup_driver():
    drv = st.session_state.get("active_driver")
    if drv is not None:
        try:
            drv.quit()
        except Exception:
            pass
        st.session_state.active_driver = None
    st.session_state.running = False


def add_log(msg):
    ts = time.strftime("%H:%M:%S")
    st.session_state.logs.append(f"[{ts}] {msg}")


def render_scrollable_logs(container, logs_list):
    if not logs_list:
        body = "Ready. Upload Resume PDF above to auto-fill, then click Start."
    else:
        lines_html = "<br>".join(html.escape(line) for line in reversed(logs_list[-80:]))
        body = lines_html
    container.markdown(f'<div class="log-console">{body}</div>', unsafe_allow_html=True)


# ================= DEEP RESUME PARSER & AUTO-FILLER =================
def parse_resume_bytes(resume_bytes):
    raw_text = ""
    if resume_bytes:
        tmp_path = os.path.join(os.getcwd(), f"parse_{int(time.time() * 1000)}.pdf")
        try:
            with open(tmp_path, "wb") as f:
                f.write(resume_bytes)
            try:
                from pypdf import PdfReader
                reader = PdfReader(tmp_path)
                raw_text = "\n".join(page.extract_text() or "" for page in reader.pages)
            except Exception:
                import PyPDF2
                with open(tmp_path, "rb") as f:
                    reader = PyPDF2.PdfReader(f)
                    raw_text = "\n".join(page.extract_text() or "" for page in reader.pages)
        except Exception:
            raw_text = ""
        finally:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except Exception:
                    pass

    lower_text = raw_text.lower()
    lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]

    detected_name = ""
    skip_words = (
        "resume", "curriculum", "vitae", "profile", "summary", "objective",
        "experience", "skills", "education", "contact", "email", "phone",
        "mobile", "address", "linkedin", "github", "http", "www", "page",
    )
    for ln in lines[:10]:
        clean_ln = re.sub(r"[^a-zA-Z\s.]", " ", ln).strip()
        clean_ln = re.sub(r"\s+", " ", clean_ln)
        words = clean_ln.split()
        if (
            2 <= len(words) <= 4
            and not any(sw in clean_ln.lower() for sw in skip_words)
            and not re.search(r"\d|@", ln)
            and all(len(w) >= 2 for w in words)
        ):
            detected_name = clean_ln.title() if clean_ln.isupper() else clean_ln
            break

    email_m = re.search(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}", raw_text)
    detected_email = email_m.group(0) if email_m else ""

    detected_phone = ""
    phone_candidates = re.findall(r"(?:\+91[\s-]?)?(?:0)?([6-9][\d\s-]{9,12})", raw_text)
    for cand in phone_candidates:
        digits = re.sub(r"\D", "", cand)
        if len(digits) == 10 and digits[0] in "6789":
            detected_phone = digits
            break

    detected_exp = 0
    exp_m = re.search(
        r"(\d+(?:\.\d+)?)\+?\s*(?:years|yrs)\s*(?:of)?\s*(?:experience|exp|it experience|work experience)",
        lower_text,
    )
    if exp_m:
        detected_exp = max(0, min(35, int(round(float(exp_m.group(1))))))
    else:
        yr_spans = re.findall(
            r"\b(20[0-2][0-9])\s*(?:-|to|–)\s*(present|current|till date|now|20[0-2][0-9])\b",
            lower_text,
        )
        if yr_spans:
            starts = [int(s) for s, _ in yr_spans if int(s) <= 2026]
            ends = [2026 if not e.isdigit() else int(e) for _, e in yr_spans]
            if starts and ends and max(ends) >= min(starts):
                detected_exp = max(0, min(35, max(ends) - min(starts)))

    role_catalog = [
        "AWS Data Engineer", "Azure Data Engineer", "Senior Data Engineer", "Data Engineer",
        "Big Data Engineer", "ETL Developer", "Data Analyst", "Business Analyst",
        "Senior Software Engineer", "Software Engineer", "Software Developer",
        "Full Stack Developer", "Backend Developer", "Frontend Developer",
        "Python Developer", "Java Developer", "DevOps Engineer", "Cloud Engineer",
        "Machine Learning Engineer", "Data Scientist", "QA Automation Engineer",
        "Automation Test Engineer", "QA Engineer", "Product Manager", "Project Manager",
        "Salesforce Developer", "SAP Consultant",
    ]
    matched_roles = [r for r in role_catalog if re.search(r"\b" + re.escape(r.lower()) + r"\b", lower_text)]
    detected_designation = matched_roles[0] if matched_roles else ""
    suggested_roles = ", ".join(matched_roles[:3]) if matched_roles else ""

    detected_company = ""
    known_employers = [
        "Infosys", "TCS", "Tata Consultancy Services", "Wipro", "Accenture", "Cognizant",
        "Capgemini", "HCL", "Tech Mahindra", "Deloitte", "Amazon", "Microsoft", "Google",
        "IBM", "Oracle", "Genpact", "DXC", "LTIMindtree", "Mindtree", "Mphasis",
        "Persistent", "Virtusa", "Zoho", "Flipkart", "Walmart", "PayPal", "JPMorgan",
        "Goldman Sachs", "Wells Fargo", "Barclays", "PwC", "EY", "KPMG",
    ]
    for emp in known_employers:
        if re.search(r"\b" + re.escape(emp.lower()) + r"\b", lower_text):
            detected_company = emp
            break
    if not detected_company:
        for ln in lines[:35]:
            if any(k in ln for k in ["Pvt", "Ltd", "Limited", "Technologies", "Solutions", "Systems", "Consulting", "Infotech"]):
                if len(ln) <= 50 and "@" not in ln:
                    detected_company = ln
                    break

    city_map = {
        "bengaluru": "Bengaluru",
        "bangalore": "Bengaluru",
        "hyderabad": "Hyderabad",
        "pune": "Pune",
        "chennai": "Chennai",
        "mumbai": "Mumbai",
        "noida": "Noida",
        "gurugram": "Gurugram",
        "gurgaon": "Gurugram",
        "delhi": "Delhi",
        "kolkata": "Kolkata",
    }
    found_cities = []
    for raw_c, norm_c in city_map.items():
        if re.search(r"\b" + raw_c + r"\b", lower_text) and norm_c not in found_cities:
            found_cities.append(norm_c)
    detected_cities = ", ".join(found_cities[:3]) if found_cities else "Bengaluru, Hyderabad"

    skill_catalog = [
        "python", "java", "c++", "c#", ".net", "javascript", "typescript", "golang",
        "ruby", "php", "scala", "r", "sql", "mysql", "postgresql", "oracle", "mongodb",
        "nosql", "snowflake", "redshift", "bigquery", "pyspark", "spark", "hadoop",
        "hive", "kafka", "airflow", "databricks", "etl", "elt", "data warehouse",
        "data modeling", "pandas", "numpy", "power bi", "tableau", "excel",
        "aws", "s3", "glue", "lambda", "ec2", "emr", "athena", "step functions",
        "azure", "data factory", "synapse", "adls", "gcp", "react", "angular", "vue",
        "node", "express", "django", "flask", "fastapi", "spring boot", "rest api",
        "graphql", "html", "css", "docker", "kubernetes", "jenkins", "terraform",
        "git", "github", "ci/cd", "linux", "selenium", "playwright", "cypress",
        "testng", "junit", "jira", "postman", "sap", "salesforce", "servicenow",
        "machine learning", "deep learning", "nlp", "tensorflow", "pytorch", "genai",
    ]
    detected_skills = [
        sk for sk in skill_catalog if re.search(r"\b" + re.escape(sk) + r"\b", lower_text)
    ]

    degree_patterns = [
        ("M.Tech", r"\b(m\.?tech|master of technology)\b"),
        ("MCA", r"\b(mca|master of computer applications)\b"),
        ("MBA", r"\b(mba|master of business administration)\b"),
        ("M.Sc", r"\b(m\.?sc|master of science)\b"),
        ("B.Tech", r"\b(b\.?tech|bachelor of technology)\b"),
        ("B.E", r"\b(b\.?e\b|bachelor of engineering)\b"),
        ("BCA", r"\b(bca|bachelor of computer applications)\b"),
        ("B.Sc", r"\b(b\.?sc|bachelor of science)\b"),
        ("B.Com", r"\b(b\.?com|bachelor of commerce)\b"),
    ]
    detected_degree = "Bachelor's"
    for label, pat in degree_patterns:
        if re.search(pat, lower_text):
            detected_degree = label
            break

    years = re.findall(r"\b(20[1-2][0-9])\b", raw_text)
    detected_grad_year = max(years) if years else ""

    clean_lines = [
        ln.strip("•-* \t")
        for ln in lines
        if 35 <= len(ln) <= 220 and not re.search(r"(@|linkedin\.com|github\.com|\+91)", ln.lower())
    ]
    highlights = " ".join(clean_lines[:2]) if clean_lines else ""

    return {
        "raw_text": raw_text,
        "lower_text": lower_text,
        "name": detected_name,
        "email": detected_email,
        "phone": detected_phone,
        "exp": detected_exp,
        "designation": detected_designation,
        "company": detected_company,
        "suggested_roles": suggested_roles,
        "cities": detected_cities,
        "skills": detected_skills,
        "degree": detected_degree,
        "grad_year": detected_grad_year,
        "highlights": highlights,
    }


def parse_custom_qa_rules(raw_rules):
    rules = {}
    for line in (raw_rules or "").splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            k_clean = k.strip().lower()
            v_clean = v.strip()
            if k_clean and v_clean:
                rules[k_clean] = v_clean
    return rules


# ================= SIGNALS & STEALTH HUMAN HELPERS =================
class QuotaExpiredSignal(Exception):
    pass


class UnknownQuestionSignal(Exception):
    def __init__(self, question, options, job_title, company, url):
        super().__init__(question)
        self.question = question
        self.options = options or []
        self.job_title = job_title
        self.company = company
        self.url = url


def human_sleep(min_sec, max_sec):
    time.sleep(random.uniform(min_sec, max_sec))


def type_human(driver, element, text):
    driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", element)
    element.click()
    element.send_keys(Keys.CONTROL, "a")
    element.send_keys(Keys.BACKSPACE)
    for idx, ch in enumerate(str(text)):
        element.send_keys(ch)
        if idx > 0 and idx % random.randint(5, 9) == 0:
            time.sleep(random.uniform(0.10, 0.22))
        else:
            time.sleep(random.uniform(0.02, 0.07))
    driver.execute_script(
        """
        arguments[0].dispatchEvent(new Event('input', { bubbles: true }));
        arguments[0].dispatchEvent(new Event('change', { bubbles: true }));
        arguments[0].dispatchEvent(new Event('blur', { bubbles: true }));
        """,
        element,
    )


def simulate_human_reading(driver):
    for ratio in [0.25, 0.55, 0.30]:
        driver.execute_script(
            f"window.scrollTo({{top: document.body.scrollHeight * {ratio}, behavior: 'smooth'}});"
        )
        human_sleep(1.2, 2.1)
    driver.execute_script("window.scrollTo({top: 0, behavior: 'smooth'});")
    human_sleep(0.5, 1.0)


def create_stealth_chrome_driver():
    options = webdriver.ChromeOptions()
    real_ua = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    )
    options.add_argument(f"--user-agent={real_ua}")
    options.add_argument("--disable-blink-features=AutomationControlled")
    options.add_argument("--disable-notifications")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--disable-gpu")
    options.add_argument("--disable-extensions")
    options.add_argument("--lang=en-IN,en")
    options.add_argument("--window-size=1366,768")
    options.add_argument("--renderer-process-limit=2")

    options.add_experimental_option("excludeSwitches", ["enable-automation"])
    options.add_experimental_option("useAutomationExtension", False)

    if os.name != "nt":
        options.add_argument("--headless=new")

    chrome_bin = shutil.which("chromium") or shutil.which("chromium-browser")
    driver_bin = shutil.which("chromedriver")
    if chrome_bin:
        options.binary_location = chrome_bin

    if driver_bin:
        drv = webdriver.Chrome(service=Service(driver_bin), options=options)
    else:
        drv = webdriver.Chrome(options=options)

    try:
        drv.execute_cdp_cmd(
            "Page.addScriptToEvaluateOnNewDocument",
            {
                "source": """
                Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
                Object.defineProperty(navigator, 'languages', { get: () => ['en-IN', 'en-US', 'en'] });
                Object.defineProperty(navigator, 'plugins', { get: () => [1, 2, 3, 4, 5] });
                window.chrome = { runtime: {} };
                """
            },
        )
    except Exception:
        pass

    return drv


def restore_naukri_cookies(driver, cookies_list):
    if not cookies_list:
        return False
    try:
        driver.get("https://www.naukri.com/")
        human_sleep(2.5, 3.5)
        for ck in cookies_list:
            clean_ck = {k: v for k, v in ck.items() if k in ("name", "value", "domain", "path", "secure", "httpOnly", "expiry")}
            if "expiry" in clean_ck:
                try:
                    clean_ck["expiry"] = int(clean_ck["expiry"])
                except Exception:
                    clean_ck.pop("expiry", None)
            try:
                driver.add_cookie(clean_ck)
            except Exception:
                continue
        driver.get("https://www.naukri.com/mnjuser/homepage")
        human_sleep(4.0, 5.5)
        if "nlogin" not in driver.current_url.lower() and "homepage" in driver.current_url.lower():
            return True
    except Exception:
        pass
    return False


# ================= SMART RESUME + USER DATA ANSWERING ENGINE =================
def smart_answer(question_raw, user_data, resume_info, options_list=None):
    q = re.sub(r"\s+", " ", (question_raw or "")).strip().lower()
    if not q:
        return None

    opts = [o.strip() for o in (options_list or []) if o.strip()]
    opts_lower = [o.lower() for o in opts]

    for kw, custom_ans in user_data["custom_rules"].items():
        if kw in q or q in kw:
            return custom_ans

    full_name = user_data["full_name"].strip()
    parts = full_name.split()
    first_name = " ".join(parts[:-1]) if len(parts) > 1 else full_name
    last_name = parts[-1] if len(parts) > 1 else ""

    if "first name" in q or "given name" in q:
        return first_name
    if "last name" in q or "surname" in q or "family name" in q:
        return last_name
    if any(k in q for k in ["full name", "your name", "candidate name", "legal name"]):
        return full_name
    if "email" in q or "e-mail" in q:
        return user_data["email"]
    if any(k in q for k in ["phone", "mobile", "contact number", "cell", "whatsapp", "telephone"]):
        return user_data["phone"]

    if any(k in q for k in ["company", "employer", "organization", "working at", "current org"]):
        return user_data["current_company"] or "Not Applicable"
    if any(k in q for k in ["designation", "job title", "current role", "present role"]):
        if not any(k in q for k in ["describe", "explain", "responsibilities", "about"]):
            return user_data["current_designation"] or (user_data["roles"][0] if user_data["roles"] else "Candidate")

    notice_days = int(user_data["notice_days"])
    if any(k in q for k in ["serving notice", "on notice"]):
        return "Yes" if notice_days > 0 else "No"
    if any(k in q for k in ["immediate joiner", "join immediately", "available immediately"]):
        return "Yes" if notice_days <= 15 else "No"
    if any(k in q for k in ["notice", "how soon", "joining time", "days to join", "availability"]):
        if opts:
            prefs = ["immediate", "0", "15"] if notice_days == 0 else [str(notice_days), "30", "15", "60"]
            for p in prefs:
                for o in opts:
                    if p in o.lower():
                        return o
        if "days" in q or "number" in q:
            return str(notice_days)
        return "Immediate" if notice_days == 0 else f"{notice_days} Days"

    if "negotiable" in q:
        return "Yes"
    if any(k in q for k in ["ctc", "salary", "compensation", "package", "pay", "remuneration"]):
        is_curr = any(k in q for k in ["current", "present", "last drawn", "existing", "fixed"])
        raw_val = user_data["current_ctc"] if is_curr else user_data["expected_ctc"]
        if not raw_val:
            return "0" if is_curr else None
        target = float(raw_val)
        if opts:
            for o in opts:
                nums = [float(n) for n in re.findall(r"\d+(?:\.\d+)?", o)]
                if len(nums) >= 2 and nums[0] <= target <= nums[1]:
                    return o
                if len(nums) == 1 and int(nums[0]) == int(target):
                    return o
        if any(w in q for w in ["rupee", "inr", "exact amount", "per annum"]) and "lpa" not in q and "lakh" not in q:
            return str(int(target * 100000))
        return str(int(target)) if target.is_integer() else str(target)

    if any(k in q for k in ["work mode", "workplace", "work arrangement", "wfo", "wfh", "hybrid", "remote"]):
        if any(k in q for k in ["comfortable", "willing", "open to", "ok with"]):
            return "Yes"
        if opts and user_data["work_modes"]:
            for wm in user_data["work_modes"]:
                for o in opts:
                    if wm.lower() in o.lower():
                        return o
        return user_data["work_modes"][0] if user_data["work_modes"] else "Hybrid"

    if any(k in q for k in ["relocate", "relocation", "commute", "travel"]):
        return "Yes"

    if any(k in q for k in ["country"]):
        return "India"

    if any(k in q for k in ["location", "city", "residing", "based out", "address"]):
        if opts:
            for loc in user_data["locations"]:
                aliases = ["bengaluru", "bangalore"] if loc.lower() in ("bengaluru", "bangalore") else [loc.lower()]
                for a in aliases:
                    for o in opts:
                        if a in o.lower():
                            return o
        return user_data["locations"][0] if user_data["locations"] else "Bengaluru"

    deg = resume_info["degree"]
    grad_yr = resume_info["grad_year"]
    if any(k in q for k in ["graduation year", "year of passing", "pass out", "passout"]) and grad_yr:
        return grad_yr
    if any(k in q for k in ["qualification", "degree", "education"]) and deg:
        if opts:
            for o in opts:
                if deg.lower() in o.lower():
                    return o
        return deg

    detected_skills = resume_info["skills"]
    matched_skill = next(
        (sk for sk in detected_skills if re.search(r"\b" + re.escape(sk) + r"\b", q)),
        None,
    )
    if matched_skill:
        if opts_lower and set(opts_lower) <= {"yes", "no"}:
            return "Yes"
        return str(user_data["total_exp"])

    if ("years" in q or "experience" in q) and any(w in q for w in ["in ", "with ", "on "]):
        if not any(g in q for g in ["total", "overall", "relevant", "work experience", "years of experience"]):
            if resume_info["skills"]:
                return "0"

    if any(k in q for k in ["relevant", "total experience", "overall experience", "years of experience", "work experience", "how many years"]):
        return str(user_data["total_exp"])

    if any(k in q for k in ["about yourself", "briefly describe", "summary", "tell us about", "key projects", "why should we hire", "why do you want", "cover letter", "additional information"]):
        top_sk = ", ".join(s.upper() if len(s) <= 3 else s.title() for s in detected_skills[:8])
        role_txt = user_data["current_designation"] or (user_data["roles"][0] if user_data["roles"] else "Professional")
        comp_txt = f" at {user_data['current_company']}" if user_data["current_company"] else ""
        skills_clause = f" specializing in {top_sk}" if top_sk else ""
        hl_clause = f" {resume_info['highlights']}" if resume_info["highlights"] else ""
        return (
            f"{role_txt} with {user_data['total_exp']} years of experience{comp_txt}{skills_clause}.{hl_clause} "
            f"Excited to bring strong execution and problem-solving skills to your team."
        )

    if any(k in q for k in ["authorized to work", "legally authorized", "eligible to work", "background check"]):
        return "Yes"
    if ("require" in q and ("sponsor" in q or "visa" in q)) or any(k in q for k in ["disability", "veteran", "criminal", "convicted"]):
        return "No"
    if any(k in q for k in ["how did you hear", "source"]):
        if opts:
            for pref in ["naukri", "job board", "career", "website"]:
                for o in opts:
                    if pref in o.lower():
                        return o
            return opts[0]
        return "Naukri Job Portal"

    return None


# ================= EXTERNAL ATS FIELD LABEL EXTRACTOR & AUTO-FILLER =================
def get_field_label(driver, el):
    try:
        el_id = el.get_attribute("id") or ""
        if el_id:
            lbls = driver.find_elements(By.CSS_SELECTOR, f"label[for='{el_id}']")
            if lbls and lbls[0].text.strip():
                return lbls[0].text.strip()
        aria = el.get_attribute("aria-label") or ""
        if aria.strip():
            return aria.strip()
        parent_lbl = driver.execute_script(
            """
            let el = arguments[0];
            let p = el.closest('label, .form-group, .field, .application-question, .question, div[class*="field"], div[class*="question"], tr, li');
            if (!p) return '';
            let clone = p.cloneNode(true);
            clone.querySelectorAll('input, select, textarea, button').forEach(n => n.remove());
            return (clone.innerText || '').trim();
            """,
            el,
        )
        if parent_lbl:
            return parent_lbl.splitlines()[0].strip()
        ph = el.get_attribute("placeholder") or ""
        if ph.strip():
            return ph.strip()
        return (el.get_attribute("name") or "").replace("_", " ").replace("-", " ").strip()
    except Exception:
        return ""


def process_external_ats_tab(driver, main_handle, user_data, resume_info, temp_resume_path, job_title, company, job_url):
    try:
        new_handles = [h for h in driver.window_handles if h != main_handle]
        if not new_handles:
            return "Skipped (No external tab opened)"
        ext_handle = new_handles[-1]
        driver.switch_to.window(ext_handle)
        human_sleep(4.5, 6.5)

        page_txt = (driver.find_element(By.TAG_NAME, "body").text or "").lower()
        if any(w in page_txt for w in ["create an account", "sign in to apply", "forgot password"]) and not driver.find_elements(By.CSS_SELECTOR, "input[type='file']"):
            return "Skipped (External ATS requires account signup)"

        if not driver.find_elements(By.CSS_SELECTOR, "input[type='file'], form input[type='text']"):
            for el in driver.find_elements(By.CSS_SELECTOR, "a, button"):
                txt = (el.text or "").strip().lower()
                if el.is_displayed() and txt in ("apply", "apply now", "apply for this job", "apply online"):
                    driver.execute_script("arguments[0].click();", el)
                    human_sleep(3.5, 5.0)
                    break

        for _ in range(4):
            if temp_resume_path and os.path.exists(temp_resume_path):
                for f_inp in driver.find_elements(By.CSS_SELECTOR, "input[type='file']"):
                    try:
                        driver.execute_script("arguments[0].style.display='block'; arguments[0].style.visibility='visible';", f_inp)
                        f_inp.send_keys(temp_resume_path)
                        add_log("  Uploaded Resume PDF to external ATS.")
                        human_sleep(2.0, 3.0)
                        break
                    except Exception:
                        continue

            for sel_el in driver.find_elements(By.TAG_NAME, "select"):
                if not sel_el.is_displayed():
                    continue
                q_lbl = get_field_label(driver, sel_el)
                is_req = bool(sel_el.get_attribute("required") or "*" in q_lbl)
                sel_obj = Select(sel_el)
                opts = [o.text.strip() for o in sel_obj.options if o.text.strip() and "select" not in o.text.lower()]
                if not opts:
                    continue
                ans = smart_answer(q_lbl, user_data, resume_info, opts)
                if ans is None and is_req:
                    raise UnknownQuestionSignal(q_lbl or "Dropdown Field", opts, job_title, company, job_url)
                if ans:
                    matched_opt = next((o for o in opts if ans.lower() in o.lower() or o.lower() in ans.lower()), None)
                    if matched_opt:
                        sel_obj.select_by_visible_text(matched_opt)
                        add_log(f"  [ATS] {q_lbl[:45]} -> {matched_opt}")

            fields = driver.find_elements(
                By.CSS_SELECTOR,
                "input[type='text'], input[type='email'], input[type='tel'], input[type='number'], input[type='url'], input:not([type]), textarea",
            )
            for inp in fields:
                if not inp.is_displayed() or not inp.is_enabled():
                    continue
                cur_val = (inp.get_attribute("value") or "").strip()
                if cur_val:
                    continue
                q_lbl = get_field_label(driver, inp)
                if not q_lbl or any(s in q_lbl.lower() for s in ["search", "keyword", "coupon", "promo", "linkedin", "github"]):
                    continue
                is_req = bool(inp.get_attribute("required") or "*" in q_lbl)
                ans = smart_answer(q_lbl, user_data, resume_info)
                if ans is None and is_req:
                    raise UnknownQuestionSignal(q_lbl, [], job_title, company, job_url)
                if ans:
                    type_human(driver, inp, ans)
                    add_log(f"  [ATS] {q_lbl[:45]} -> {ans}")
                    human_sleep(0.4, 0.9)

            for cb in driver.find_elements(By.CSS_SELECTOR, "input[type='checkbox']"):
                if cb.is_displayed() and not cb.is_selected():
                    cb_lbl = get_field_label(driver, cb).lower()
                    if any(k in cb_lbl for k in ["agree", "consent", "privacy", "terms", "certify", "acknowledge", "confirm"]):
                        driver.execute_script("arguments[0].click();", cb)

            submitted = False
            moved_next = False
            for btn in driver.find_elements(By.CSS_SELECTOR, "button[type='submit'], input[type='submit'], button"):
                if not btn.is_displayed() or not btn.is_enabled():
                    continue
                b_txt = (btn.text or btn.get_attribute("value") or "").strip().lower()
                if any(k in b_txt for k in ["submit application", "submit", "apply now", "send application"]):
                    driver.execute_script("arguments[0].click();", btn)
                    human_sleep(4.0, 5.5)
                    submitted = True
                    break
                if b_txt in ("next", "continue", "save and continue"):
                    driver.execute_script("arguments[0].click();", btn)
                    human_sleep(3.0, 4.5)
                    moved_next = True
                    break

            if submitted:
                after_txt = (driver.find_element(By.TAG_NAME, "body").text or "").lower()
                if any(w in after_txt for w in ["thank you", "application received", "successfully submitted", "we have received", "applied"]):
                    return "Applied (External ATS)"
                return "Submitted (External Site)"

            if not moved_next:
                break

        return "Skipped (Incomplete External Form)"
    except UnknownQuestionSignal:
        raise
    except Exception:
        return "Skipped (External Site Error)"
    finally:
        try:
            for h in list(driver.window_handles):
                if h != main_handle:
                    driver.switch_to.window(h)
                    driver.close()
            driver.switch_to.window(main_handle)
        except Exception:
            pass


# ================= MAIN DYNAMIC APPLICATION LOOP =================
def run_dynamic_job_loop(user_data, resume_bytes, resume_name, status_box, progress_bar, metric_box, table_box, log_box, screen_box, otp_code=""):
    temp_resume_path = ""
    if resume_bytes and resume_name:
        safe_name = f"tmp_{int(time.time())}_{re.sub(r'[^a-zA-Z0-9._-]', '_', resume_name)}"
        temp_resume_path = os.path.join(os.getcwd(), safe_name)
        with open(temp_resume_path, "wb") as f:
            f.write(resume_bytes)

    resume_info = parse_resume_bytes(resume_bytes)
    search_pairs = [(r, loc) for r in user_data["roles"] for loc in user_data["locations"]]
    blacklist_terms = [b.strip().lower() for b in user_data["blacklist"].split(",") if b.strip()]
    if user_data["current_company"].strip():
        blacklist_terms.append(user_data["current_company"].strip().lower())

    session_seen_ids = st.session_state.seen_job_ids
    pending_q_obj = None
    waiting_for_otp = False

    if otp_code and st.session_state.active_driver is not None:
        driver = st.session_state.active_driver
    else:
        cleanup_driver()
        add_log(
            f"Loaded {user_data['full_name']} | Skills: {len(resume_info['skills'])} | Degree: {resume_info['degree']} | Mode: {user_data['apply_mode']}"
        )
        driver = create_stealth_chrome_driver()
        st.session_state.active_driver = driver

    def refresh_dashboard(banner_msg="", capture_screen=True):
        if banner_msg:
            st.session_state.status_banner = banner_msg
            status_box.info(banner_msg)
        pct = min(1.0, st.session_state.applied_count / max(1, user_data["max_jobs"]))
        progress_bar.progress(pct)
        metric_box.metric(
            "Applications Submitted",
            f"{st.session_state.applied_count} / {user_data['max_jobs']}",
        )
        if st.session_state.applied_records:
            table_box.dataframe(
                pd.DataFrame(st.session_state.applied_records),
                use_container_width=True,
                hide_index=True,
            )
        render_scrollable_logs(log_box, st.session_state.logs)
        if capture_screen and driver is not None:
            try:
                png = driver.get_screenshot_as_png()
                st.session_state.last_screenshot = png
                screen_box.image(png, caption=f"Live Browser Screen ({time.strftime('%H:%M:%S')})", use_container_width=True)
            except Exception:
                pass

    def check_quota_expired():
        body = (driver.find_element(By.TAG_NAME, "body").text or "").lower()
        if any(p in body for p in ["your daily quota has been expired", "daily quota has been expired", "quota has been expired"]):
            raise QuotaExpiredSignal("Naukri daily application quota expired. Stopping automatically.")

    def is_job_applied():
        check_quota_expired()
        body = (driver.find_element(By.TAG_NAME, "body").text or "").lower()
        if any(p in body for p in ["you have successfully applied", "successfully applied to", "application submitted"]):
            return True
        for el in driver.find_elements(By.CSS_SELECTOR, "#already-applied, .already-applied, button[disabled][id*='apply']"):
            if el.is_displayed() and "applied" in (el.text or "").lower():
                return True
        return False

    def is_exp_within_user_range(exp_txt):
        m_range = re.search(r"(\d+)\s*(?:-|to|–)\s*(\d+)\s*(?:yrs|years|yr)", (exp_txt or "").lower())
        if m_range:
            low, high = int(m_range.group(1)), int(m_range.group(2))
            return low >= user_data["min_exp_filter"] and high <= user_data["max_exp_filter"]
        m_single = re.search(r"(\d+)\s*\+?\s*(?:yrs|years|yr)", (exp_txt or "").lower())
        if m_single:
            val = int(m_single.group(1))
            if "+" in exp_txt and val >= user_data["max_exp_filter"]:
                return False
            return user_data["min_exp_filter"] <= val <= user_data["max_exp_filter"]
        return True

    wfh_map = {"Work from Office": "0", "Remote": "2", "Hybrid": "3"}
    wfh_params = "&".join(f"wfhType={wfh_map[m]}" for m in user_data["work_modes"] if m in wfh_map)

    try:
        # Step A: Handle OTP Verification if returning from OTP input
        if otp_code:
            add_log(f"Entering Naukri security OTP ({otp_code})...")
            refresh_dashboard("🔐 Submitting OTP to Naukri...")
            otp_boxes = [
                b for b in driver.find_elements(
                    By.CSS_SELECTOR,
                    "input[maxlength='1'], input[type='tel'], input[type='number'], input[autocomplete='one-time-code'], input[placeholder*='OTP' i], input[placeholder*='code' i], input[type='text']",
                )
                if b.is_displayed() and b.get_attribute("id") != "usernameField"
            ]
            if len(otp_boxes) >= 4 and len(otp_code) >= 4:
                for idx, digit in enumerate(otp_code[:len(otp_boxes)]):
                    otp_boxes[idx].click()
                    otp_boxes[idx].send_keys(digit)
                    time.sleep(0.1)
            elif otp_boxes:
                type_human(driver, otp_boxes[0], otp_code)
                otp_boxes[0].send_keys(Keys.RETURN)

            for btn in driver.find_elements(By.CSS_SELECTOR, "button[type='submit'], button"):
                b_txt = (btn.text or "").strip().lower()
                if btn.is_displayed() and any(w in b_txt for w in ["verify", "submit", "confirm", "login", "continue"]) and "resend" not in b_txt:
                    driver.execute_script("arguments[0].click();", btn)
                    break

            human_sleep(6.0, 8.0)
            refresh_dashboard("🔍 OTP submitted — checking login session...")
            try:
                st.session_state.naukri_cookies = driver.get_cookies()
                add_log("✅ Session cookies captured! Download 'Save Profile (.json)' so future runs skip OTP.")
            except Exception:
                pass
        else:
            # Step B: Try Saved Naukri Session Cookies First (Skips Password & OTP!)
            logged_in_via_cookie = False
            if st.session_state.naukri_cookies:
                add_log("Checking saved Naukri login session cookies...")
                refresh_dashboard("⚡ Restoring saved Naukri session...")
                if restore_naukri_cookies(driver, st.session_state.naukri_cookies):
                    logged_in_via_cookie = True
                    add_log("✅ Logged in automatically via saved session cookies (No OTP needed)!")
                    refresh_dashboard("✅ Auto-logged in via saved session!")

            # Step C: Email + Password Login if no active session cookies
            if not logged_in_via_cookie:
                add_log("Logging in with Email ID & Password...")
                refresh_dashboard("🔐 Logging in with Email ID & Password...")
                driver.get("https://www.naukri.com/nlogin/login")
                human_sleep(3.5, 5.5)

                for switch_el in driver.find_elements(By.CSS_SELECTOR, "a, button, span, div"):
                    txt = (switch_el.text or "").strip().lower()
                    if switch_el.is_displayed() and txt in ("use email", "login with password", "use email id / username"):
                        driver.execute_script("arguments[0].click();", switch_el)
                        human_sleep(1.0, 1.5)
                        break

                for box in driver.find_elements(By.CSS_SELECTOR, "input#usernameField, input[placeholder*='Email ID'], input[placeholder*='Username'], input[type='text']"):
                    if box.is_displayed():
                        type_human(driver, box, user_data["email"])
                        break

                pwd_entered = False
                for box in driver.find_elements(By.CSS_SELECTOR, "input#passwordField, input[type='password']"):
                    if box.is_displayed():
                        type_human(driver, box, user_data["password"])
                        pwd_entered = True
                        break

                clicked_login = False
                for btn in driver.find_elements(By.CSS_SELECTOR, "button[type='submit'], button.blue-btn, button[class*='loginButton'], button"):
                    if not btn.is_displayed() or not btn.is_enabled():
                        continue
                    b_txt = (btn.text or "").strip().lower()
                    if b_txt == "login" and "otp" not in b_txt:
                        driver.execute_script("arguments[0].click();", btn)
                        clicked_login = True
                        break

                if not clicked_login and pwd_entered:
                    for box in driver.find_elements(By.CSS_SELECTOR, "input#passwordField, input[type='password']"):
                        if box.is_displayed():
                            box.send_keys(Keys.RETURN)
                            break

                add_log("Waiting 8 seconds for Naukri login response...")
                refresh_dashboard("⏳ Verifying Email & Password login...")
                human_sleep(7.5, 9.5)
                refresh_dashboard("🔍 Login response received...")

                # Check if Naukri triggered a Security OTP Verification screen after Password submit
                pwd_still_visible = any(
                    b.is_displayed() for b in driver.find_elements(By.CSS_SELECTOR, "input#passwordField, input[type='password']")
                )
                body_lower = (driver.find_element(By.TAG_NAME, "body").text or "").lower()
                otp_box_visible = any(
                    b.is_displayed()
                    for b in driver.find_elements(By.CSS_SELECTOR, "input[maxlength='1'], input[autocomplete='one-time-code'], input[placeholder*='OTP' i]")
                )

                if (not pwd_still_visible and "nlogin" in driver.current_url.lower()) or otp_box_visible or any(
                    p in body_lower for p in ["enter otp", "otp has been sent", "verification code", "verify your email", "verify your mobile"]
                ):
                    waiting_for_otp = True
                    add_log("⏸️ Naukri triggered a security OTP for new cloud login! Enter OTP in the yellow box at the top.")
                    refresh_dashboard("⏸️ Enter Naukri OTP in the yellow box at the top of this page!")
                    st.session_state.pending_otp = True
                    st.session_state.saved_user_payload = user_data
                    st.rerun()

                if "nlogin/login" not in driver.current_url.lower():
                    try:
                        st.session_state.naukri_cookies = driver.get_cookies()
                        add_log("✅ Logged in & saved session cookies for future OTP-free runs!")
                    except Exception:
                        pass

        # Dynamic Role x City Search Loops
        for loop_idx, (role, city) in enumerate(search_pairs, start=1):
            if st.session_state.applied_count >= user_data["max_jobs"]:
                break

            role_slug = re.sub(r"\s+", "-", role.strip().lower())
            city_slug = re.sub(r"\s+", "-", city.strip().lower())
            search_url = (
                f"https://www.naukri.com/{role_slug}-jobs-in-{city_slug}"
                f"?k={quote(role)}&l={quote(city)}&experience={user_data['total_exp']}&jobAge={user_data['job_age_days']}"
            )
            if wfh_params:
                search_url += f"&{wfh_params}"

            add_log(f"[Loop {loop_idx}/{len(search_pairs)}] Searching '{role}' in '{city}'...")
            refresh_dashboard(f"🔎 Loop {loop_idx}/{len(search_pairs)}: Searching {role} in {city}...")
            driver.get(search_url)
            human_sleep(5.5, 7.5)
            check_quota_expired()
            refresh_dashboard(f"📋 Loaded search page for {role} in {city}...")

            try:
                WebDriverWait(driver, 14).until(
                    EC.presence_of_element_located(
                        (By.CSS_SELECTOR, "div[data-job-id], div.srp-jobtuple-wrapper, div.cust-job-tuple, article.jobTuple, a.title, a[href*='job-listings']")
                    )
                )
            except TimeoutException:
                add_log(f"No job cards loaded for '{role}' in '{city}' (Page title: {driver.title[:45]}).")
                refresh_dashboard()
                continue

            cards = driver.find_elements(By.CSS_SELECTOR, "div[data-job-id], div.srp-jobtuple-wrapper, div.cust-job-tuple, article.jobTuple")
            extracted_jobs = []
            for c in cards:
                try:
                    jid = c.get_attribute("data-job-id") or ""
                    links = c.find_elements(By.CSS_SELECTOR, "a.title, a[href*='job-listings']")
                    if not links:
                        continue
                    href = links[0].get_attribute("href") or ""
                    title = (links[0].text or "").strip()
                    comp_el = c.find_elements(By.CSS_SELECTOR, "a.comp-name, span.comp-name, a[class*='comp-name']")
                    company = comp_el[0].text.strip() if comp_el else "Company"
                    exp_el = c.find_elements(By.CSS_SELECTOR, "span.expwdth, span[class*='exp']")
                    exp_str = exp_el[0].text.strip() if exp_el else ""
                    if not jid:
                        m = re.search(r"-(\d{10,14})(?:\?|$)", href)
                        jid = m.group(1) if m else href
                    if jid and jid not in session_seen_ids:
                        extracted_jobs.append((jid, title, company, exp_str, href))
                except Exception:
                    continue

            if not extracted_jobs:
                for lk in driver.find_elements(By.CSS_SELECTOR, "a.title, a[href*='job-listings']"):
                    try:
                        href = lk.get_attribute("href") or ""
                        title = (lk.text or "").strip()
                        if not href or not title:
                            continue
                        m = re.search(r"-(\d{10,14})(?:\?|$)", href)
                        jid = m.group(1) if m else href
                        if jid not in session_seen_ids:
                            extracted_jobs.append((jid, title, "Company", "", href))
                    except Exception:
                        continue

            add_log(f"Found {len(extracted_jobs)} jobs for '{role}' in '{city}'.")
            refresh_dashboard(capture_screen=False)

            for jid, title, company, exp_str, url in extracted_jobs:
                if st.session_state.applied_count >= user_data["max_jobs"]:
                    break

                if any(b in company.lower() for b in blacklist_terms):
                    session_seen_ids.add(jid)
                    add_log(f"Skipped (Excluded Company): {company}")
                    refresh_dashboard(capture_screen=False)
                    continue

                if exp_str and not is_exp_within_user_range(exp_str):
                    session_seen_ids.add(jid)
                    add_log(f"Skipped (Exp {exp_str} outside {user_data['min_exp_filter']}-{user_data['max_exp_filter']} yrs): {title}")
                    refresh_dashboard(capture_screen=False)
                    continue

                try:
                    driver.get(url)
                    simulate_human_reading(driver)

                    if is_job_applied():
                        session_seen_ids.add(jid)
                        continue

                    direct_btn = None
                    ext_btn = None
                    for btn in driver.find_elements(By.CSS_SELECTOR, "button#apply-button, button#company-site-button, button[class*='apply-button'], button[class*='company-site']"):
                        if not btn.is_displayed() or not btn.is_enabled():
                            continue
                        b_txt = (btn.text or "").strip().lower()
                        if b_txt == "apply":
                            direct_btn = btn
                            break
                        if "company site" in b_txt or "apply on" in b_txt:
                            ext_btn = btn

                    apply_mode = user_data["apply_mode"]

                    # CASE A: EXTERNAL COMPANY SITE APPLY
                    if direct_btn is None and ext_btn is not None:
                        if apply_mode == "Naukri Direct Only":
                            session_seen_ids.add(jid)
                            add_log(f"Skipped (External site disabled): {title}")
                            refresh_dashboard(capture_screen=False)
                            continue

                        main_tab = driver.current_window_handle
                        add_log(f"Opening External Site: {title} @ {company}")
                        refresh_dashboard(f"🌐 External Site Apply: {title} @ {company}...")
                        driver.execute_script("arguments[0].click();", ext_btn)
                        human_sleep(3.0, 4.5)

                        ext_status = process_external_ats_tab(
                            driver, main_tab, user_data, resume_info, temp_resume_path, title, company, url
                        )
                        session_seen_ids.add(jid)
                        if "Applied" in ext_status or "Submitted" in ext_status:
                            st.session_state.applied_count += 1
                            st.session_state.applied_records.append(
                                {
                                    "Channel": "External ATS",
                                    "Job Title": title,
                                    "Company": company,
                                    "City": city,
                                    "Applied At": time.strftime("%H:%M:%S"),
                                }
                            )
                            add_log(f"✅ {ext_status} ({st.session_state.applied_count}/{user_data['max_jobs']}): {title} @ {company}")
                        else:
                            add_log(f"ℹ️ {ext_status}: {title} @ {company}")
                        refresh_dashboard()
                        human_sleep(10.0, 16.0)
                        continue

                    # CASE B: NAUKRI DIRECT APPLY + CHATBOT
                    if direct_btn is None or apply_mode == "External Sites Only":
                        session_seen_ids.add(jid)
                        continue

                    add_log(f"Applying Direct: {title} @ {company}")
                    refresh_dashboard(f"📝 Applying to {title} @ {company}...")
                    driver.execute_script("arguments[0].click();", direct_btn)
                    human_sleep(2.5, 4.0)
                    check_quota_expired()
                    refresh_dashboard(f"💬 Answering chatbot for {title}...")

                    last_q = ""
                    repeats = 0
                    for _ in range(14):
                        human_sleep(2.0, 3.2)
                        if is_job_applied():
                            break
                        chats = [
                            c for c in driver.find_elements(By.CSS_SELECTOR, "div#_chatBotContainer, div[class*='chatbot_Drawer'], div[class*='chatbot']")
                            if c.is_displayed()
                        ]
                        if not chats:
                            break
                        root = chats[0]
                        msgs = [
                            m.text.strip() for m in root.find_elements(By.CSS_SELECTOR, "li.botItem, div.botMsg, div[class*='botMsg']")
                            if m.is_displayed() and m.text.strip()
                        ]
                        q_txt = msgs[-1] if msgs else ""
                        if not q_txt:
                            continue
                        if q_txt == last_q:
                            repeats += 1
                            if repeats >= 3:
                                break
                        else:
                            repeats = 0
                            last_q = q_txt

                        radios = [
                            r for r in root.find_elements(By.CSS_SELECTOR, "label.ssrc__label, button[class*='chip'], label")
                            if r.is_displayed() and r.text.strip()
                        ]
                        if radios:
                            opt_list = [r.text.strip() for r in radios]
                            ans = smart_answer(q_txt, user_data, resume_info, opt_list)
                            add_log(f"  Q: {q_txt} -> {ans}")
                            refresh_dashboard(capture_screen=False)
                            if ans is None:
                                raise UnknownQuestionSignal(q_txt, opt_list, title, company, url)
                            chosen = next((r for r in radios if ans.lower() in r.text.strip().lower()), radios[0])
                            driver.execute_script("arguments[0].click();", chosen)
                            human_sleep(0.8, 1.4)
                            for sb in root.find_elements(By.CSS_SELECTOR, "div.sendMsg, button.sendMsg, div[class*='send']"):
                                if sb.is_displayed():
                                    driver.execute_script("arguments[0].click();", sb)
                                    break
                            continue

                        boxes = [
                            b for b in root.find_elements(By.CSS_SELECTOR, "div[contenteditable='true'], input[type='text'], input[type='number'], textarea")
                            if b.is_displayed()
                        ]
                        if boxes:
                            ans = smart_answer(q_txt, user_data, resume_info)
                            add_log(f"  Q: {q_txt} -> {ans}")
                            refresh_dashboard(capture_screen=False)
                            if ans is None:
                                raise UnknownQuestionSignal(q_txt, [], title, company, url)
                            type_human(driver, boxes[-1], ans)
                            human_sleep(0.8, 1.4)
                            sent = False
                            for sb in root.find_elements(By.CSS_SELECTOR, "div.sendMsg, button.sendMsg, div[class*='send']"):
                                if sb.is_displayed():
                                    driver.execute_script("arguments[0].click();", sb)
                                    sent = True
                                    break
                            if not sent:
                                boxes[-1].send_keys(Keys.RETURN)

                    session_seen_ids.add(jid)
                    if is_job_applied():
                        st.session_state.applied_count += 1
                        st.session_state.applied_records.append(
                            {
                                "Channel": "Naukri Direct",
                                "Job Title": title,
                                "Company": company,
                                "City": city,
                                "Applied At": time.strftime("%H:%M:%S"),
                            }
                        )
                        add_log(f"✅ Applied Direct ({st.session_state.applied_count}/{user_data['max_jobs']}): {title} @ {company}")
                        refresh_dashboard()

                    refresh_dashboard("☕ Cooldown pause before next job...", capture_screen=False)
                    human_sleep(12.0, 20.0)

                except UnknownQuestionSignal as uq:
                    pending_q_obj = {
                        "jid": jid,
                        "question": uq.question,
                        "options": uq.options,
                        "job_title": uq.job_title,
                        "company": uq.company,
                        "url": uq.url,
                    }
                    add_log(f"⏸️ Paused for user answer on question: '{uq.question}'")
                    break
                except QuotaExpiredSignal:
                    raise
                except Exception:
                    session_seen_ids.add(jid)
                    continue

            if pending_q_obj:
                break

        if not pending_q_obj and not waiting_for_otp:
            add_log(f"Completed! Total jobs applied: {st.session_state.applied_count}")
            refresh_dashboard(f"✅ Completed! Applied to {st.session_state.applied_count} jobs.")

    except QuotaExpiredSignal as qe:
        add_log(f"🛑 {qe}")
        refresh_dashboard(f"🛑 {qe}")
    finally:
        if not waiting_for_otp:
            cleanup_driver()
        if temp_resume_path and os.path.exists(temp_resume_path):
            try:
                os.remove(temp_resume_path)
            except Exception:
                pass

    if pending_q_obj:
        st.session_state.pending_question = pending_q_obj
        st.session_state.saved_user_payload = user_data
        st.rerun()


# ================= HERO HEADER =================
st.markdown(
    """
    <div class="hero-card">
        <div class="hero-title">🚀 AutoApply AI — 1-Upload Smart Job Copilot</div>
        <div class="hero-sub">
            Upload your Resume PDF to auto-fill everything in 1 second. Saves your Naukri session cookies inside your .json profile so future runs skip OTP!
        </div>
        <div class="step-row">
            <span class="step-pill">📄 1. Upload Resume PDF (Auto-Fills Form)</span>
            <span class="step-pill">🔐 2. Verify OTP Once &amp; Save .json</span>
            <span class="step-pill">⚡ 3. Future Runs Auto-Login Without OTP</span>
            <span class="step-pill">🖥️ 4. Live Browser Screen + Scrollable Logs</span>
        </div>
    </div>
    """,
    unsafe_allow_html=True,
)

# ================= TOP-OF-PAGE OTP BOX (WHEN NAUKRI REQUESTS SECURITY OTP) =================
if st.session_state.pending_otp:
    with st.container(border=True):
        st.error("🔐 **Naukri Security OTP Required** — Do NOT refresh this page! Enter the OTP sent to your email/SMS below:")
        otp_c1, otp_c2 = st.columns([2, 1])
        with otp_c1:
            entered_otp = st.text_input("Enter Naukri OTP Code:", key="naukri_otp_box", placeholder="e.g. 123456")
        with otp_c2:
            st.write("")
            st.write("")
            if st.button("✅ Verify OTP & Continue", type="primary", use_container_width=True):
                if entered_otp.strip():
                    st.session_state.pending_otp = False
                    st.session_state["submitted_otp_code"] = entered_otp.strip()
                    st.rerun()
                else:
                    st.error("Please enter the OTP code.")

# ================= HUMAN-IN-THE-LOOP UNKNOWN QUESTION PROMPT =================
if st.session_state.pending_question:
    pq = st.session_state.pending_question
    with st.container(border=True):
        st.warning(f"⏸️ **Action Needed — New Screening Question Detected** ({pq['job_title']} @ {pq['company']})")
        st.markdown(f"**Question:** `{pq['question']}`")
        if pq["options"]:
            user_typed_ans = st.selectbox("Select your answer:", pq["options"], key="pq_select_input")
        else:
            user_typed_ans = st.text_input("Enter your answer:", key="pq_text_input", placeholder="Type your answer here...")

        pq_c1, pq_c2 = st.columns(2)
        with pq_c1:
            if st.button("✅ Save Answer & Continue Applying", type="primary", use_container_width=True):
                if user_typed_ans and user_typed_ans.strip():
                    q_clean = re.sub(r"\s+", " ", pq["question"]).strip().lower()
                    existing_rules = st.session_state.inp_custom_qa.strip()
                    new_rule = f"{q_clean} = {user_typed_ans.strip()}"
                    st.session_state.inp_custom_qa = f"{existing_rules}\n{new_rule}".strip()
                    if st.session_state.saved_user_payload:
                        st.session_state.saved_user_payload["custom_rules"][q_clean] = user_typed_ans.strip()
                    st.session_state.pending_question = None
                    st.session_state.auto_resume_now = True
                    st.rerun()
                else:
                    st.error("Please enter an answer before continuing.")
        with pq_c2:
            if st.button("⏭️ Skip This Job & Continue", use_container_width=True):
                if pq.get("jid"):
                    st.session_state.seen_job_ids.add(pq["jid"])
                st.session_state.pending_question = None
                st.session_state.auto_resume_now = True
                st.rerun()

# ================= STEP 1: INSTANT RESUME AUTO-FILL & SAVED PROFILE BAR =================
with st.container(border=True):
    up_c1, up_c2, up_c3 = st.columns([2.2, 2.2, 1])
    with up_c1:
        uploaded_resume = st.file_uploader(
            "📄 Step 1: Upload Resume PDF * (Auto-Fills All Fields Below)",
            type=["pdf"],
        )
    with up_c2:
        saved_profile_file = st.file_uploader(
            "⚡ Or Load Saved Profile (.json) for 1-Click OTP-Free Login",
            type=["json"],
        )
    with up_c3:
        st.write("")
        st.write("")
        if st.button("⏹️ Stop Bot", use_container_width=True):
            cleanup_driver()
            st.session_state.pending_question = None
            st.session_state.pending_otp = False
            st.session_state.auto_resume_now = False
            add_log("⏹️ Bot stopped manually by user.")
            st.session_state.status_banner = "⏹️ Bot stopped manually."

if uploaded_resume is not None:
    pdf_bytes = uploaded_resume.getvalue()
    pdf_hash = hashlib.md5(pdf_bytes).hexdigest()
    st.session_state.saved_resume_bytes = pdf_bytes
    st.session_state.saved_resume_name = uploaded_resume.name

    if pdf_hash != st.session_state.parsed_resume_hash:
        parsed = parse_resume_bytes(pdf_bytes)
        if parsed["name"]:
            st.session_state.inp_full_name = parsed["name"]
        if parsed["email"]:
            st.session_state.inp_email = parsed["email"]
        if parsed["phone"]:
            st.session_state.inp_phone = parsed["phone"]
        if parsed["exp"] > 0:
            st.session_state.inp_total_exp = parsed["exp"]
            st.session_state.inp_min_exp = max(0, parsed["exp"] - 1)
            st.session_state.inp_max_exp = min(30, parsed["exp"] + 3)
        if parsed["company"]:
            st.session_state.inp_current_company = parsed["company"]
        if parsed["designation"]:
            st.session_state.inp_current_designation = parsed["designation"]
        if parsed["suggested_roles"]:
            st.session_state.inp_roles = parsed["suggested_roles"]
        if parsed["cities"]:
            st.session_state.inp_locations = parsed["cities"]

        st.session_state.parsed_resume_hash = pdf_hash
        st.success(
            f"✅ Resume parsed! Auto-filled details & {len(parsed['skills'])} skills below. "
            f"Enter your Naukri Password & Expected CTC, and click Start!"
        )

if saved_profile_file is not None:
    raw_bytes = saved_profile_file.getvalue()
    file_hash = hashlib.md5(raw_bytes).hexdigest()
    if file_hash != st.session_state.loaded_profile_hash:
        try:
            loaded = json.loads(raw_bytes.decode("utf-8"))
            st.session_state.inp_full_name = str(loaded.get("full_name", ""))
            st.session_state.inp_email = str(loaded.get("email", ""))
            if loaded.get("password"):
                st.session_state.inp_password = str(loaded.get("password", ""))
            st.session_state.inp_phone = str(loaded.get("phone", ""))
            st.session_state.inp_current_company = str(loaded.get("current_company", ""))
            st.session_state.inp_current_designation = str(loaded.get("current_designation", ""))
            st.session_state.inp_total_exp = max(0, min(35, int(loaded.get("total_exp", 0))))
            st.session_state.inp_current_ctc = str(loaded.get("current_ctc", ""))
            st.session_state.inp_expected_ctc = str(loaded.get("expected_ctc", ""))
            st.session_state.inp_notice_days = max(0, min(120, int(loaded.get("notice_days", 0))))
            st.session_state.inp_roles = str(loaded.get("roles", ""))
            st.session_state.inp_locations = str(loaded.get("locations", "Bengaluru, Hyderabad"))
            st.session_state.inp_min_exp = max(0, min(30, int(loaded.get("min_exp_filter", 0))))
            st.session_state.inp_max_exp = max(0, min(30, int(loaded.get("max_exp_filter", 5))))
            valid_modes = [m for m in loaded.get("work_modes", ["Hybrid", "Remote"]) if m in ["Hybrid", "Remote", "Work from Office"]]
            st.session_state.inp_work_modes = valid_modes or ["Hybrid", "Remote"]
            if loaded.get("freshness") in ["Past 24 Hours", "Past 3 Days", "Past 7 Days"]:
                st.session_state.inp_freshness = loaded["freshness"]
            if loaded.get("apply_mode") in ["All Jobs (Naukri Direct + External Sites)", "Naukri Direct Only", "External Sites Only"]:
                st.session_state.inp_apply_mode = loaded["apply_mode"]
            st.session_state.inp_blacklist = str(loaded.get("blacklist", ""))
            st.session_state.inp_max_jobs = max(1, min(25, int(loaded.get("max_jobs", 10))))
            st.session_state.inp_custom_qa = str(loaded.get("custom_qa", ""))
            st.session_state.naukri_cookies = loaded.get("naukri_cookies", [])

            if loaded.get("resume_b64") and loaded.get("resume_name"):
                st.session_state.saved_resume_bytes = base64.b64decode(loaded["resume_b64"])
                st.session_state.saved_resume_name = str(loaded["resume_name"])

            st.session_state.loaded_profile_hash = file_hash
            cookie_msg = " (with saved login cookies!)" if st.session_state.naukri_cookies else ""
            st.success(f"⚡ Loaded saved profile{cookie_msg} for **{st.session_state.inp_full_name or 'user'}**! Click **Start Dynamic Auto-Apply** below.")
        except Exception:
            st.error("Invalid profile JSON file.")

active_resume_bytes = st.session_state.saved_resume_bytes
active_resume_name = st.session_state.saved_resume_name

if active_resume_name:
    st.caption(f"📎 Active Resume Ready: **{active_resume_name}**")

status_placeholder = st.empty()
if st.session_state.status_banner:
    status_placeholder.info(st.session_state.status_banner)

# ================= STEP 2: AUTO-FILLED EDITABLE 3-CARD FORM =================
col1, col2, col3 = st.columns(3, gap="medium")

with col1:
    with st.container(border=True):
        st.markdown('<div class="card-header">1. Email Login &amp; Contact</div>', unsafe_allow_html=True)
        st.markdown('<div class="card-hint">Logs in via Email ID &amp; Password</div>', unsafe_allow_html=True)
        full_name = st.text_input("Full Name *", key="inp_full_name", placeholder="Auto-filled from resume")
        email = st.text_input("Naukri Login Email ID *", key="inp_email", placeholder="Auto-filled from resume")
        password = st.text_input("Naukri Password *", type="password", key="inp_password", placeholder="Enter Naukri password")
        phone = st.text_input("Mobile Number * (For Recruiter Chatbot)", key="inp_phone", placeholder="Auto-filled from resume")

with col2:
    with st.container(border=True):
        st.markdown('<div class="card-header">2. Experience &amp; CTC (Auto-Filled)</div>', unsafe_allow_html=True)
        st.markdown('<div class="card-hint">Used for recruiter chatbot &amp; external site questions</div>', unsafe_allow_html=True)
        total_exp = st.number_input("Total Experience (Years) *", min_value=0, max_value=35, key="inp_total_exp")
        expected_ctc = st.text_input("Expected CTC (LPA) *", key="inp_expected_ctc", placeholder="e.g. 14")
        notice_days = st.number_input("Notice Period (Days) * (0 = Immediate)", min_value=0, max_value=120, key="inp_notice_days")
        current_ctc = st.text_input("Current CTC (LPA)", key="inp_current_ctc", placeholder="e.g. 10 (blank if fresher)")
        current_company = st.text_input("Current / Last Company (Auto-excluded)", key="inp_current_company", placeholder="Auto-filled from resume")
        current_designation = st.text_input("Current Role Title", key="inp_current_designation", placeholder="Auto-filled from resume")

with col3:
    with st.container(border=True):
        st.markdown('<div class="card-header">3. Job Search Filters</div>', unsafe_allow_html=True)
        st.markdown('<div class="card-hint">Edit roles/cities or adjust filters anytime</div>', unsafe_allow_html=True)
        roles_input = st.text_input("Target Job Roles *", key="inp_roles", placeholder="e.g. Data Engineer, AWS Data Engineer")
        locations_input = st.text_input("Preferred Cities *", key="inp_locations", placeholder="e.g. Bengaluru, Hyderabad")
        exp_c1, exp_c2 = st.columns(2)
        with exp_c1:
            min_exp_filter = st.number_input("Min Job Exp", min_value=0, max_value=30, key="inp_min_exp")
        with exp_c2:
            max_exp_filter = st.number_input("Max Job Exp", min_value=0, max_value=30, key="inp_max_exp")
        apply_mode = st.selectbox(
            "Apply Channel",
            ["All Jobs (Naukri Direct + External Sites)", "Naukri Direct Only", "External Sites Only"],
            key="inp_apply_mode",
        )
        work_modes = st.multiselect("Work Mode", ["Hybrid", "Remote", "Work from Office"], key="inp_work_modes")
        job_freshness = st.selectbox("Posted Within", ["Past 24 Hours", "Past 3 Days", "Past 7 Days"], key="inp_freshness")
        max_jobs = st.slider("Max Applications Per Run", min_value=1, max_value=25, key="inp_max_jobs")

with st.expander("🧠 Custom Q&A Rules & Excluded Companies (Auto-updated when you answer new questions)"):
    ex_c1, ex_c2 = st.columns(2)
    with ex_c1:
        custom_qa_text = st.text_area(
            "Saved Question Answers (keyword = answer)",
            key="inp_custom_qa",
            placeholder="relocate = Yes\nshift = Yes\nbond = No",
            height=90,
        )
    with ex_c2:
        blacklist_input = st.text_input(
            "Exclude Companies (comma-separated)",
            key="inp_blacklist",
            placeholder="e.g. TCS, Accenture",
        )

# ================= ACTION BUTTONS: START & SAVE PROFILE =================
act_c1, act_c2 = st.columns([2, 1])

with act_c1:
    start_btn = st.button("🚀 Start Dynamic Auto-Apply", type="primary", use_container_width=True)

export_data = {
    "full_name": full_name.strip(),
    "email": email.strip(),
    "password": password,
    "phone": phone.strip(),
    "current_company": current_company.strip(),
    "current_designation": current_designation.strip(),
    "total_exp": int(total_exp),
    "current_ctc": current_ctc.strip(),
    "expected_ctc": expected_ctc.strip(),
    "notice_days": int(notice_days),
    "roles": roles_input.strip(),
    "locations": locations_input.strip(),
    "min_exp_filter": int(min_exp_filter),
    "max_exp_filter": int(max_exp_filter),
    "work_modes": work_modes,
    "freshness": job_freshness,
    "apply_mode": apply_mode,
    "blacklist": blacklist_input.strip(),
    "max_jobs": int(max_jobs),
    "custom_qa": custom_qa_text,
    "resume_name": active_resume_name or "",
    "resume_b64": base64.b64encode(active_resume_bytes).decode("utf-8") if active_resume_bytes else "",
    "naukri_cookies": st.session_state.naukri_cookies,
}

with act_c2:
    st.download_button(
        "⬇️ Save Profile & Login Session (.json)",
        data=json.dumps(export_data, indent=2).encode("utf-8"),
        file_name="my_autoapply_profile.json",
        mime="application/json",
        use_container_width=True,
    )

# ================= PARSED RESUME PREVIEW =================
if active_resume_bytes:
    preview_info = parse_resume_bytes(active_resume_bytes)
    with st.expander(f"📄 Auto-Detected Resume Skills & Education ({len(preview_info['skills'])} Skills)", expanded=False):
        st.write(f"**Detected Degree:** {preview_info['degree']} | **Grad Year:** {preview_info['grad_year'] or 'N/A'}")
        if preview_info["skills"]:
            st.write("**Skills Used for Answering:** " + ", ".join(s.upper() if len(s) <= 3 else s.title() for s in preview_info["skills"]))

# ================= LIVE PROGRESS, SCROLLABLE LOGS & LIVE SCREEN VIEW =================
prog_col, met_col = st.columns([3, 1])
with prog_col:
    progress_placeholder = st.progress(min(1.0, st.session_state.applied_count / max(1, max_jobs)))
with met_col:
    metric_placeholder = st.empty()
    metric_placeholder.metric("Applications Submitted", f"{st.session_state.applied_count} / {max_jobs}")

live_c1, live_c2 = st.columns([1.15, 1], gap="medium")

with live_c1:
    st.markdown("**🖥️ Live Execution Logs (Newest on Top — Scrollable)**")
    log_placeholder = st.empty()
    render_scrollable_logs(log_placeholder, st.session_state.logs)

with live_c2:
    st.markdown("**👁️ Live Browser Screen View**")
    screen_placeholder = st.empty()
    if st.session_state.last_screenshot:
        screen_placeholder.image(st.session_state.last_screenshot, caption="Last Captured Browser Screen", use_container_width=True)
    else:
        screen_placeholder.info("When you click Start, the live Naukri browser screen will appear right here in real time.")

st.markdown("**📊 Applied Jobs Report**")
table_placeholder = st.empty()
if st.session_state.applied_records:
    df_out = pd.DataFrame(st.session_state.applied_records)
    table_placeholder.dataframe(df_out, use_container_width=True, hide_index=True)
    st.download_button(
        "⬇️ Download Report (CSV)",
        data=df_out.to_csv(index=False).encode("utf-8"),
        file_name="applied_jobs_report.csv",
        mime="text/csv",
    )
else:
    table_placeholder.info("Submitted jobs (Naukri Direct & External ATS) will appear here in real time.")

# ================= EXECUTION TRIGGER =================
submitted_otp = st.session_state.pop("submitted_otp_code", "")
if submitted_otp and st.session_state.saved_user_payload:
    run_dynamic_job_loop(
        st.session_state.saved_user_payload,
        active_resume_bytes,
        active_resume_name,
        status_placeholder,
        progress_placeholder,
        metric_placeholder,
        table_placeholder,
        log_placeholder,
        screen_placeholder,
        otp_code=submitted_otp,
    )

if st.session_state.auto_resume_now and st.session_state.saved_user_payload:
    st.session_state.auto_resume_now = False
    run_dynamic_job_loop(
        st.session_state.saved_user_payload,
        active_resume_bytes,
        active_resume_name,
        status_placeholder,
        progress_placeholder,
        metric_placeholder,
        table_placeholder,
        log_placeholder,
        screen_placeholder,
    )

if start_btn:
    roles_list = [r.strip() for r in roles_input.split(",") if r.strip()]
    locations_list = [c.strip() for c in locations_input.split(",") if c.strip()]
    freshness_map = {"Past 24 Hours": "1", "Past 3 Days": "3", "Past 7 Days": "7"}

    missing = []
    if not full_name.strip():
        missing.append("Full Name")
    if not email.strip():
        missing.append("Naukri Login Email ID")
    if not password.strip():
        missing.append("Naukri Password")
    if not phone.strip():
        missing.append("Mobile Number")
    if not expected_ctc.strip():
        missing.append("Expected CTC")
    if not roles_list:
        missing.append("Target Job Roles")
    if not locations_list:
        missing.append("Preferred Cities")
    if not active_resume_bytes:
        missing.append("Resume PDF")

    if missing:
        st.error(f"Please fill these required fields before starting: **{', '.join(missing)}**")
    else:
        cleanup_driver()
        st.session_state.running = True
        st.session_state.logs = []
        st.session_state.applied_count = 0
        st.session_state.applied_records = []
        st.session_state.seen_job_ids = set()
        st.session_state.pending_question = None
        st.session_state.pending_otp = False
        st.session_state.last_screenshot = None

        user_payload = {
            "full_name": full_name.strip(),
            "email": email.strip(),
            "password": password,
            "phone": phone.strip(),
            "current_company": current_company.strip(),
            "current_designation": current_designation.strip(),
            "total_exp": int(total_exp),
            "current_ctc": current_ctc.strip(),
            "expected_ctc": expected_ctc.strip(),
            "notice_days": int(notice_days),
            "roles": roles_list,
            "locations": locations_list,
            "min_exp_filter": int(min_exp_filter),
            "max_exp_filter": int(max_exp_filter),
            "work_modes": work_modes,
            "job_age_days": freshness_map.get(job_freshness, "7"),
            "apply_mode": apply_mode,
            "blacklist": blacklist_input.strip(),
            "custom_rules": parse_custom_qa_rules(custom_qa_text),
            "max_jobs": int(max_jobs),
        }

        run_dynamic_job_loop(
            user_payload,
            active_resume_bytes,
            active_resume_name,
            status_placeholder,
            progress_placeholder,
            metric_placeholder,
            table_placeholder,
            log_placeholder,
            screen_placeholder,
        )
