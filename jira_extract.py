
import os
import requests
import pandas as pd
from requests.auth import HTTPBasicAuth
from tqdm import tqdm
from datetime import datetime

# ==========================
# STEP 1: Config
# ==========================
JIRA_DOMAIN = os.getenv("JIRA_DOMAIN")
EMAIL =  os.getenv("JIRA_EMAIL")
API_TOKEN = os.getenv("JIRA_API_TOKEN")
HEADERS = {"Accept": "application/json"}

#SPRINT_ID = 156  # SIN
SPRINT_ID = 255  # SFS
WORKING_HOURS_PER_DAY = 8  # 1d = 8h = 480 min

# ==========================
# Helper functions
# ==========================
def convert_estimate_to_minutes(estimate):
    if estimate in [None, "Not Set", ""]:
        return None
    estimate = str(estimate).lower().strip()
    if estimate.isdigit():
        return int(estimate) / 60
    minutes = 0
    for part in estimate.split():
        if 'w' in part:
            minutes += int(part.replace('w', '')) * 5 * WORKING_HOURS_PER_DAY * 60
        elif 'd' in part:
            minutes += int(part.replace('d', '')) * WORKING_HOURS_PER_DAY * 60
        elif 'h' in part:
            minutes += int(part.replace('h', '')) * 60
        elif 'm' in part:
            minutes += int(part.replace('m', ''))
    return minutes

# ==========================
# STEP 2: Fetch sprint issues
# ==========================
all_data = []
start_at = 0
max_results = 50

# Get total number of issues for the sprint
total_issues_resp = requests.get(
    f"{JIRA_DOMAIN}/rest/agile/1.0/sprint/{SPRINT_ID}/issue?maxResults=1",
    headers=HEADERS,
    auth=HTTPBasicAuth(EMAIL, API_TOKEN)
)
total_issues = total_issues_resp.json().get("total", 0)

# Single-line unified progress bar
pbar = tqdm(total=total_issues, desc=f"Sprint {SPRINT_ID} download", unit="issue")

while True:
    url = f"{JIRA_DOMAIN}/rest/agile/1.0/sprint/{SPRINT_ID}/issue?startAt={start_at}&maxResults={max_results}"
    response = requests.get(url, headers=HEADERS, auth=HTTPBasicAuth(EMAIL, API_TOKEN))
    if response.status_code != 200:
        print(f"❌ Failed to fetch sprint issues: {response.status_code} - {response.text}")
        break
    issues = response.json().get("issues", [])
    if not issues:
        break

    for issue in issues:
        TICKET_KEY = issue["key"]
        fields = issue["fields"]

        ticket_type = fields.get("issuetype", {}).get("name", "")

        created_at = fields.get("created", "")
        resolved_at = fields.get("resolutiondate", "")
        created_month = pd.to_datetime(created_at).strftime('%Y-%m-%d %H:%M:%S') if created_at else None
        resolved_month = pd.to_datetime(resolved_at).strftime('%Y-%m-%d %H:%M:%S') if resolved_at else None

        ticket_original_estimate = fields.get("timetracking", {}).get("originalEstimate")
        ticket_original_estimate_min = convert_estimate_to_minutes(ticket_original_estimate) if ticket_original_estimate else None

        # ======================
        # New: Bug count if Story
        # ======================
        bug_count = 0
        if ticket_type.lower() == "story":
            SubBug = fields.get("Sub-Bug", [])
            for sub in SubBug:
                if sub.get("fields", {}).get("issuetype", {}).get("name", "").lower() == "Sub-Bug":
                    bug_count += 1
            issue_links = fields.get("issuelinks", [])
            for link in issue_links:
                linked_issue = link.get("inwardIssue") or link.get("outwardIssue")
                if linked_issue and linked_issue.get("fields", {}).get("issuetype", {}).get("name", "").lower() == "Sub-Bug":
                    bug_count += 1

        # ======================
        # New: Parent info if Sub-Bug
        # ======================
        parent_key, parent_summary = None, None
        if ticket_type.lower() == "sub-bug":
            parent = fields.get("parent", {})
            parent_key = parent.get("key")
            parent_summary = parent.get("fields", {}).get("summary")

        # ======================
        # Fetch estimate history
        # ======================
        estimate_history = []
        start_est = 0
        while True:
            url_est = f"{JIRA_DOMAIN}/rest/api/3/issue/{TICKET_KEY}/changelog?startAt={start_est}&maxResults=100"
            resp_est = requests.get(url_est, headers=HEADERS, auth=HTTPBasicAuth(EMAIL, API_TOKEN))
            if resp_est.status_code != 200:
                break
            histories = resp_est.json().get("values", [])
            for entry in histories:
                for item in entry.get("items", []):
                    if item.get("field", "").lower() == "timeoriginalestimate":
                        est_val_str = item.get("toString", "Not Set")
                        est_val_raw = item.get("to")
                        if est_val_raw and str(est_val_raw).isdigit():
                            est_minutes = int(est_val_raw) / 60
                            est_display = f"{int(est_val_raw)//3600}h"
                        else:
                            est_minutes = convert_estimate_to_minutes(est_val_str)
                            est_display = est_val_str
                        estimate_history.append({
                            "author": entry["author"]["displayName"],
                            "estimate": est_display,
                            "estimate_min": est_minutes,
                            "date": entry["created"]
                        })
            if len(histories) < 100:
                break
            start_est += 100

        # ======================
        # Fetch worklogs
        # ======================
        worklogs = []
        start_wl = 0
        while True:
            url_wl = f"{JIRA_DOMAIN}/rest/api/3/issue/{TICKET_KEY}/worklog?startAt={start_wl}&maxResults=100"
            resp_wl = requests.get(url_wl, headers=HEADERS, auth=HTTPBasicAuth(EMAIL, API_TOKEN))
            if resp_wl.status_code != 200:
                break
            logs = resp_wl.json().get("worklogs", [])
            worklogs.extend(logs)
            if len(logs) < 100:
                break
            start_wl += 100

        # ======================
        # Latest per-user estimate
        # ======================
        latest_user_estimates = {}
        for eh in estimate_history:
            user = eh["author"]
            date = pd.to_datetime(eh["date"])
            if user not in latest_user_estimates or date > pd.to_datetime(latest_user_estimates[user]["date"]):
                latest_user_estimates[user] = eh

        for user, est in latest_user_estimates.items():
            all_data.append({
                "Issue Key": TICKET_KEY,
                "Ticket Type": ticket_type,
                #"Bug Count (if Story)": bug_count,
                "Parent Key": parent_key,
                #"Parent Summary": parent_summary,
                "User": user,
                #"Time Spent (Seconds)": None,
                "Time Spent": None,
                "Time Spent (min)": None,
                "TicketOriginalestimate": ticket_original_estimate,
                "TicketOriginalestimate (min)": ticket_original_estimate_min,
                "Original Estimate (per User)": est["estimate"],
                "Original Estimate (min) per User": est["estimate_min"],
                "Original Estimate Author": est["author"],
                "Estimate Set Date": est["date"],
                "Created Month": created_month,
                "Resolved Month": resolved_month
            })

        for log in worklogs:
            user_name = log["author"]["displayName"]
            all_data.append({
                "Issue Key": TICKET_KEY,
                "Ticket Type": ticket_type,
                #"Bug Count (if Story)": bug_count,
                "Parent Key": parent_key,
                #"Parent Summary": parent_summary,
                "User": user_name,
                #"Time Spent (Seconds)": log["timeSpentSeconds"],
                "Time Spent": log["timeSpent"],
                "Time Spent (min)": convert_estimate_to_minutes(log["timeSpent"]),
                "TicketOriginalestimate": ticket_original_estimate,
                "TicketOriginalestimate (min)": ticket_original_estimate_min,
                "Original Estimate (per User)": None,
                "Original Estimate (min) per User": None,
                "Original Estimate Author": None,
                "Estimate Set Date": None,
                "Created Month": created_month,
                "Resolved Month": resolved_month
            })

        # Update unified progress bar
        pbar.update(1)

    if len(issues) < max_results:
        break
    start_at += max_results

pbar.close()

# ==========================
# STEP 3: Export
# ==========================
df = pd.DataFrame(all_data)
REPORT_DATE = datetime.now().strftime("%Y-%m-%d")
output_filename = f"Sprint_Worklogs_Detailes_{SPRINT_ID}_{REPORT_DATE}.xlsx"
df.to_excel(output_filename, index=False, engine="openpyxl")
print(f"✅ {output_filename} generated")


