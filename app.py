import base64
import hashlib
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
from selenium.webdriver.support.ui import WebDriverWait

# ================= PAGE CONFIG =================
st.set_page_config(
    page_title="AutoApply AI — Automated Job Application Portal",
    page_icon="🚀",
    layout="wide",
)

# ================= DEFAULT WIDGET STATE =================
FORM_DEFAULTS = {
    "inp_full_name": "",
    "inp_email": "",
    "inp_password": "",
    "inp_phone": "",
    "inp_current_company": "",
    "inp_previous_company": "",
    "inp_current_designation": "",
    "inp_total_exp": 0,
    "inp_relevant_exp": 0,
    "inp_current_ctc": "",
    "inp_expected_ctc": "",
    "inp_roles": "",
    "inp_locations": "",
    "inp_min_exp": 0,
    "inp_max_exp": 5,
    "inp_work_modes": ["Hybrid", "Remote"],
    "inp_freshness": "Past 24 Hours",
    "inp_notice_days": 0,
    "inp_lwd": "",
    "inp_max_jobs": 10,
    "inp_degree": "",
    "inp_grad_year": "",
    "inp_headless": True,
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
    "saved_resume_bytes": None,
    "saved_resume_name": "",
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


# ================= UNIVERSAL RESUME PARSER =================
def parse_uploaded_resume(file_path):
    raw_text = ""
    if file_path and os.path.exists(file_path):
        try:
            from pypdf import PdfReader
            reader = PdfReader(file_path)
            raw_text = "\n".join(page.extract_text() or "" for page in reader.pages)
        except Exception:
            try:
                import PyPDF2
                with open(file_path, "rb") as f:
                    reader = PyPDF2.PdfReader(f)
                    raw_text = "\n".join(page.extract_text() or "" for page in reader.pages)
            except Exception:
                raw_text = ""

    lower_text = raw_text.lower()

    skill_catalog = [
        "python", "java", "c++", "c#", ".net", "javascript", "typescript", "golang",
        "ruby", "php", "scala", "r", "sql", "mysql", "postgresql", "oracle", "mongodb",
        "nosql", "snowflake", "redshift", "bigquery", "pyspark", "spark", "hadoop",
        "hive", "kafka", "airflow", "databricks", "etl", "elt", "data warehouse",
        "data modeling", "pandas", "numpy", "power bi", "tableau", "excel",
        "aws", "s3", "glue", "lambda", "ec2", "step functions", "azure",
        "data factory", "synapse", "adls", "gcp", "react", "angular", "vue",
        "node", "express", "django", "flask", "fastapi", "spring boot", "rest api",
        "graphql", "html", "css", "docker", "kubernetes", "jenkins", "terraform",
        "git", "github", "ci/cd", "linux", "selenium", "playwright", "cypress",
        "testng", "junit", "jira", "postman", "sap", "salesforce", "servicenow",
        "machine learning", "deep learning", "nlp", "tensorflow", "pytorch",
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

    return {
        "raw_text": raw_text,
        "lower_text": lower_text,
        "skills": detected_skills,
        "degree": detected_degree,
        "grad_year": detected_grad_year,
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


# ================= HUMAN-PACED BROWSER HELPERS =================
class QuotaExpiredSignal(Exception):
    pass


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
            time.sleep(random.uniform(0.12, 0.24))
        else:
            time.sleep(random.uniform(0.03, 0.08))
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
        human_sleep(1.6, 2.8)
    driver.execute_script("window.scrollTo({top: 0, behavior: 'smooth'});")
    human_sleep(0.8, 1.5)


def create_chrome_driver(headless):
    options = webdriver.ChromeOptions()
    options.add_argument("--start-maximized")
    options.add_argument("--disable-blink-features=AutomationControlled")
    options.add_argument("--disable-notifications")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--disable-gpu")
    options.add_argument("--disable-extensions")
    options.add_argument("--renderer-process-limit=2")

    if headless:
        options.add_argument("--headless=new")
        options.add_argument("--window-size=1366,768")

    chrome_bin = shutil.which("chromium") or shutil.which("chromium-browser")
    driver_bin = shutil.which("chromedriver")
    if chrome_bin:
        options.binary_location = chrome_bin

    if driver_bin:
        return webdriver.Chrome(service=Service(driver_bin), options=options)
    return webdriver.Chrome(options=options)


# ================= DYNAMIC SMART ANSWERING ENGINE =================
def smart_answer(question_raw, user_data, resume_info, options_list=None, is_date=False):
    q = question_raw.strip().lower()
    opts = [o.strip() for o in (options_list or []) if o.strip()]
    opts_lower = [o.lower() for o in opts]

    for kw, custom_ans in user_data["custom_rules"].items():
        if kw in q:
            return custom_ans

    full_name = user_data["full_name"].strip()
    parts = full_name.split()
    first_name = " ".join(parts[:-1]) if len(parts) > 1 else full_name
    last_name = parts[-1] if len(parts) > 1 else ""

    if "first name" in q or "given name" in q:
        return first_name
    if "last name" in q or "surname" in q or "family name" in q:
        return last_name
    if any(k in q for k in ["full name", "your name", "candidate name"]):
        return full_name
    if "email" in q or "e-mail" in q:
        return user_data["email"]
    if any(k in q for k in ["phone", "mobile", "contact number", "cell", "whatsapp"]):
        return user_data["phone"]

    if any(k in q for k in ["previous company", "past company", "earlier company", "last company"]):
        return user_data["previous_company"] or user_data["current_company"]
    if any(k in q for k in ["company", "employer", "organization", "working at", "current org"]):
        return user_data["current_company"] or "Not Applicable"
    if any(k in q for k in ["designation", "job title", "current role", "present role"]):
        if not any(k in q for k in ["describe", "explain", "responsibilities", "about"]):
            return user_data["current_designation"]

    if any(k in q for k in ["lwd", "last working day", "last working date", "relieving date", "exit date"]):
        if user_data["lwd"]:
            if is_date and "/" in user_data["lwd"]:
                d_parts = user_data["lwd"].split("/")
                if len(d_parts) == 3:
                    return f"{d_parts[2]}-{d_parts[1]}-{d_parts[0]}"
            return user_data["lwd"]

    notice_days = int(user_data["notice_days"])
    if any(k in q for k in ["serving notice", "on notice"]):
        return "Yes" if notice_days > 0 else "No"
    if any(k in q for k in ["immediate joiner", "join immediately", "available immediately"]):
        return "Yes" if notice_days <= 15 else "No"
    if any(k in q for k in ["notice", "how soon", "joining time", "days to join"]):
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
            return None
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

    if any(k in q for k in ["relocate", "relocation", "commute"]):
        return "Yes"

    if any(k in q for k in ["location", "city", "residing", "based out"]):
        if opts:
            for loc in user_data["locations"]:
                aliases = ["bengaluru", "bangalore"] if loc.lower() in ("bengaluru", "bangalore") else [loc.lower()]
                for a in aliases:
                    for o in opts:
                        if a in o.lower():
                            return o
        return user_data["locations"][0] if user_data["locations"] else ""

    deg = user_data["degree"] or resume_info["degree"]
    grad_yr = user_data["grad_year"] or resume_info["grad_year"]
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
        return str(user_data["relevant_exp"] or user_data["total_exp"])

    if "relevant" in q and ("experience" in q or "years" in q):
        return str(user_data["relevant_exp"] or user_data["total_exp"])
    if any(k in q for k in ["total experience", "overall experience", "years of experience", "work experience", "how many years"]):
        return str(user_data["total_exp"])

    if any(k in q for k in ["about yourself", "briefly describe", "summary", "tell us about", "key projects"]):
        top_sk = ", ".join(s.upper() if len(s) <= 3 else s.title() for s in detected_skills[:8])
        role_txt = user_data["current_designation"] or (user_data["roles"][0] if user_data["roles"] else "Professional")
        comp_txt = f" at {user_data['current_company']}" if user_data["current_company"] else ""
        skills_clause = f" with hands-on expertise in {top_sk}" if top_sk else ""
        return (
            f"{role_txt} with {user_data['total_exp']} years of experience{comp_txt}{skills_clause}. "
            f"Looking forward to contributing to impactful projects."
        )

    if ("require" in q and ("sponsor" in q or "visa" in q)) or "disability" in q or "criminal" in q:
        return "No"
    if opts_lower and ("yes" in opts_lower and "no" in opts_lower):
        return "Yes"

    return None


# ================= DYNAMIC LOOP JOB RUNNER =================
def run_dynamic_job_loop(user_data, resume_bytes, resume_name, status_box, metric_box, table_box, log_box):
    temp_resume_path = ""
    if resume_bytes and resume_name:
        safe_name = f"tmp_{int(time.time())}_{re.sub(r'[^a-zA-Z0-9._-]', '_', resume_name)}"
        temp_resume_path = os.path.join(os.getcwd(), safe_name)
        with open(temp_resume_path, "wb") as f:
            f.write(resume_bytes)

    resume_info = parse_uploaded_resume(temp_resume_path)
    add_log(
        f"Loaded user profile ({user_data['full_name']}) | Detected {len(resume_info['skills'])} skills from resume."
    )

    search_pairs = [(r, loc) for r in user_data["roles"] for loc in user_data["locations"]]
    add_log(
        f"Created {len(search_pairs)} dynamic search loops across {len(user_data['roles'])} roles & {len(user_data['locations'])} cities."
    )

    driver = create_chrome_driver(user_data["headless"])
    st.session_state.active_driver = driver
    st.session_state.applied_count = 0
    st.session_state.applied_records = []
    session_seen_ids = set()

    def refresh_dashboard(banner_msg=""):
        if banner_msg:
            st.session_state.status_banner = banner_msg
            status_box.info(banner_msg)
        metric_box.metric(
            "Jobs Applied (Current Session)",
            f"{st.session_state.applied_count} / {user_data['max_jobs']}",
        )
        if st.session_state.applied_records:
            table_box.dataframe(
                pd.DataFrame(st.session_state.applied_records),
                use_container_width=True,
                hide_index=True,
            )
        log_box.code("\n".join(st.session_state.logs[-25:]), language="text")

    def check_quota_expired():
        body = (driver.find_element(By.TAG_NAME, "body").text or "").lower()
        if any(p in body for p in ["your daily quota has been expired", "daily quota has been expired", "quota has been expired"]):
            raise QuotaExpiredSignal("Daily application quota expired on portal. Stopping automatically.")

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
        add_log("Opening login page...")
        refresh_dashboard("🔐 Logging in to job portal...")
        driver.get("https://www.naukri.com/nlogin/login")
        human_sleep(4.0, 6.0)

        for box in driver.find_elements(By.CSS_SELECTOR, "input#usernameField, input[placeholder*='Email ID'], input[type='text']"):
            if box.is_displayed():
                type_human(driver, box, user_data["email"])
                break

        for box in driver.find_elements(By.CSS_SELECTOR, "input#passwordField, input[type='password']"):
            if box.is_displayed():
                type_human(driver, box, user_data["password"])
                box.send_keys(Keys.RETURN)
                break

        add_log("Waiting 18 seconds for login / OTP verification...")
        refresh_dashboard("⏳ Waiting for login / OTP check...")
        human_sleep(16.0, 20.0)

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
            human_sleep(5.0, 7.5)
            check_quota_expired()

            try:
                WebDriverWait(driver, 12).until(
                    EC.presence_of_element_located((By.CSS_SELECTOR, "div.srp-jobtuple-wrapper, article.jobTuple, div.cust-job-tuple"))
                )
            except TimeoutException:
                add_log(f"No listings found for '{role}' in '{city}'. Moving to next loop...")
                refresh_dashboard()
                continue

            cards = driver.find_elements(By.CSS_SELECTOR, "div.srp-jobtuple-wrapper, article.jobTuple, div.cust-job-tuple")
            extracted_jobs = []
            for c in cards:
                try:
                    jid = c.get_attribute("data-job-id") or ""
                    links = c.find_elements(By.CSS_SELECTOR, "a.title, a[href*='job-listings']")
                    if not links:
                        continue
                    href = links[0].get_attribute("href") or ""
                    title = (links[0].text or "").strip()
                    comp_el = c.find_elements(By.CSS_SELECTOR, "a.comp-name, span.comp-name")
                    company = comp_el[0].text.strip() if comp_el else "Company"
                    exp_el = c.find_elements(By.CSS_SELECTOR, "span.expwdth, span[class*='exp']")
                    exp_str = exp_el[0].text.strip() if exp_el else ""
                    if not jid:
                        m = re.search(r"-(\d{10,14})(?:\?|$)", href)
                        jid = m.group(1) if m else href
                    if jid not in session_seen_ids:
                        session_seen_ids.add(jid)
                        extracted_jobs.append((jid, title, company, exp_str, href))
                except Exception:
                    continue

            add_log(f"Found {len(extracted_jobs)} unique jobs for '{role}' in '{city}'.")
            refresh_dashboard()

            for jid, title, company, exp_str, url in extracted_jobs:
                if st.session_state.applied_count >= user_data["max_jobs"]:
                    break

                if not is_exp_within_user_range(exp_str):
                    add_log(f"Skipped (Exp {exp_str} outside {user_data['min_exp_filter']}-{user_data['max_exp_filter']} yrs): {title}")
                    refresh_dashboard()
                    continue

                try:
                    driver.get(url)
                    simulate_human_reading(driver)

                    if is_job_applied():
                        continue

                    apply_btn = None
                    for btn in driver.find_elements(By.CSS_SELECTOR, "button#apply-button, button.apply-button, button[class*='apply-button']"):
                        if btn.is_displayed() and btn.is_enabled() and (btn.text or "").strip().lower() == "apply":
                            apply_btn = btn
                            break

                    if not apply_btn:
                        add_log(f"Skipped (External site / No direct apply): {title}")
                        refresh_dashboard()
                        continue

                    add_log(f"Applying: {title} @ {company} ({exp_str})")
                    refresh_dashboard(f"📝 Applying to {title} @ {company}...")
                    driver.execute_script("arguments[0].click();", apply_btn)
                    human_sleep(2.5, 4.0)
                    check_quota_expired()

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
                            add_log(f"  Q: {q_txt} -> Ans: {ans}")
                            refresh_dashboard()
                            if ans is None:
                                break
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
                            add_log(f"  Q: {q_txt} -> Ans: {ans}")
                            refresh_dashboard()
                            if ans is None:
                                break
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

                    if is_job_applied():
                        st.session_state.applied_count += 1
                        st.session_state.applied_records.append(
                            {
                                "Role Search": role,
                                "Job Title": title,
                                "Company": company,
                                "City": city,
                                "Experience": exp_str,
                                "Applied At": time.strftime("%H:%M:%S"),
                            }
                        )
                        add_log(f"✅ Applied ({st.session_state.applied_count}/{user_data['max_jobs']}): {title} @ {company}")
                        refresh_dashboard()

                    add_log("Human cooldown pause before next job...")
                    refresh_dashboard("☕ Human cooldown pause before next job...")
                    human_sleep(14.0, 25.0)

                except QuotaExpiredSignal:
                    raise
                except Exception:
                    continue

        add_log(f"All loops finished! Total jobs applied: {st.session_state.applied_count}")
        refresh_dashboard(f"✅ Completed! Applied to {st.session_state.applied_count} jobs.")

    except QuotaExpiredSignal as qe:
        add_log(f"🛑 {qe}")
        refresh_dashboard(f"🛑 {qe}")
    finally:
        cleanup_driver()
        if temp_resume_path and os.path.exists(temp_resume_path):
            try:
                os.remove(temp_resume_path)
            except Exception:
                pass


# ================= PUBLIC WEB UI =================
st.title("🚀 AutoApply AI — Automated Job Application Portal")
st.markdown(
    "Fill your details once and download your **Profile File (`.json`)**. "
    "Next day, upload that single file to auto-fill everything in 1 click—zero data is stored on our server."
)

# Quick Profile Loader for Returning Daily Users
with st.container(border=True):
    q_col1, q_col2 = st.columns([2, 1])
    with q_col1:
        saved_profile_file = st.file_uploader(
            "⚡ Returning User? Upload Your Saved Profile (.json) to Auto-Fill Form & Resume",
            type=["json"],
        )
    with q_col2:
        st.write("")
        if st.button("⏹️ Stop Running Bot", use_container_width=True):
            cleanup_driver()
            add_log("⏹️ Bot stopped manually by user.")
            st.session_state.status_banner = "⏹️ Bot stopped manually."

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
            st.session_state.inp_previous_company = str(loaded.get("previous_company", ""))
            st.session_state.inp_current_designation = str(loaded.get("current_designation", ""))
            st.session_state.inp_total_exp = max(0, min(35, int(loaded.get("total_exp", 0))))
            st.session_state.inp_relevant_exp = max(0, min(35, int(loaded.get("relevant_exp", 0))))
            st.session_state.inp_current_ctc = str(loaded.get("current_ctc", ""))
            st.session_state.inp_expected_ctc = str(loaded.get("expected_ctc", ""))
            st.session_state.inp_roles = str(loaded.get("roles", ""))
            st.session_state.inp_locations = str(loaded.get("locations", ""))
            st.session_state.inp_min_exp = max(0, min(30, int(loaded.get("min_exp_filter", 0))))
            st.session_state.inp_max_exp = max(0, min(30, int(loaded.get("max_exp_filter", 5))))
            valid_modes = [m for m in loaded.get("work_modes", ["Hybrid", "Remote"]) if m in ["Hybrid", "Remote", "Work from Office"]]
            st.session_state.inp_work_modes = valid_modes or ["Hybrid", "Remote"]
            if loaded.get("freshness") in ["Past 24 Hours", "Past 3 Days", "Past 7 Days"]:
                st.session_state.inp_freshness = loaded["freshness"]
            st.session_state.inp_notice_days = max(0, min(120, int(loaded.get("notice_days", 0))))
            st.session_state.inp_lwd = str(loaded.get("lwd", ""))
            st.session_state.inp_max_jobs = max(1, min(25, int(loaded.get("max_jobs", 10))))
            st.session_state.inp_degree = str(loaded.get("degree", ""))
            st.session_state.inp_grad_year = str(loaded.get("grad_year", ""))
            st.session_state.inp_custom_qa = str(loaded.get("custom_qa", ""))

            if loaded.get("resume_b64") and loaded.get("resume_name"):
                st.session_state.saved_resume_bytes = base64.b64decode(loaded["resume_b64"])
                st.session_state.saved_resume_name = str(loaded["resume_name"])

            st.session_state.loaded_profile_hash = file_hash
            st.success(f"Profile & resume loaded for {st.session_state.inp_full_name or 'user'}! Just review and click Start.")
        except Exception:
            st.error("Invalid profile JSON file.")

status_placeholder = st.empty()
if st.session_state.status_banner:
    status_placeholder.info(st.session_state.status_banner)

with st.form("public_user_form"):
    c1, c2, c3 = st.columns(3)

    with c1:
        st.subheader("1. Candidate & Portal Login")
        full_name = st.text_input("Full Name *", key="inp_full_name", placeholder="e.g. Rahul Sharma")
        email = st.text_input("Naukri Login Email *", key="inp_email", placeholder="e.g. rahul.sharma@gmail.com")
        password = st.text_input("Naukri Password *", type="password", key="inp_password", placeholder="Enter your portal password")
        phone = st.text_input("Mobile Number *", key="inp_phone", placeholder="e.g. 9876543210")
        uploaded_resume = st.file_uploader("Upload Resume (PDF) *", type=["pdf"])
        if st.session_state.saved_resume_name and uploaded_resume is None:
            st.caption(f"📎 Restored from profile: **{st.session_state.saved_resume_name}**")

    with c2:
        st.subheader("2. Career & Compensation")
        current_company = st.text_input("Current / Last Company", key="inp_current_company", placeholder="e.g. Infosys / Wipro")
        previous_company = st.text_input("Previous Company", key="inp_previous_company", placeholder="Optional")
        current_designation = st.text_input("Current / Target Role Title", key="inp_current_designation", placeholder="e.g. Software Developer")
        total_exp = st.number_input("Total Experience (Years)", min_value=0, max_value=35, key="inp_total_exp")
        relevant_exp = st.number_input("Relevant Experience (Years)", min_value=0, max_value=35, key="inp_relevant_exp")
        current_ctc = st.text_input("Current CTC (LPA)", key="inp_current_ctc", placeholder="e.g. 8")
        expected_ctc = st.text_input("Expected CTC (LPA) *", key="inp_expected_ctc", placeholder="e.g. 12")

    with c3:
        st.subheader("3. Dynamic Search Loops")
        roles_input = st.text_input(
            "Target Job Roles (comma-separated) *",
            key="inp_roles",
            placeholder="e.g. Java Developer, Backend Engineer",
        )
        locations_input = st.text_input(
            "Preferred Cities (comma-separated) *",
            key="inp_locations",
            placeholder="e.g. Bengaluru, Hyderabad, Pune",
        )
        exp_col1, exp_col2 = st.columns(2)
        with exp_col1:
            min_exp_filter = st.number_input("Min Job Exp (Yrs)", min_value=0, max_value=30, key="inp_min_exp")
        with exp_col2:
            max_exp_filter = st.number_input("Max Job Exp (Yrs)", min_value=0, max_value=30, key="inp_max_exp")

        work_modes = st.multiselect(
            "Work Mode Filter",
            ["Hybrid", "Remote", "Work from Office"],
            key="inp_work_modes",
        )
        job_freshness = st.selectbox(
            "Job Posted Within",
            options=["Past 24 Hours", "Past 3 Days", "Past 7 Days"],
            key="inp_freshness",
        )
        notice_days = st.number_input("Notice Period (Days)", min_value=0, max_value=120, key="inp_notice_days")
        lwd = st.text_input("Last Working Day (Optional)", key="inp_lwd", placeholder="DD/MM/YYYY")
        max_jobs = st.slider("Max Applications Per Run", min_value=1, max_value=25, key="inp_max_jobs")

    with st.expander("4. Optional Education, Custom Q&A & Save Profile Settings"):
        ec1, ec2 = st.columns(2)
        with ec1:
            degree = st.text_input("Highest Qualification", key="inp_degree", placeholder="e.g. B.Tech / MBA / MCA")
            grad_year = st.text_input("Graduation Year", key="inp_grad_year", placeholder="e.g. 2022")
            headless = st.checkbox("Headless Mode (Keep checked on live server; uncheck on local PC)", key="inp_headless")
            save_pwd_in_file = st.checkbox("Include password inside downloaded profile file (only for personal device)", value=False)
        with ec2:
            custom_qa_text = st.text_area(
                "Custom Question Answers (one per line: keyword = answer)",
                key="inp_custom_qa",
                placeholder="cgpa = 8.4\nshift = Yes\nrelocate = Yes",
                height=110,
            )

    submit_btn = st.form_submit_button("▶️ Start Dynamic Auto-Apply", use_container_width=True)

# Export / Download Profile File for Future 1-Click Auto-Fill
active_resume_bytes = uploaded_resume.getvalue() if uploaded_resume is not None else st.session_state.saved_resume_bytes
active_resume_name = uploaded_resume.name if uploaded_resume is not None else st.session_state.saved_resume_name

export_data = {
    "full_name": full_name.strip(),
    "email": email.strip(),
    "password": password if save_pwd_in_file else "",
    "phone": phone.strip(),
    "current_company": current_company.strip(),
    "previous_company": previous_company.strip(),
    "current_designation": current_designation.strip(),
    "total_exp": int(total_exp),
    "relevant_exp": int(relevant_exp),
    "current_ctc": current_ctc.strip(),
    "expected_ctc": expected_ctc.strip(),
    "roles": roles_input.strip(),
    "locations": locations_input.strip(),
    "min_exp_filter": int(min_exp_filter),
    "max_exp_filter": int(max_exp_filter),
    "work_modes": work_modes,
    "freshness": job_freshness,
    "notice_days": int(notice_days),
    "lwd": lwd.strip(),
    "max_jobs": int(max_jobs),
    "degree": degree.strip(),
    "grad_year": grad_year.strip(),
    "custom_qa": custom_qa_text,
    "resume_name": active_resume_name or "",
    "resume_b64": base64.b64encode(active_resume_bytes).decode("utf-8") if active_resume_bytes else "",
}

st.download_button(
    "⬇️ Save My Profile & Resume (.json) for 1-Click Daily Auto-Fill",
    data=json.dumps(export_data, indent=2).encode("utf-8"),
    file_name="my_autoapply_profile.json",
    mime="application/json",
    use_container_width=True,
)

metric_placeholder = st.empty()
metric_placeholder.metric("Jobs Applied (Current Session)", f"{st.session_state.applied_count} / {max_jobs}")

st.subheader("Applied Jobs Report")
table_placeholder = st.empty()
if st.session_state.applied_records:
    df_out = pd.DataFrame(st.session_state.applied_records)
    table_placeholder.dataframe(df_out, use_container_width=True, hide_index=True)
    st.download_button(
        "⬇️ Download Applied Jobs Report (CSV)",
        data=df_out.to_csv(index=False).encode("utf-8"),
        file_name="applied_jobs_report.csv",
        mime="text/csv",
    )

st.subheader("Live Execution Logs")
log_placeholder = st.empty()
log_placeholder.code(
    "\n".join(st.session_state.logs[-25:]) if st.session_state.logs else "Waiting for user inputs...",
    language="text",
)

if submit_btn:
    roles_list = [r.strip() for r in roles_input.split(",") if r.strip()]
    locations_list = [c.strip() for c in locations_input.split(",") if c.strip()]
    freshness_map = {"Past 24 Hours": "1", "Past 3 Days": "3", "Past 7 Days": "7"}

    missing = []
    if not full_name.strip():
        missing.append("Full Name")
    if not email.strip():
        missing.append("Naukri Login Email")
    if not password.strip():
        missing.append("Naukri Password")
    if not phone.strip():
        missing.append("Mobile Number")
    if not roles_list:
        missing.append("Target Job Roles")
    if not locations_list:
        missing.append("Preferred Cities")
    if not active_resume_bytes:
        missing.append("Resume PDF")

    if missing:
        st.error(f"Please fill these required fields before starting: {', '.join(missing)}")
    else:
        cleanup_driver()
        st.session_state.running = True
        st.session_state.logs = []

        user_payload = {
            "full_name": full_name.strip(),
            "email": email.strip(),
            "password": password,
            "phone": phone.strip(),
            "current_company": current_company.strip(),
            "previous_company": previous_company.strip(),
            "current_designation": current_designation.strip(),
            "total_exp": int(total_exp),
            "relevant_exp": int(relevant_exp),
            "current_ctc": current_ctc.strip(),
            "expected_ctc": expected_ctc.strip(),
            "roles": roles_list,
            "locations": locations_list,
            "min_exp_filter": int(min_exp_filter),
            "max_exp_filter": int(max_exp_filter),
            "work_modes": work_modes,
            "job_age_days": freshness_map.get(job_freshness, "1"),
            "notice_days": int(notice_days),
            "lwd": lwd.strip(),
            "degree": degree.strip(),
            "grad_year": grad_year.strip(),
            "custom_rules": parse_custom_qa_rules(custom_qa_text),
            "max_jobs": int(max_jobs),
            "headless": headless,
        }

        run_dynamic_job_loop(
            user_payload,
            active_resume_bytes,
            active_resume_name,
            status_placeholder,
            metric_placeholder,
            table_placeholder,
            log_placeholder,
        )
