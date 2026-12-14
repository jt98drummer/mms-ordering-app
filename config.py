"""
MMS Order App - configuration.
All settings come from environment variables so no secrets live in code.
Copy .env.example to .env and fill in your values, OR set env vars in your host.
"""
import os, re

# Local dev convenience: load a .env sitting next to this file so the keys
# documented in .env.example actually take effect when running `python app.py`.
# Real environment variables always win, so hosted config (Render) is untouched.
def _load_dotenv():
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    try:
        with open(path, encoding="utf-8") as f:
            for raw in f:
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                v = v.strip()
                if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                    v = v[1:-1]                       # quoted: taken literally
                else:
                    # unquoted: drop an inline "   # comment" (as .env.example uses),
                    # which would otherwise BECOME the value (e.g. a bogus webhook secret)
                    v = re.split(r"(?:^|\s+)#", v, maxsplit=1)[0].strip()
                os.environ.setdefault(k.strip(), v)
    except FileNotFoundError:
        pass
    except Exception:
        pass


_load_dotenv()


def _get(name, default=""):
    return os.environ.get(name, default)

# --- Gelato ---
GELATO_API_KEY = _get("GELATO_API_KEY", "")          # from Gelato dashboard > API keys
ORDER_API      = "https://order.gelatoapis.com/v4/orders"
QUOTE_API      = "https://order.gelatoapis.com/v4/orders:quote"
PRODUCT_SEARCH = "https://product.gelatoapis.com/v3/catalogs/{catalog}/products:search"
GELATO_MODE    = _get("GELATO_MODE", "dry").lower()   # dry | draft | live

PUBLIC_BASE_URL = _get("PUBLIC_BASE_URL", "http://localhost:8000").rstrip("/")

# --- Logo edition (Jayce 2026-12-14): the 75th-anniversary logo for 2027 only ---
# Business cards, apparel and swag carry the "MMS 75 YEARS" logo through
# LOGO_EDITION_UNTIL, then go back to the standard MMS logos by themselves.
#   auto     -> "75th" up to and including LOGO_EDITION_UNTIL, "standard" after it
#   75th     -> always the anniversary logos
#   standard -> always the normal MMS logos
# Both sets of print files, previews and Printify products stay in the repo side by
# side (branding.EDITIONS), so switching is this one setting. Documents never change.
LOGO_EDITION       = _get("LOGO_EDITION", "auto").strip().lower()
LOGO_EDITION_UNTIL = _get("LOGO_EDITION_UNTIL", "2027-12-31").strip()

CARD_PRODUCT_UID  = _get("CARD_PRODUCT_UID",  "cards_pf_bx_pt_350-gsm-coated-silk_cl_4-4_hor")
FLYER_PRODUCT_UID = _get("FLYER_PRODUCT_UID", "cards_pf_lt_pt_250-gsm-coated-silk_cl_4-4_ver")

SHIPMENT_METHOD = _get("SHIPMENT_METHOD", "normal")   # normal | standard | express
CURRENCY        = _get("CURRENCY", "USD")

COMPANY_NAME = "Miller Mechanical Specialties Inc."
COMPANY_URL  = "www.mmsinconline.com"
NOTIFY_EMAIL = _get("NOTIFY_EMAIL", "jtomlin@mmsinconline.com")

# --- Flask session secret (set FLASK_SECRET in host env for production) ---
SECRET_KEY = _get("FLASK_SECRET", "dev-only-not-secret-change-me")

# --- Microsoft 365 / Entra ---
# Sign-in uses the delegated auth-code flow; receipts/approvals use app-only Graph mail.
MS_TENANT_ID     = _get("MS_TENANT_ID", "")
MS_CLIENT_ID     = _get("MS_CLIENT_ID", "")
MS_CLIENT_SECRET = _get("MS_CLIENT_SECRET", "")       # SECRET -> host env only, never in code
MS_REDIRECT_PATH = _get("MS_REDIRECT_PATH", "/auth/callback")
MS_AUTHORITY     = ("https://login.microsoftonline.com/" + MS_TENANT_ID) if MS_TENANT_ID else ""
MS_SCOPES        = ["User.Read"]                      # delegated sign-in + basic profile
GRAPH_BASE       = "https://graph.microsoft.com/v1.0"

# Auth is ON only when all three Entra values are present; otherwise the app runs
# in DEV mode (synthetic user, role switchable) so the site keeps working.
AUTH_ENABLED = bool(MS_TENANT_ID and MS_CLIENT_ID and MS_CLIENT_SECRET)

# Mailbox that Graph sends receipts/approvals *from* (needs app-only Mail.Send).
MAIL_SENDER = _get("MAIL_SENDER", NOTIFY_EMAIL)
MAIL_MODE   = _get("MAIL_MODE", "auto").lower()       # auto = send if creds else save to outbox
# TEST switch (Jayce 2026-12-07): when set, EVERY email the app sends goes ONLY to this
# address - receipts, approvals, rejections, alerts, anniversary emails. To/CC/BCC are
# replaced, the subject starts with [TEST] and a box at the top says who it would have
# gone to. Approve/Reject links in a redirected email still work. Blank = normal delivery.
MAIL_REDIRECT_TO = _get("MAIL_REDIRECT_TO", "").strip()

# --- Where accounting receipts go ---
ACCOUNTING_EMAIL  = _get("ACCOUNTING_EMAIL", "accounting@mmsinconline.com")
# Where a manager's own over-limit order escalates (no self-approval).
ESCALATION_EMAIL  = _get("ESCALATION_EMAIL", NOTIFY_EMAIL)
# Backup approvers (comma-separated): they see and can decide EVERY request on the
# /approvals page, e.g. while a manager is away. Blank = only the person's own
# manager (from Microsoft 365) can decide. Nobody can ever approve their own order.
APPROVAL_BACKUP_EMAILS = set(e.strip().lower() for e in
    _get("APPROVAL_BACKUP_EMAILS", "").split(",") if e.strip())

# Test routing (Jayce, 2026-12-14): send ONE person's approval requests to someone
# other than their Microsoft 365 manager, without touching Entra. Comma-separated
# "orderer=approver" pairs, e.g. "a@mmsinconline.com=b@mmsinconline.com". /health
# shows how many are set; delete it after the test. Never routes to the orderer.
APPROVER_OVERRIDES = {}
for _pair in _get("APPROVER_OVERRIDES", "").split(","):
    if "=" in _pair:
        _who, _to = (x.strip().lower() for x in _pair.split("=", 1))
        if _who and _to and _who != _to:
            APPROVER_OVERRIDES[_who] = _to

# --- Roles / tiers ---
ROLE_MANAGER, ROLE_FSE, ROLE_EMPLOYEE = "manager", "fse", "employee"
PRIVILEGED_ROLES = (ROLE_MANAGER, ROLE_FSE)           # less-restricted swag tier
ROLE_CLAIM_MAP = {   # Entra App Role "value" -> our tier
    "Manager": ROLE_MANAGER, "manager": ROLE_MANAGER,
    "FSE": ROLE_FSE, "fse": ROLE_FSE, "FieldSalesEngineer": ROLE_FSE,
    "Employee": ROLE_EMPLOYEE, "employee": ROLE_EMPLOYEE,
}
DEFAULT_ROLE = ROLE_EMPLOYEE
DEV_ROLE     = _get("DEV_ROLE", ROLE_EMPLOYEE).lower()  # dev-mode default view

# Emails allowed to PREVIEW other roles in production (a private toggle to verify
# the non-FSE safety net). Only these signed-in users ever see or use it.
ROLE_PREVIEW_EMAILS = set(e.strip().lower() for e in
    _get("ROLE_PREVIEW_EMAILS", "jtomlin@mmsinconline.com").split(",") if e.strip())

# --- Safety-net caps (all adjustable via env) ---
DOC_MAX_QTY              = int(_get("DOC_MAX_QTY", "25"))          # sheets per document

# --- Swag budgets (company card, per 2-month period; see budget.py) ---
# Spend accrues per user and gates checkout: within budget places immediately,
# an order that would exceed it routes to the manager for approval. Managers are
# unlimited. These replace the old per-order unit/$ caps.
FSE_BUDGET_USD           = float(_get("FSE_BUDGET_USD", "250"))
# Employees have NO dollar budget — every company-card order of theirs needs
# manager approval instead. Kept only so an existing env var is harmless.
EMPLOYEE_BUDGET_USD      = float(_get("EMPLOYEE_BUDGET_USD", "0"))

# --- Business-card quantity limits by role (manager = unlimited) ---
CARD_MAX_QTY_EMPLOYEE    = int(_get("CARD_MAX_QTY_EMPLOYEE", "100"))
CARD_MAX_QTY_FSE         = int(_get("CARD_MAX_QTY_FSE", "500"))

# --- Archive / audit mirror ---
ARCHIVE_EMAIL = _get("ARCHIVE_EMAIL", "")            # optional hidden BCC on every receipt (durable mail archive)
SP_SITE_ID    = _get("SP_SITE_ID", "")               # Graph site id for the order-log list
SP_LIST_ID    = _get("SP_LIST_ID", "")               # Graph list id or display name
SP_ENABLED    = bool(SP_SITE_ID and SP_LIST_ID)      # SharePoint mirror on when both set

# --- Stripe (personal-card swag checkout; wired in a later phase) ---
STRIPE_SECRET_KEY      = _get("STRIPE_SECRET_KEY", "")
STRIPE_PUBLISHABLE_KEY = _get("STRIPE_PUBLISHABLE_KEY", "")
STRIPE_WEBHOOK_SECRET  = _get("STRIPE_WEBHOOK_SECRET", "")
STRIPE_ENABLED         = bool(STRIPE_SECRET_KEY)
# Stripe's card fee. On a personal-card order the EMPLOYEE pays it (Jayce
# 2026-11-17: they pay everything associated with the purchase, MMS nothing),
# grossed up so MMS still nets the vendor's full charge after Stripe's cut.
# Stripe's standard US pricing; change these if your Stripe account differs.
STRIPE_FEE_PCT         = float(_get("STRIPE_FEE_PCT", "2.9"))
STRIPE_FEE_FIXED       = float(_get("STRIPE_FEE_FIXED", "0.30"))

# --- Printful (ALL apparel: print + embroidery) ---
PRINTFUL_API_KEY = _get("PRINTFUL_API_KEY", "")
PRINTFUL_MODE    = _get("PRINTFUL_MODE", "dry").lower()   # dry | draft | live
PRINTFUL_ENABLED = bool(PRINTFUL_API_KEY)
PRINTFUL_STORE_ID = _get("PRINTFUL_STORE_ID", "")   # account-level token needs a store id

# --- Printify (apparel, Jayce 2026-12-01 picks) ---
# dry   = no API call
# draft = create the order (proves Printify accepts it) then CANCEL it at once.
#         Printify auto-sends on-hold API orders to production after its approval
#         delay (24 h default), so a held order is NOT a safe draft.
# live  = create + send to production immediately (charged to the card on file)
PRINTIFY_API_KEY = _get("PRINTIFY_API_KEY", "").strip()
PRINTIFY_MODE    = _get("PRINTIFY_MODE", "dry").lower()
PRINTIFY_SHOP_ID = _get("PRINTIFY_SHOP_ID", "")       # blank = the account's first shop
PRINTIFY_ENABLED = bool(PRINTIFY_API_KEY)

# --- Promo/other swag vendor (emailed PO for items neither Gelato nor Printful makes) ---
VENDOR_EMAIL = _get("VENDOR_EMAIL", "")

BASE_DIR   = os.path.dirname(os.path.abspath(__file__))
FILES_DIR  = os.path.join(BASE_DIR, "files")
ASSET_DIR  = os.path.join(BASE_DIR, "assets")
OUTBOX_DIR = os.path.join(FILES_DIR, "outbox")

# --- Durable data (budgets + pending approvals) ---
# These must survive redeploys/spin-down for budgets and the approval flow to
# work over a 2-month period. On Render's free tier the app filesystem is
# EPHEMERAL, so point DATA_DIR at a mounted persistent disk (e.g. /var/data).
# Defaults to FILES_DIR so local dev is unchanged.
DATA_DIR    = _get("DATA_DIR", FILES_DIR)
PENDING_DIR = os.path.join(DATA_DIR, "pending")
# Business-card PDFs the printer downloads AFTER the order is created. They must
# outlive a restart/spin-down (so: the persistent disk), and /files serves ONLY
# the PDFs in here — never order data.
PRINT_DIR   = os.path.join(DATA_DIR, "print")
ORDERS_DIR  = os.path.join(DATA_DIR, "orders")      # vendor payload + response per order (private)
ORDER_LOG   = os.path.join(DATA_DIR, "orders.csv")  # durable audit log of every order
# Who hears about it when a vendor rejects an order (so it never fails silently).
OPS_EMAIL   = _get("OPS_EMAIL", "").strip() or NOTIFY_EMAIL   # blank = NOTIFY_EMAIL
BUDGET_STORE = _get("BUDGET_STORE", os.path.join(DATA_DIR, "budgets.json"))

# --- Work-anniversary credit (Jayce 2026-11-20) ---
# Every employee, any role, gets ANNIV_CREDIT_USD on each work anniversary to
# spend on swag: company card, no approval, no personal card. It pays for the
# ITEMS; MMS covers shipping + sales tax on top. It opens on the 1st of the
# person's ANNIVERSARY MONTH (not the exact date) and is USE IT OR LOSE IT after
# ANNIV_WINDOW_MONTHS calendar months (1 = that month only), across any number of
# orders. Hire dates come from each person's Microsoft 365 profile (employeeHireDate).
ANNIV_CREDIT_USD    = float(_get("ANNIV_CREDIT_USD", "75"))
ANNIV_WINDOW_MONTHS = int(_get("ANNIV_WINDOW_MONTHS", "1"))
ANNIV_REMINDER_DAYS = int(_get("ANNIV_REMINDER_DAYS", "7"))   # "N days left" reminder email
# The anniversary EMAILS ("happy anniversary" + the reminder) stay OFF until the site
# officially launches (after Steph's test order): set ANNIV_EMAILS=on in Render then.
# While off nothing is emailed AND nothing is marked as sent, so switching it on
# emails everyone whose anniversary month is still open. The credit works either way.
ANNIV_EMAILS        = _get("ANNIV_EMAILS", "off").strip().lower() in ("on", "1", "true", "yes")
LOCAL_TZ            = _get("LOCAL_TZ", "America/Chicago")     # what "today" means for anniversaries
DEV_HIRE_DATE       = _get("DEV_HIRE_DATE", "")               # DEV mode only: YYYY-MM-DD to try it out
ANNIV_STORE         = _get("ANNIV_STORE", os.path.join(DATA_DIR, "anniversary.json"))
HIRE_CACHE          = os.path.join(DATA_DIR, "hire_dates.json")
