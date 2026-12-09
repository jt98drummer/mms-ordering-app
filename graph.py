"""
Microsoft Graph helpers (app-only / client-credentials):
  - send_mail():        receipts + approval requests (needs application Mail.Send)
  - get_manager_email(): resolve a user's manager (needs application User.Read.All)
When Graph is unavailable, emails are written to files/outbox/ so nothing is lost.
"""
import os, json, time, datetime, base64, logging
import config

try:
    import msal, requests
except Exception:
    msal, requests = None, None

_cache = {"tok": None, "exp": 0, "err": ""}
log = logging.getLogger("graph")


def _app_token():
    if not (msal and requests and config.AUTH_ENABLED):
        _cache["err"] = "Microsoft 365 app credentials (MS_TENANT_ID / MS_CLIENT_ID / MS_CLIENT_SECRET) aren't set"
        return None
    if _cache["tok"] and _cache["exp"] > time.time() + 60:
        return _cache["tok"]
    app = msal.ConfidentialClientApplication(
        config.MS_CLIENT_ID, authority=config.MS_AUTHORITY,
        client_credential=config.MS_CLIENT_SECRET)
    res = app.acquire_token_for_client(scopes=["https://graph.microsoft.com/.default"])
    if "access_token" in res:
        _cache["tok"] = res["access_token"]
        _cache["exp"] = time.time() + int(res.get("expires_in", 3600))
        _cache["err"] = ""
        return _cache["tok"]
    _cache["err"] = "Microsoft sign-in refused the app: %s" % (
        res.get("error_description") or res.get("error") or "no reason given")[:300]
    return None


def _graph_error(r):
    """Graph's own reason for refusing a request, e.g. 'HTTP 403 ErrorAccessDenied: ...'."""
    try:
        e = r.json().get("error") or {}
        why = "%s: %s" % (e.get("code", ""), e.get("message", ""))
    except Exception:
        why = (r.text or "")[:300]
    return "HTTP %s %s" % (r.status_code, why.strip(": ")[:400].rstrip(". "))


def with_data_uris(html, images):
    """The email with its inline (cid:) pictures written into the HTML itself, so a
    saved copy or a browser preview shows them. (Sent emails keep cid: attachments:
    Outlook won't show data: pictures.)"""
    for im in images or []:
        html = html.replace("cid:" + im["cid"], "data:%s;base64,%s"
                            % (im["type"], base64.b64encode(im["bytes"]).decode("ascii")))
    return html


def _save_outbox(subject, html, to, cc=None, images=None):
    os.makedirs(config.OUTBOX_DIR, exist_ok=True)
    fn = os.path.join(config.OUTBOX_DIR,
                      "%s-%04d.html" % (datetime.datetime.now().strftime("%Y%m%d-%H%M%S"),
                                        abs(hash(subject)) % 10000))
    with open(fn, "w", encoding="utf-8") as f:
        f.write("<!-- TO: %s | CC: %s -->\n<!-- SUBJECT: %s -->\n%s"
                % (", ".join(to), ", ".join(cc or []), subject, with_data_uris(html, images)))
    return fn


def redirect(subject, html, to, cc, bcc):
    """MAIL_REDIRECT_TO (testing): send ONLY to that address, and say at the top of
    the email who it would have gone to. Returns (subject, html, to, cc, bcc)."""
    target = config.MAIL_REDIRECT_TO
    if not target:
        return subject, html, to, cc, bcc
    who = "".join("<div><b>%s:</b> %s</div>" % (k, ", ".join(v).replace("<", "&lt;"))
                  for k, v in (("To", to), ("CC", cc), ("BCC", bcc)) if v) or "<div>(no one)</div>"
    box = ('<div style="font-family:Arial,sans-serif;max-width:640px;background:#fff8db;border:1px solid #e8cf6a;'
           'color:#5c4a00;padding:10px 14px;border-radius:8px;margin-bottom:16px;font-size:13px">'
           '<b>TEST COPY.</b> Email test mode is on (MAIL_REDIRECT_TO), so this came only to %s. '
           'Normally it would have gone to:%s</div>' % (target, who))
    return "[TEST] " + subject, box + html, [target], [], []


def send_mail(subject, html, to, cc=None, bcc=None, sender=None, images=None):
    """Returns (sent: bool, detail). Falls back to outbox file when Graph unavailable.
    When not sent, detail says WHY (Graph's own error when it refused) and where the
    copy was saved — it used to be only the saved file's path, which hid the reason.
    images: the email's inline pictures, [{"cid", "name", "type", "bytes"}] (see
    mail_design.Mail), referenced in the HTML as src="cid:<cid>"."""
    to = [t for t in (to or []) if t]
    cc = [c for c in (cc or []) if c]
    bcc = [b for b in (bcc or []) if b]
    subject, html, to, cc, bcc = redirect(subject, html, to, cc, bcc)
    sender = sender or config.MAIL_SENDER

    def not_sent(why, saved_subject=subject):
        path = _save_outbox(saved_subject, html, to, cc, images)
        log.warning("email not sent (%s): %s", subject[:120], why)
        return False, "%s. A copy was saved to %s" % (why, path)

    if config.MAIL_MODE not in ("auto", "send"):
        return not_sent("MAIL_MODE is '%s', so email is switched off" % config.MAIL_MODE)
    tok = _app_token()
    if not tok:
        return not_sent(_cache["err"] or "couldn't get a Microsoft Graph token")
    payload = {"message": {
        "subject": subject,
        "body": {"contentType": "HTML", "content": html},
        "toRecipients": [{"emailAddress": {"address": a}} for a in to],
        "ccRecipients": [{"emailAddress": {"address": a}} for a in cc],
        "bccRecipients": [{"emailAddress": {"address": a}} for a in bcc],
    }, "saveToSentItems": True}
    if images:
        payload["message"]["attachments"] = [{
            "@odata.type": "#microsoft.graph.fileAttachment", "name": im["name"],
            "contentType": im["type"], "contentBytes": base64.b64encode(im["bytes"]).decode("ascii"),
            "isInline": True, "contentId": im["cid"]} for im in images]
    try:
        r = requests.post("%s/users/%s/sendMail" % (config.GRAPH_BASE, sender),
                          headers={"Authorization": "Bearer " + tok,
                                   "Content-Type": "application/json"},
                          data=json.dumps(payload), timeout=30)
        if r.status_code in (200, 202):
            return True, "sent"
        return not_sent("Microsoft Graph refused it from %s (%s)" % (sender, _graph_error(r)),
                        "%s [graph %s]" % (subject, r.status_code))
    except Exception as e:
        return not_sent("couldn't reach Microsoft Graph (%s)" % e, "%s [err]" % subject)


def get_manager_email(user):
    tok = _app_token()
    if not (tok and user):
        return ""
    try:
        r = requests.get("%s/users/%s/manager" % (config.GRAPH_BASE, user),
                         headers={"Authorization": "Bearer " + tok}, timeout=20)
        if r.status_code == 200:
            d = r.json()
            return d.get("mail") or d.get("userPrincipalName") or ""
    except Exception:
        pass
    return ""


def user_hire_date(email):
    """(asked, hire) for ONE user, from their Microsoft 365 profile's
    employeeHireDate (needs application User.Read.All; the property is only
    returned when $select'ed). asked=False means Graph couldn't be reached —
    which is NOT the same as "this person has no hire date"."""
    tok = _app_token()
    if not (tok and email and requests):
        return False, None
    h = {"Authorization": "Bearer " + tok}
    try:
        r = requests.get("%s/users/%s" % (config.GRAPH_BASE, email),
                         params={"$select": "employeeHireDate"}, headers=h, timeout=20)
        if r.status_code == 404:                  # email isn't the sign-in name: match the mailbox
            r = requests.get("%s/users" % config.GRAPH_BASE, headers=h, timeout=20,
                             params={"$filter": "mail eq '%s'" % email.replace("'", "''"),
                                     "$select": "employeeHireDate"})
            if r.status_code == 200:
                v = r.json().get("value") or []
                return True, (v[0].get("employeeHireDate") if v else None)
        if r.status_code == 200:
            return True, r.json().get("employeeHireDate")
    except Exception:
        pass
    return False, None


def list_users_hire_dates():
    """(ok, [{email, name, hire}]) for every enabled MEMBER account that has a
    mailbox — the daily anniversary sweep's view of the company."""
    tok = _app_token()
    if not (tok and requests):
        return False, []
    url = "%s/users" % config.GRAPH_BASE
    params = {"$select": "displayName,mail,employeeHireDate,accountEnabled,userType", "$top": "999"}
    out = []
    try:
        while url:
            r = requests.get(url, params=params, headers={"Authorization": "Bearer " + tok}, timeout=30)
            if r.status_code != 200:
                return False, out
            d = r.json()
            for u in d.get("value", []):
                if u.get("accountEnabled") is False or (u.get("userType") or "Member") != "Member":
                    continue
                em = (u.get("mail") or "").strip().lower()
                if em:
                    out.append({"email": em, "name": u.get("displayName") or em,
                                "hire": u.get("employeeHireDate")})
            url, params = d.get("@odata.nextLink"), None      # nextLink carries the query
        return True, out
    except Exception:
        return False, out


def diag():
    """Diagnostic: verify app-only credentials (client secret) + sender mailbox.
    Returns booleans / HTTP status only - never a token or secret."""
    d = {"app_token_ok": False, "sender": config.MAIL_SENDER, "sender_status": None}
    tok = _app_token()
    d["app_token_ok"] = bool(tok)
    if tok and requests:
        try:
            r = requests.get("%s/users/%s" % (config.GRAPH_BASE, config.MAIL_SENDER),
                             headers={"Authorization": "Bearer " + tok}, timeout=20)
            d["sender_status"] = r.status_code
        except Exception as e:
            d["sender_status"] = "err: %s" % e
    return d


def log_to_sharepoint(order):
    """Mirror an order to a SharePoint list (durable audit log). No-op unless SP_ENABLED."""
    if not (config.SP_ENABLED and requests):
        return False, "sp-disabled"
    tok = _app_token()
    if not tok:
        return False, "no-token"
    fields = {
        "Title": order.get("oid", ""), "Store": order.get("store", ""),
        "Orderer": order.get("orderer", ""), "Email": order.get("orderer_email", ""),
        "Role": order.get("role", ""), "Payment": order.get("payment", ""),
        "Qty": order.get("qty", 0), "Amount": str(order.get("total", "")),
        "Purpose": order.get("purpose", ""), "ForWhom": order.get("recipient_ctx", ""),
        "Justification": order.get("justification", ""), "Status": order.get("status", ""),
        "Approver": order.get("approver", ""),
    }
    try:
        r = requests.post(
            "%s/sites/%s/lists/%s/items" % (config.GRAPH_BASE, config.SP_SITE_ID, config.SP_LIST_ID),
            headers={"Authorization": "Bearer " + tok, "Content-Type": "application/json"},
            data=json.dumps({"fields": fields}), timeout=25)
        return (r.status_code in (200, 201)), ("sp %s" % r.status_code)
    except Exception as e:
        return False, "sp-err: %s" % e
