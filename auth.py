"""
Microsoft 365 (Entra) sign-in via MSAL, delegated auth-code flow.
When Entra creds are absent (config.AUTH_ENABLED False) the app runs in DEV mode:
a synthetic user whose role can be switched with /setrole/<role> for previewing.
"""
import functools
from flask import session, redirect, request, url_for
import config

try:
    import msal
except Exception:
    msal = None


def _initials(name):
    parts = [p for p in (name or "").split() if p]
    if not parts:
        return "U"
    return (parts[0][:1] + (parts[-1][:1] if len(parts) > 1 else "")).upper()


def _cca():
    if not (msal and config.AUTH_ENABLED):
        return None
    return msal.ConfidentialClientApplication(
        config.MS_CLIENT_ID, authority=config.MS_AUTHORITY,
        client_credential=config.MS_CLIENT_SECRET)


def _redirect_uri():
    return config.PUBLIC_BASE_URL + config.MS_REDIRECT_PATH


def role_from_claims(claims):
    for r in (claims.get("roles") or []):
        if r in config.ROLE_CLAIM_MAP:
            return config.ROLE_CLAIM_MAP[r]
    return config.DEFAULT_ROLE


_ROLES = (config.ROLE_MANAGER, config.ROLE_FSE, config.ROLE_EMPLOYEE)


def _apply_preview(u):
    """If this signed-in user is allowlisted, let a session role-override drive
    the effective role (a private toggle to verify the non-FSE safety net).
    Gated on the REAL email, never on the (overridable) role. Returns a copy."""
    u = dict(u)
    u["can_preview"] = (u.get("email", "").strip().lower() in config.ROLE_PREVIEW_EMAILS)
    # Hidden until switched on (Jayce, 2026-12-14: "treat this as any other employee once
    # it's set up ... but I obv need to retain admin access"): /admin/tools turns them on.
    u["admin_tools"] = u["can_preview"] and bool(session.get("admin_tools"))
    ov = (session.get("role_override") or "").lower()
    if u["admin_tools"] and ov in _ROLES:
        u["real_role"] = u.get("role")
        u["role"] = ov
        u["previewing"] = (ov != u["real_role"])
    act = session.get("act_as")
    if u["admin_tools"] and isinstance(act, dict) and act.get("email"):
        # Acting as another person to test the store in their name (app.actas):
        # their name, email and Microsoft 365 manager, and ALWAYS the Employee rules.
        # can_preview stays True because it came from the REAL email above.
        nm = act.get("name") or act["email"]
        u.update({"acted_by": u.get("email", ""), "acted_by_name": u.get("name", ""),
                  "real_role": u.get("real_role") or u.get("role"),
                  "name": nm, "email": act["email"], "initials": _initials(nm),
                  "manager_email": act.get("manager_email") or "",
                  "role": config.ROLE_EMPLOYEE, "acting_as": True, "previewing": False})
    return u


def current_user():
    u = session.get("user")
    if u:
        return _apply_preview(u)
    if not config.AUTH_ENABLED:                       # DEV fallback
        role = (session.get("dev_role") or config.DEV_ROLE).lower()
        if role not in _ROLES:
            role = config.DEFAULT_ROLE
        return {"name": "Demo User", "email": config.NOTIFY_EMAIL, "initials": "DU",
                "role": role, "manager_email": config.NOTIFY_EMAIL, "dev": True,
                "can_preview": True, "admin_tools": True, "real_role": config.DEV_ROLE}
    return None


def safe_next(url):
    """Only a path on THIS site may be returned to after sign-in (never another site)."""
    url = url or "/"
    if not url.startswith("/") or url.startswith("//") or "\\" in url:
        return "/"
    return url


def login_required(f):
    @functools.wraps(f)
    def wrap(*a, **k):
        if current_user():
            return f(*a, **k)
        # keep the query string: an email's Approve button is /approvals?order=...
        return redirect(url_for("login", next=request.full_path.rstrip("?")))
    return wrap


def login():
    if not config.AUTH_ENABLED:
        return redirect(safe_next(request.args.get("next")))
    flow = _cca().initiate_auth_code_flow(config.MS_SCOPES, redirect_uri=_redirect_uri())
    session["flow"] = flow
    session["next"] = safe_next(request.args.get("next"))
    return redirect(flow["auth_uri"])


def callback():
    if not config.AUTH_ENABLED:
        return redirect("/")
    try:
        result = _cca().acquire_token_by_auth_code_flow(session.get("flow", {}), request.args)
    except Exception as e:
        return "Sign-in error: %s" % e, 400
    if "error" in result:
        return "Sign-in failed: %s" % result.get("error_description", result["error"]), 400
    claims = result.get("id_token_claims", {})
    email = claims.get("preferred_username") or claims.get("email") or ""
    name = claims.get("name") or email or "MMS User"
    user = {"name": name, "email": email, "initials": _initials(name),
            "role": role_from_claims(claims), "manager_email": "", "oid": claims.get("oid", "")}
    try:
        import graph
        mgr = graph.get_manager_email(email or claims.get("oid"))
        if mgr:
            user["manager_email"] = mgr
    except Exception:
        pass
    session["user"] = user
    return redirect(safe_next(session.pop("next", "/")))


def logout():
    session.clear()
    if config.AUTH_ENABLED:
        return redirect(config.MS_AUTHORITY +
                        "/oauth2/v2.0/logout?post_logout_redirect_uri=" + config.PUBLIC_BASE_URL)
    return redirect("/")
