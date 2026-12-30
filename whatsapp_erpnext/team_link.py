# Team WhatsApp, live (30 Dec 2026): a party's chats read from the Team WhatsApp product at the moment the form is open.
# Nothing from the product is kept in ERPNext: no rows, no comments, no cached message text, no message text in a log.
# Trust needs no shared key: we send a random nonce to the product, the product asks `confirm` on our own address whether
# that nonce is ours, and only then gives a short-lived token. The token lives in frappe.cache and nowhere else.
# The product decides from its own employee tree what the user may see. ERPNext checks read permission on the record
# first, and always names the signed-in user itself, never a user taken from the request.
# On / off and the product address: WhatsApp Settings. Off, or before the new fields are migrated: everything is as before.
# With "Claude uses Team WhatsApp" on as well, the methods Claude calls (team_assistant.py) are answered by the product too.

import hashlib
import hmac
import re
import secrets
from urllib.parse import urlsplit

import frappe
import requests
from frappe.rate_limiter import rate_limit
from frappe.utils import cint, get_url, strip_html

PARTY_DOCTYPES = ("Customer", "Lead", "Supplier", "Job Applicant")
SETTINGS = "WhatsApp Settings"
TIMEOUT = 8
SEND_TIMEOUT = 45  # a send waits for WhatsApp itself, the same time as on the old way
PAGE = 50
NONCE_SECONDS = 60
PAUSE_SECONDS = 30  # after the product did not answer, forms do not wait for it again for this long
UNAVAILABLE = "Team WhatsApp is not answering right now. Please try again in a minute."
NOT_ON = "Chats from Team WhatsApp are not switched on."
NOT_REACHABLE = "Team WhatsApp is not reachable, try again in a minute."
NOT_SENT = "Team WhatsApp is not reachable. The message was not sent, try again in a minute."
MAYBE_SENT = "Team WhatsApp did not confirm the message. It may have been sent, so do not send it again before checking the chat in a minute."
NOT_ACCEPTED = ("Team WhatsApp did not accept this ERPNext. Claude through ERPNext may be switched off there, or this ERPNext is not "
				"connected there. Please ask the company owner, or try again in a minute.")
CLAUDE_OFF = "Claude through ERPNext is switched off in Team WhatsApp."
UNKNOWN_USER = "Team WhatsApp does not know this user, or the user has no right to this."
SIGN_IN = "Please sign in to use WhatsApp."
SEND_TOOLS = ("send_message", "send_new_chat")
UTC_TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d{1,6})?Z")
MESSAGE_TEXT = ("id", "at", "direction", "text", "type", "member", "sender", "chat")


class Unavailable(Exception):
	"""The product gave no usable answer. The text is only for our own log: no token, no user, no record name.
	down: the product itself has a problem, so the other forms need not try either for a moment.
	asked: the question itself had left when it went wrong (not only the hello before it), so it may have been carried out."""

	asked = False
	refused = False  # the hello got a no: both switches are off there, this address is not known there, or too many hellos

	def __init__(self, text, down=True):
		super().__init__(text)
		self.down = down


# ------------------------------------------------------------------ settings
def clean_address(value):
	"""'https://host' of the product, or '' when it is not a plain https address."""
	try:
		u = urlsplit((value or "").strip().rstrip("/"))
		port = u.port
	except ValueError:
		return ""
	if u.scheme != "https" or not u.hostname or u.username or u.password or u.path or u.query or u.fragment:
		return ""
	return f"https://{u.hostname}{f':{port}' if port else ''}"


def product_address():
	"""The product address when the switch is on, else ''."""
	settings = frappe.get_cached_doc(SETTINGS)
	return clean_address(settings.get("team_whatsapp_url")) if cint(settings.get("show_team_whatsapp_chats")) else ""


def claude_uses_product():
	"""Both switches are on and the address is set."""
	return bool(cint(frappe.get_cached_doc(SETTINGS).get("claude_uses_team_whatsapp")) and product_address())


def is_live(doctype):
	return doctype in PARTY_DOCTYPES and bool(product_address())


# ------------------------------------------------------------------ trust
def _hash(value):
	return hashlib.sha256(value.encode()).hexdigest()


def _nonce_key(hashed):
	return f"team_link_nonce:{hashed}"


@frappe.whitelist(allow_guest=True, methods=["GET"])
@rate_limit(limit=30, seconds=60)
def confirm(nonce=None):
	"""The product asks: did you just send me this nonce? Yes once, within a minute, and nothing else is told."""
	ok = _use_nonce(nonce)
	frappe.local.response["ok"] = ok  # {"ok": ...} at the top of the answer too, beside Frappe's own "message"
	return {"ok": ok}


def _use_nonce(nonce):
	if not isinstance(nonce, str) or not 43 <= len(nonce) <= 200:
		return False
	hashed = _hash(nonce)
	waiting = frappe.cache.get_value(_nonce_key(hashed), expires=True)
	if not isinstance(waiting, str) or not hmac.compare_digest(waiting, hashed):
		return False
	# the delete count decides, so of two calls at the same moment only one gets a yes
	return frappe.cache.delete(frappe.cache.make_key(_nonce_key(hashed))) == 1


def _token_key(base):
	return f"team_link_token:{_hash(base)[:24]}"  # per address, so a token never goes to another host


def _hello(base):
	"""A new token from the product."""
	nonce = secrets.token_urlsafe(32)
	key = _nonce_key(_hash(nonce))
	frappe.cache.set_value(key, _hash(nonce), expires_in_sec=NONCE_SECONDS)
	try:
		status, data = _request("POST", f"{base}/api/erplink/hello", json={"erp_url": get_url(), "nonce": nonce})
	finally:
		frappe.cache.delete_value(key)
	token = data.get("token")
	if status != 200 or not isinstance(token, str) or not token.startswith("twl_"):
		e = Unavailable(f"hello answered {status}")
		e.refused = status == 404
		raise e
	frappe.cache.set_value(_token_key(base), token, expires_in_sec=max(cint(data.get("expires_in")) - 120, 30))
	return token


# ------------------------------------------------------------------ client
def _request(method, url, timeout=TIMEOUT, **kwargs):
	"""(status, answer as a dict). A redirect is not followed: it would carry the token to another address."""
	try:
		r = requests.request(method, url, timeout=timeout, allow_redirects=False, **kwargs)
	except requests.RequestException as e:
		raise Unavailable(type(e).__name__) from None
	try:
		data = r.json()
	except ValueError:
		data = None
	return r.status_code, data if isinstance(data, dict) else {}


def _post(base, path, body, timeout=TIMEOUT):
	"""(status, answer) of a POST with a JSON body, so the user and the record name are in no address and no access log.
	Only a 401 is tried again, once, with a new token: the product did nothing with that question."""
	url, key = f"{base}/api/erplink/{path}", _token_key(base)
	token = frappe.cache.get_value(key, expires=True)
	for last_try in (False, True):
		token = token or _hello(base)
		try:
			status, data = _request("POST", url, timeout, json=body, headers={"Authorization": f"Bearer {token}"})
		except Unavailable as e:
			e.asked = True
			raise
		if status != 401 or last_try:
			break
		frappe.cache.delete_value(key)
		token = None
	return status, data


def _read(base, path, body):
	status, data = _post(base, path, body)
	if status != 200 or not isinstance(data.get("linked"), bool):
		raise Unavailable(f"{path} answered {status}", down=status == 401 or status >= 500)
	return data


def _pause_key(base):
	return f"team_link_pause:{_hash(base)[:24]}"


def _went_wrong(base, e):
	"""Pause when the product is down, and one line in our log."""
	if e.down:
		frappe.cache.set_value(_pause_key(base), "refused" if e.refused else 1, expires_in_sec=PAUSE_SECONDS)
	frappe.logger("team_link").warning(f"Team WhatsApp: {e}")


def _ask(path, doctype, name, **params):
	"""The product's answer for the signed-in user, or {"available": False, "message": ...}. Never raises for the product."""
	if doctype not in PARTY_DOCTYPES:
		frappe.throw("WhatsApp chats are not shown for this document type.")
	if not name or not frappe.has_permission(doctype, "read", str(name)):
		frappe.throw("Not permitted", frappe.PermissionError)
	base = product_address()
	if not base:
		return {"available": False, "message": NOT_ON}
	if frappe.cache.get_value(_pause_key(base), expires=True):
		return {"available": False, "message": UNAVAILABLE}
	try:
		data = _read(base, path, {"doctype": doctype, "name": str(name), "user": frappe.session.user, **params})
	except Unavailable as e:
		_went_wrong(base, e)
		return {"available": False, "message": UNAVAILABLE}
	return {**data, "available": True, "base": base}


@frappe.whitelist(methods=["GET"])
def party_thread(doctype, name, before=None, before_id=None):
	"""One page of the party's messages, oldest first. `before`, `before_id`: UTC time and id of the oldest message on screen."""
	if before and not (isinstance(before, str) and UTC_TIME.fullmatch(before)):
		frappe.throw("Wrong time.")
	if before_id and not (before and isinstance(before_id, str) and len(before_id) <= 200):
		frappe.throw("Wrong message.")
	page = {k: v for k, v in (("before", before), ("before_id", before_id)) if v}
	data = _ask("thread", doctype, name, limit=PAGE, **page)
	if not data["available"]:
		return data
	if not data["linked"]:
		return {"available": True, "linked": False}
	link = data.get("open_url")
	rows = data.get("messages")
	return {
		"available": True, "linked": True, "party": data.get("party"), "count": cint(data.get("count")),
		"more": data.get("more") is True,
		"open_url": link if isinstance(link, str) and link.startswith(data["base"] + "/") else "",
		"messages": [
			{**{k: str(m.get(k) or "") for k in MESSAGE_TEXT}, "group": m.get("group") is True, "has_file": m.get("has_file") is True}
			for m in (rows if isinstance(rows, list) else []) if isinstance(m, dict)
		],
	}


@frappe.whitelist(methods=["GET"])
def party_summary(doctype, name):
	"""How many messages, when the last one was, and whether the party waits for a reply."""
	data = _ask("summary", doctype, name)
	if not data["available"]:
		return data
	if not data["linked"]:
		return {"available": True, "linked": False}
	return {"available": True, "linked": True, "count": cint(data.get("count")), "last_at": data.get("last_at"),
			"waiting": data.get("waiting") is True}


# ------------------------------------------------------------------ Claude
def _no_answer(sends, refused):
	"""What Claude is told when the question never got to a tool."""
	if refused:
		return NOT_ACCEPTED + (" The message was not sent." if sends else "")
	return NOT_SENT if sends else NOT_REACHABLE


def assistant(tool, **args):
	"""The product's answer to one of Claude's questions, as it is, for the signed-in user. Not whitelisted: only the
	methods in team_assistant.py call it. An argument that is None or empty is left out. Every problem is a short
	message that Claude can show. A send that may have gone out is never tried again, the message says so."""
	if not frappe.session.user or frappe.session.user == "Guest":
		frappe.throw(SIGN_IN, frappe.PermissionError)
	base, sends = product_address(), tool in SEND_TOOLS
	if not base:
		frappe.throw(NOT_ON)
	if pause := frappe.cache.get_value(_pause_key(base), expires=True):
		frappe.throw(_no_answer(sends, pause == "refused"))
	body = {"user": frappe.session.user, "args": {k: v for k, v in args.items() if v not in (None, "")}}
	try:
		status, data = _post(base, f"assistant/{tool}", body, SEND_TIMEOUT if sends else TIMEOUT)
		if status == 200 and data:
			return data
		if status in (200, 401) or not 400 <= status < 500:
			# a 5xx with the product's own words (WhatsApp did not answer it) does not mean that the product is down
			e = Unavailable(f"assistant/{tool} answered {status}", down=status == 401 or (status >= 500 and not data.get("error")))
			e.asked = status != 401
			raise e
	except Unavailable as e:
		_went_wrong(base, e)
		frappe.throw(MAYBE_SENT if sends and e.asked else _no_answer(sends, e.refused))
	if status == 404:
		frappe.throw(CLAUDE_OFF)
	# a refusal in the product's own words, like "More than one account matches", so Claude knows what to ask
	said = data.get("error")
	said = strip_html(said).strip()[:1000] if isinstance(said, str) else ""
	if status == 403:
		frappe.throw(said or UNKNOWN_USER, frappe.PermissionError)
	frappe.throw(said or f"Team WhatsApp did not accept this ({status}).")


# ------------------------------------------------------------------ timeline
def timeline_card():
	"""An empty card on top of the timeline. public/js/team_whatsapp_live.js fills it, so opening a form never waits."""
	return [{"icon": "message-1", "is_card": True, "creation": frappe.utils.now_datetime(),
			 "content": '<div class="team-wa team-wa-live text-muted">Loading WhatsApp chats...</div>'}]
