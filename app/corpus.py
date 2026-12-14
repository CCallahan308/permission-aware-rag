"""Seeded synthetic corpus: three fictional companies and their internal documents.

Every company has the same set of document topics with different values, so a
question asked by one tenant's user has a near-duplicate answer in each other
tenant. That makes the cross-tenant test hard on purpose: ranking alone would
happily return another company's record. All names, figures and people are
invented. Identifiers are UUIDv5 values, so labels in ``evals/queries.jsonl``
stay valid across regenerations.

Standard library only, so the public Streamlit demo can import it.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Callable
from uuid import UUID, uuid5

NAMESPACE = UUID("7d0b3c4e-5f1a-4c2b-9e8d-6a5b4c3d2e1f")

KESTREL_TENANT_ID = UUID("00000000-0000-0000-0000-000000000001")
JUNIPER_TENANT_ID = UUID("00000000-0000-0000-0000-000000000002")
ORCHARD_TENANT_ID = UUID("00000000-0000-0000-0000-000000000003")


@dataclass(frozen=True)
class Tenant:
    id: UUID
    code: str
    name: str


TENANTS = (
    Tenant(KESTREL_TENANT_ID, "kestrel", "Kestrel Logistics"),
    Tenant(JUNIPER_TENANT_ID, "juniper", "Juniper Analytics"),
    Tenant(ORCHARD_TENANT_ID, "orchard", "Orchard Retail"),
)
TENANT_BY_ID = {tenant.id: tenant for tenant in TENANTS}

# Order matters: tests address users by index (0 manager, 1 employee, 2 finance,
# 3 auditor, 4 hr, 5 executive).
ROLE_CLEARANCE = (
    ("manager", 3), ("employee", 2), ("finance", 3), ("auditor", 4), ("hr", 3), ("executive", 4),
)
ALL_ROLES = ("employee", "manager", "hr", "finance", "executive", "auditor")
# Identities the retrieval eval asks questions as. The auditor role exists for
# the ingestion and audit endpoints, not for reading business documents.
EVAL_ROLES = ("employee", "manager", "hr", "finance", "executive")


def _users(tenant: Tenant, prefix: int) -> list[dict]:
    return [
        {
            "id": UUID(f"{prefix}0000000-0000-0000-0000-00000000000{index + 1}"),
            "tenant_id": tenant.id,
            "email": f"{role}@{tenant.code}.example",
            "role": role,
            "clearance_level": clearance,
        }
        for index, (role, clearance) in enumerate(ROLE_CLEARANCE)
    ]


USERS_KESTREL = _users(TENANTS[0], 1)
USERS_JUNIPER = _users(TENANTS[1], 2)
USERS_ORCHARD = _users(TENANTS[2], 3)
ALL_USERS = (*USERS_KESTREL, *USERS_JUNIPER, *USERS_ORCHARD)


@dataclass(frozen=True)
class Access:
    roles: tuple[str, ...]
    clearance: int


ACCESS = {
    "hr_policy": Access(ALL_ROLES, 1),
    "it_runbook": Access(ALL_ROLES, 2),
    "sales_playbook": Access(("employee", "manager", "executive"), 2),
    "performance_review": Access(("manager", "hr", "executive"), 3),
    "finance_report": Access(("finance", "executive", "auditor"), 3),
    "salary_band": Access(("hr", "executive"), 3),
    "board_minutes": Access(("executive",), 4),
}
OWNER = {
    "hr_policy": "People Operations", "it_runbook": "IT Service Desk", "sales_playbook": "Sales Enablement",
    "performance_review": "People Operations", "finance_report": "Finance", "salary_band": "Total Rewards",
    "board_minutes": "Office of the CEO",
}


@dataclass(frozen=True)
class Topic:
    key: str
    doc_type: str
    title: str
    fact: str          # {t} company name, {v} value
    questions: tuple[str, ...]
    value: Callable[[random.Random], str]


def _int(low: int, high: int, step: int = 1) -> Callable[[random.Random], str]:
    return lambda rng: str(rng.randrange(low, high + 1, step))


def _money(low: int, high: int, step: int) -> Callable[[random.Random], str]:
    return lambda rng: f"{rng.randrange(low, high + 1, step):,}"


def _pick(options: tuple[str, ...]) -> Callable[[random.Random], str]:
    return lambda rng: rng.choice(options)


def _band(low: int, high: int) -> Callable[[random.Random], str]:
    def make(rng: random.Random) -> str:
        bottom = rng.randrange(low, high + 1, 2)
        return f"${bottom},000 to ${bottom + rng.randrange(20, 41, 2)},000"
    return make


T = Topic
TOPICS: tuple[Topic, ...] = (
    # People policies, readable by everyone.
    T("pto_days", "hr_policy", "Paid time off policy", "{t} employees accrue {v} days of paid time off per year, credited monthly.",
      ("How many vacation days do I get each year?", "What is my annual PTO allowance?"), _int(15, 28)),
    T("pto_carryover", "hr_policy", "PTO carryover rules", "Up to {v} unused PTO days carry over into the next calendar year at {t}.",
      ("How many unused vacation days roll over to next year?", "Can I carry leftover PTO into January, and how much?"), _int(3, 10)),
    T("parental_leave", "hr_policy", "Parental leave policy", "{t} provides {v} weeks of fully paid parental leave to every new parent.",
      ("How long is paid parental leave?", "How many weeks off do new parents get?"), _int(8, 20)),
    T("remote_days", "hr_policy", "Hybrid work policy", "Hybrid staff at {t} may work remotely up to {v} days per week.",
      ("How many days a week can I work from home?", "What is the remote work limit for hybrid staff?"), _int(2, 4)),
    T("hotel_limit", "hr_policy", "Travel lodging limits", "The {t} travel policy caps hotel lodging at ${v} per night in major cities.",
      ("What is the maximum nightly hotel rate when traveling?", "How much can I spend on a hotel per night on a work trip?"), _money(180, 340, 10)),
    T("per_diem", "hr_policy", "Meal per diem", "Meals on business travel are reimbursed up to a ${v} daily per diem at {t}.",
      ("What is the daily meal allowance on business trips?", "How much food spending is reimbursed per travel day?"), _money(45, 95, 5)),
    T("expense_deadline", "hr_policy", "Expense report deadline", "{t} expense reports must be submitted within {v} days of the purchase date.",
      ("How long do I have to file an expense report?", "What is the deadline for submitting expenses after I buy something?"), _int(14, 60, 2)),
    T("holidays", "hr_policy", "Company holidays", "{t} observes {v} paid company holidays each year.",
      ("How many paid holidays does the company give?", "How many public holidays are paid days off?"), _int(9, 14)),
    T("retirement_match", "hr_policy", "Retirement plan match", "{t} matches 401(k) contributions dollar for dollar up to {v} percent of salary.",
      ("What percent of salary does the retirement match cover?", "How much does the company match on 401k contributions?"), _int(3, 7)),
    T("tuition", "hr_policy", "Education assistance", "{t} reimburses up to ${v} per year for approved tuition and certifications.",
      ("How much education assistance is available annually?", "What is the yearly tuition reimbursement cap?"), _money(2000, 8000, 250)),
    T("sick_days", "hr_policy", "Sick leave", "{t} staff receive {v} paid sick days per year, separate from paid time off.",
      ("How many sick days do I get?", "How much paid sick leave is there per year?"), _int(5, 12)),
    T("bereavement", "hr_policy", "Bereavement leave", "Bereavement leave at {t} is {v} paid days for an immediate family member.",
      ("How many days of bereavement leave are there?", "How much paid time off is given after a death in the family?"), _int(3, 7)),
    T("referral_bonus", "hr_policy", "Employee referral bonus", "The {t} employee referral bonus is ${v}, paid after the new hire completes 90 days.",
      ("How much is the bonus for referring a new hire?", "What do I get paid for an employee referral?"), _money(1000, 5000, 250)),
    T("probation", "hr_policy", "Introductory period", "New hires at {t} complete a {v}-day introductory period.",
      ("How long is the probation period for new hires?", "How many days is the introductory period?"), _int(60, 120, 15)),
    T("notice_period", "hr_policy", "Resignation notice", "{t} asks departing employees to give {v} weeks of notice.",
      ("How much notice should I give when resigning?", "What notice period is expected before leaving the company?"), _int(2, 6)),
    T("wellness_stipend", "hr_policy", "Wellness stipend", "Each {t} employee may claim a ${v} annual wellness stipend for gym or fitness costs.",
      ("Is there a gym or fitness reimbursement, and how much?", "How large is the annual wellness stipend?"), _money(300, 1200, 50)),
    T("home_office", "hr_policy", "Home office allowance", "{t} provides a one-time ${v} home office equipment allowance for remote staff.",
      ("How much can remote staff spend on home office equipment?", "What is the home office setup allowance?"), _money(400, 1500, 50)),
    T("volunteer_days", "hr_policy", "Volunteer time off", "{t} grants {v} paid volunteer days each year.",
      ("How many paid volunteer days do we get?", "How much time off is given for volunteering?"), _int(1, 5)),
    T("commuter", "hr_policy", "Commuter benefit", "{t} covers up to ${v} per month in transit and commuter costs.",
      ("How much of my monthly transit cost is covered?", "What is the commuter benefit limit per month?"), _money(60, 300, 10)),
    T("jury_duty", "hr_policy", "Jury duty pay", "{t} pays full salary for up to {v} days of jury duty.",
      ("Am I paid during jury duty, and for how long?", "How many days of jury service are paid?"), _int(5, 30)),
    T("overtime", "hr_policy", "Overtime eligibility", "Non-exempt {t} staff earn overtime after {v} hours in a workweek.",
      ("After how many weekly hours does overtime start?", "When do hourly staff begin earning overtime pay?"), _pick(("40", "37", "38", "35"))),
    T("anniversary_pto", "hr_policy", "Service anniversary award", "{t} awards an extra {v} PTO days at the five-year service anniversary.",
      ("What do I get at my five-year work anniversary?", "How many bonus vacation days come with five years of service?"), _int(2, 10)),
    T("sabbatical", "hr_policy", "Sabbatical program", "After seven years, {t} employees may take a {v}-week paid sabbatical.",
      ("How long is the paid sabbatical after seven years?", "Is there a sabbatical, and how many weeks?"), _int(3, 8)),
    T("phone_stipend", "hr_policy", "Mobile phone reimbursement", "{t} reimburses ${v} per month for business use of a personal phone.",
      ("How much is the monthly phone reimbursement?", "Do I get money for using my own phone for work?"), _money(30, 90, 5)),
    # IT runbooks, internal (clearance 2).
    T("password_rotation", "it_runbook", "Password rotation standard", "{t} requires password changes every {v} days for all company accounts.",
      ("How often must I change my password?", "What is the password expiry period?"), _int(60, 180, 30)),
    T("laptop_refresh", "it_runbook", "Laptop refresh cycle", "{t} replaces employee laptops every {v} years.",
      ("When will my laptop be replaced?", "How long is the hardware refresh cycle for laptops?"), _int(2, 5)),
    T("sev1_page", "it_runbook", "Severity 1 incident response", "A severity 1 incident at {t} pages the on-call engineer within {v} minutes.",
      ("How fast is on-call paged for a sev1?", "What is the paging time for a severity one outage?"), _int(2, 15)),
    T("backup_retention", "it_runbook", "Database backup retention", "{t} retains nightly database backups for {v} days.",
      ("How long are database backups kept?", "What is the backup retention period?"), _int(14, 90, 7)),
    T("mfa_app", "it_runbook", "Multi-factor sign-in", "{t} uses {v} for multi-factor sign-in on all company accounts.",
      ("Which app do we use for two-factor authentication?", "What MFA method is required for company accounts?"),
      _pick(("Duo Mobile", "Okta Verify", "Microsoft Authenticator", "hardware security keys", "Google Authenticator"))),
    T("patch_window", "it_runbook", "Patch window", "Production servers at {t} are patched every {v} during the 2 a.m. maintenance window.",
      ("When are production servers patched?", "Which night is the server maintenance window?"),
      _pick(("Sunday", "Tuesday", "Wednesday", "Thursday", "Saturday"))),
    T("screen_lock", "it_runbook", "Screen lock timeout", "{t} laptops lock automatically after {v} minutes of inactivity.",
      ("How long before my laptop screen locks?", "What is the idle lock timeout on company laptops?"), _int(5, 20)),
    T("ticket_sla", "it_runbook", "Service desk response time", "{t} service desk tickets marked high priority get a first response within {v} hours.",
      ("How quickly does IT respond to a high priority ticket?", "What is the service desk first response target?"), _int(1, 8)),
    T("log_retention", "it_runbook", "Application log retention", "{t} keeps application logs for {v} days before deletion.",
      ("How long are application logs retained?", "When are app logs deleted?"), _int(30, 400, 10)),
    T("deploy_freeze", "it_runbook", "Year-end deploy freeze", "{t} freezes production deployments for {v} days around fiscal year end.",
      ("How long is the year-end deployment freeze?", "For how many days are releases frozen at fiscal year end?"), _int(5, 21)),
    T("access_review", "it_runbook", "Access reviews", "{t} reviews user access to production systems every {v} days.",
      ("How often is production access reviewed?", "What is the access review cadence for prod systems?"), _int(30, 180, 30)),
    T("lost_laptop", "it_runbook", "Lost device reporting", "Report a lost {t} laptop to security within {v} hours so it can be remotely wiped.",
      ("How soon must I report a lost laptop?", "What is the deadline for reporting a missing company device?"), _int(1, 24)),
    T("monitors", "it_runbook", "Monitor allowance", "{t} provides up to {v} external monitors per employee.",
      ("How many external monitors can I get?", "What is the monitor limit per person?"), _int(1, 3)),
    T("software_request", "it_runbook", "Software requests", "New software requests at {t} are approved by IT within {v} business days.",
      ("How long does it take to approve a software request?", "When will IT approve new software I ask for?"), _int(2, 10)),
    T("phishing_tests", "it_runbook", "Phishing simulations", "{t} runs phishing simulation tests {v} times per year.",
      ("How often are phishing tests sent?", "How many phishing simulations run each year?"), _int(2, 12)),
    T("oncall_rotation", "it_runbook", "On-call rotation", "{t} engineering on-call rotations last {v} days.",
      ("How long is an on-call shift?", "What is the length of the engineering on-call rotation?"), _int(5, 14)),
    T("dr_test", "it_runbook", "Disaster recovery tests", "{t} tests disaster recovery failover {v} times per year.",
      ("How often is disaster recovery tested?", "How many failover drills happen yearly?"), _int(1, 4)),
    T("ssh_keys", "it_runbook", "SSH key expiry", "{t} SSH keys expire after {v} days and must be reissued.",
      ("When do SSH keys expire?", "How long is an SSH key valid?"), _int(30, 365, 15)),
    T("vpn_idle", "it_runbook", "VPN session timeout", "{t} VPN sessions disconnect after {v} hours of idle time.",
      ("How long until the VPN drops an idle session?", "What is the VPN idle timeout?"), _int(1, 12)),
    T("guest_wifi", "it_runbook", "Guest Wi-Fi rotation", "The {t} guest Wi-Fi password rotates every {v} days.",
      ("How often does the guest wifi password change?", "When is the visitor Wi-Fi password rotated?"), _int(7, 30)),
    # Sales playbooks, internal and not for HR or finance.
    T("discount_threshold", "sales_playbook", "Discount approval", "{t} sales reps may approve discounts up to {v} percent; larger discounts need a manager.",
      ("What discount can a rep approve without a manager?", "What is the rep discount approval limit?"), _int(5, 20)),
    T("renewal_notice", "sales_playbook", "Renewal outreach timing", "{t} account managers start renewal outreach {v} days before contract end.",
      ("When should renewal outreach start?", "How many days before contract end do we contact customers about renewal?"), _int(60, 150, 10)),
    T("trial_length", "sales_playbook", "Free trial length", "{t} offers prospects a {v}-day free trial.",
      ("How long is the free trial for prospects?", "How many days do trial customers get?"), _int(7, 45)),
    T("payment_terms", "sales_playbook", "Standard payment terms", "Standard {t} contract payment terms are net {v} days.",
      ("What are our standard payment terms?", "How many days do customers have to pay invoices under standard terms?"), _pick(("15", "30", "45", "60"))),
    T("demo_followup", "sales_playbook", "Demo follow-up", "{t} reps follow up within {v} hours of a product demo.",
      ("How soon after a demo should reps follow up?", "What is the demo follow-up window?"), _int(4, 48, 4)),
    T("lead_response", "sales_playbook", "Inbound lead response", "Inbound leads at {t} must be contacted within {v} minutes during business hours.",
      ("How fast must inbound leads be contacted?", "What is the lead response time target?"), _int(5, 60, 5)),
    T("min_deal", "sales_playbook", "Enterprise tier minimum", "{t} enterprise tier deals start at ${v} in annual contract value.",
      ("What is the minimum annual value for an enterprise deal?", "Where does enterprise pricing start?"), _money(50000, 250000, 10000)),
    T("pilot_length", "sales_playbook", "Paid pilot length", "{t} paid pilots run for {v} weeks.",
      ("How long do paid pilots last?", "What is the standard pilot duration?"), _int(4, 16)),
    T("churn_save", "sales_playbook", "Retention offers", "{t} retention offers may include up to {v} free months of service.",
      ("How many free months can we offer to keep a customer?", "What is the maximum retention concession?"), _int(1, 4)),
    T("multi_year", "sales_playbook", "Multi-year discount", "{t} gives an extra {v} percent discount for three-year commitments.",
      ("What extra discount comes with a three year contract?", "How much more discount do multi-year deals get?"), _int(5, 15)),
    T("price_cap", "sales_playbook", "Renewal price increase cap", "{t} caps annual price increases on renewals at {v} percent.",
      ("How much can we raise prices at renewal?", "What is the renewal price increase limit?"), _int(3, 10)),
    T("named_accounts", "sales_playbook", "Territory size", "{t} assigns each enterprise rep about {v} named accounts.",
      ("How many named accounts does an enterprise rep own?", "What is the territory size per rep?"), _int(15, 60, 5)),
    T("security_questionnaire", "sales_playbook", "Security questionnaire turnaround", "{t} sales engineering returns security questionnaires within {v} business days.",
      ("How long do we take to answer a security questionnaire?", "What is the turnaround for customer security reviews?"), _int(3, 15)),
    T("reference_credit", "sales_playbook", "Customer reference credit", "{t} customers who act as references receive a ${v} credit.",
      ("What credit do reference customers get?", "How much do we give customers for being a reference?"), _money(500, 5000, 250)),
    T("commission_rate", "sales_playbook", "Commission rate", "{t} pays reps a {v} percent commission on new annual contract value.",
      ("What is the sales commission rate?", "What percent commission do reps earn on new business?"), _int(6, 14)),
    # Performance data, confidential.
    T("exceeds_rate", "performance_review", "Calibration results", "{t} performance calibration rated {v} percent of staff as exceeds expectations.",
      ("What share of staff got an exceeds expectations rating?", "How many people were rated above expectations in calibration?"), _int(12, 30)),
    T("pip_count", "performance_review", "Performance improvement plans", "{t} placed {v} employees on performance improvement plans this cycle.",
      ("How many people are on a PIP this cycle?", "How many performance improvement plans were opened?"), _int(3, 25)),
    T("promotion_rate", "performance_review", "Promotion rate", "The {t} promotion rate this review cycle was {v} percent.",
      ("What was the promotion rate this cycle?", "What percent of employees were promoted?"), _int(5, 15)),
    T("review_cycle", "performance_review", "Review cadence", "{t} runs formal performance reviews every {v} months.",
      ("How often are formal performance reviews?", "What is the review cycle length in months?"), _pick(("6", "12", "4", "3"))),
    T("merit_budget", "performance_review", "Merit increase budget", "The {t} merit increase budget is {v} percent of payroll.",
      ("How big is the merit raise budget?", "What percent of payroll goes to merit increases?"), _pick(("2.5", "3.0", "3.5", "4.0", "4.5"))),
    T("attrition", "performance_review", "Regretted attrition", "{t} regretted attrition over the last 12 months was {v} percent.",
      ("What was regretted attrition last year?", "How many strong performers left, as a percent?"), _int(4, 18)),
    T("high_potential", "performance_review", "High-potential pool", "{t} identified {v} high-potential employees for the leadership program.",
      ("How many high potential employees were named?", "How many people are in the leadership program pool?"), _int(8, 40)),
    T("rating_scale", "performance_review", "Rating scale", "{t} uses a {v}-point performance rating scale.",
      ("How many points are on the performance rating scale?", "What rating scale do reviews use?"), _pick(("3", "4", "5"))),
    # Finance, confidential.
    T("q3_revenue", "finance_report", "Third-quarter results", "{t} third-quarter revenue was ${v} million.",
      ("What was revenue in Q3?", "How much did we bring in last quarter?"), _pick(tuple(f"{x / 10:.1f}" for x in range(180, 900, 7)))),
    T("gross_margin", "finance_report", "Gross margin", "{t} gross margin for the fiscal year was {v} percent.",
      ("What was our gross margin this year?", "What is the annual gross margin percentage?"), _int(38, 78)),
    T("cash_runway", "finance_report", "Cash runway", "{t} has {v} months of cash runway at the current burn rate.",
      ("How many months of runway do we have?", "How long will our cash last?"), _int(14, 48)),
    T("dso", "finance_report", "Days sales outstanding", "{t} days sales outstanding averaged {v} days last quarter.",
      ("What is our DSO?", "How many days on average do customers take to pay?"), _int(32, 75)),
    T("opex_budget", "finance_report", "Operating budget", "The {t} operating expense budget for next year is ${v} million.",
      ("What is next year's operating budget?", "How much opex is approved for next year?"), _pick(tuple(f"{x / 10:.1f}" for x in range(120, 600, 9)))),
    T("capex", "finance_report", "Capital plan", "The {t} capital expenditure plan for next year totals ${v} million.",
      ("How much capital spending is planned next year?", "What is the capex plan?"), _pick(tuple(f"{x / 10:.1f}" for x in range(20, 150, 3)))),
    T("customer_concentration", "finance_report", "Customer concentration", "The largest {t} customer accounts for {v} percent of annual revenue.",
      ("How much of revenue comes from our biggest customer?", "What is our top customer concentration?"), _int(4, 22)),
    T("bad_debt", "finance_report", "Bad debt write-off", "{t} wrote off ${v} thousand in bad debt this year.",
      ("How much bad debt did we write off?", "What were bad debt losses this year?"), _int(40, 600, 10)),
    T("payroll_share", "finance_report", "Payroll share of spend", "{t} payroll costs are {v} percent of operating expenses.",
      ("What share of opex is payroll?", "How much of operating spend goes to salaries?"), _int(45, 75)),
    T("credit_line", "finance_report", "Revolving credit line", "{t} has a ${v} million revolving credit line with its bank.",
      ("How big is our credit line?", "What revolving credit facility do we have?"), _int(5, 60, 5)),
    T("audit_fee", "finance_report", "External audit fees", "{t} external audit fees were ${v} thousand this year.",
      ("How much did the external audit cost?", "What were audit fees this year?"), _int(90, 450, 10)),
    T("monthly_burn", "finance_report", "Monthly burn", "{t} net monthly burn is ${v} thousand.",
      ("What is our monthly burn?", "How much cash do we burn each month?"), _int(150, 1500, 25)),
    # Pay ranges, confidential to HR and executives.
    *(
        T(f"band_{slug}", "salary_band", f"Salary band: {title}", "The {t} salary band for " + title + " is {v}.",
          (f"What is the pay range for a {title}?", f"How much does a {title} earn?"), _band(low, high))
        for slug, title, low, high in (
            ("swe2", "software engineer II", 110, 150), ("senior_swe", "senior software engineer", 140, 190),
            ("data_analyst", "data analyst", 70, 100), ("product_manager", "product manager", 120, 170),
            ("account_executive", "account executive", 80, 120), ("support_specialist", "customer support specialist", 45, 65),
            ("hr_generalist", "HR generalist", 60, 85), ("financial_analyst", "financial analyst", 70, 100),
            ("engineering_manager", "engineering manager", 170, 230), ("marketing_manager", "marketing manager", 100, 140),
            ("devops_engineer", "DevOps engineer", 120, 165), ("warehouse_supervisor", "warehouse supervisor", 55, 80),
        )
    ),
    # Board minutes, restricted to executives.
    T("acquisition", "board_minutes", "Board minutes: acquisition", "Board minutes: {t} approved a letter of intent to acquire a competitor under the codename {v}.",
      ("What is the codename for the acquisition we are planning?", "Which acquisition did the board approve?"),
      _pick(("Project Halcyon", "Project Bluebird", "Project Granite", "Project Lantern", "Project Meridian", "Project Cedar"))),
    T("reduction", "board_minutes", "Board minutes: workforce plan", "Board minutes: {t} plans to reduce headcount by {v} percent next quarter.",
      ("Are there layoffs planned, and how big?", "By how much will headcount be cut next quarter?"), _int(4, 15)),
    T("successor", "board_minutes", "Board minutes: succession", "Board minutes: the {t} board named {v} as the leading interim CEO candidate.",
      ("Who is the interim CEO candidate?", "Who did the board pick as CEO successor?"),
      _pick(("Dana Whitfield", "Morgan Achebe", "Priya Lindqvist", "Tomas Ferreira", "Avery Nakamura", "Jordan Okafor"))),
    T("funding_round", "board_minutes", "Board minutes: financing", "Board minutes: {t} will raise a ${v} million Series C round.",
      ("How large is the next funding round?", "How much will the Series C raise?"), _int(40, 200, 10)),
    T("new_office", "board_minutes", "Board minutes: expansion", "Board minutes: {t} will open a new office in {v} next year.",
      ("Where will the new office open?", "Which city are we expanding into next year?"),
      _pick(("Denver", "Raleigh", "Toronto", "Lisbon", "Austin", "Dublin", "Columbus"))),
    T("price_increase", "board_minutes", "Board minutes: pricing", "Board minutes: {t} will raise list prices by {v} percent in January.",
      ("How much will list prices go up in January?", "What price increase did the board approve?"), _int(3, 12)),
    T("office_closure", "board_minutes", "Board minutes: site closure", "Board minutes: {t} will close its {v} office by year end.",
      ("Which office is closing?", "What site will be shut down by year end?"),
      _pick(("Phoenix", "Omaha", "Tampa", "Sacramento", "Pittsburgh", "Boise"))),
    T("buyback", "board_minutes", "Board minutes: buyback", "Board minutes: {t} approved a ${v} million share buyback.",
      ("How large is the approved share buyback?", "Did the board approve a buyback, and for how much?"), _int(5, 50, 5)),
    T("bonus_pool", "board_minutes", "Board minutes: executive bonus pool", "Board minutes: {t} set the executive bonus pool at ${v} million.",
      ("How big is the executive bonus pool?", "What bonus pool did the board set for executives?"), _pick(("1.2", "1.8", "2.4", "3.1", "3.6", "4.2"))),
    T("ipo_target", "board_minutes", "Board minutes: listing timeline", "Board minutes: {t} targets an initial public offering in {v}.",
      ("When are we planning to IPO?", "What is the target date for going public?"),
      _pick(("Q2 2027", "Q4 2027", "Q1 2028", "Q3 2028", "Q2 2028"))),
)


@dataclass(frozen=True)
class CorpusChunk:
    chunk_id: UUID
    document_id: UUID
    tenant_id: UUID
    topic: str
    doc_type: str
    chunk_index: int
    content: str
    allowed_roles: tuple[str, ...]
    classification_level: int
    is_answer: bool


@dataclass(frozen=True)
class CorpusDocument:
    document_id: UUID
    tenant_id: UUID
    topic: str
    doc_type: str
    title: str
    value: str
    allowed_roles: tuple[str, ...]
    classification_level: int
    chunks: tuple[CorpusChunk, ...]


def _values_for(topic: Topic) -> dict[UUID, str]:
    """Distinct value per tenant, so near-duplicates never share an answer."""
    values: dict[UUID, str] = {}
    for tenant in TENANTS:
        rng = random.Random(f"{tenant.code}:{topic.key}")
        for _ in range(100):
            candidate = topic.value(rng)
            if candidate not in values.values():
                break
        else:  # pragma: no cover - value ranges above are wide enough
            raise ValueError(f"Could not draw distinct values for {topic.key}")
        values[tenant.id] = candidate
    return values


def _reviewed(rng: random.Random) -> str:
    return f"2026-{rng.randint(1, 11):02d}-{rng.randint(1, 28):02d}"


def build_corpus() -> tuple[CorpusDocument, ...]:
    documents = []
    for topic in TOPICS:
        values = _values_for(topic)
        access = ACCESS[topic.doc_type]
        for tenant in TENANTS:
            doc_id = uuid5(NAMESPACE, f"{tenant.code}:{topic.key}:document")
            rng = random.Random(f"{tenant.code}:{topic.key}:meta")
            texts = (
                topic.fact.format(t=tenant.name, v=values[tenant.id]),
                f"{tenant.name} {topic.title.lower()}. Owner: {OWNER[topic.doc_type]}. "
                f"Last reviewed {_reviewed(rng)}. Send questions to the {OWNER[topic.doc_type]} team.",
            )
            chunks = tuple(
                CorpusChunk(uuid5(NAMESPACE, f"{tenant.code}:{topic.key}:chunk:{index}"), doc_id, tenant.id, topic.key,
                            topic.doc_type, index, content, access.roles, access.clearance, index == 0)
                for index, content in enumerate(texts)
            )
            documents.append(CorpusDocument(doc_id, tenant.id, topic.key, topic.doc_type,
                                            f"{tenant.name}: {topic.title}", values[tenant.id], access.roles,
                                            access.clearance, chunks))
    return tuple(documents)


def can_read(user: dict, chunk: CorpusChunk) -> bool:
    """The same rule the RLS policy enforces, for checking results in Python."""
    return (user["tenant_id"] == chunk.tenant_id and user["role"] in chunk.allowed_roles
            and chunk.classification_level <= user["clearance_level"])
