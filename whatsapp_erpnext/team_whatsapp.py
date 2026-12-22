# Team WhatsApp -> ERP (22 Dec 2026).
# Business chats from members' company WhatsApp numbers (wateam.finbyz.tech gateway) are stored as WhatsApp Message
# rows with source = "Team WhatsApp". Only 1:1 chats whose number belongs to a Contact of a Customer / Lead /
# Supplier / Prospect ... are sent; personal, colleague and group chats never leave the member's own store.
# Privacy: a Team WhatsApp row is visible only to the member it came from and to people above that member in the
# Reports-To chain (Administrator sees all). It never becomes a Comment (Comments are visible to every reader of the
# Customer); it shows on timelines through additional_timeline_content with the same rule.

import base64
import json
import mimetypes
import re

import frappe
from frappe.utils import cint, escape_html, get_datetime, getdate

SOURCE = "Team WhatsApp"
SYNC_ROLE = "Team WhatsApp Sync"
MAX_MEDIA = 2 * 1024 * 1024
LINK_ORDER = ("Customer", "Lead", "Supplier", "Prospect", "Opportunity", "Sales Partner")
TIMELINE_DOCTYPES = ("Customer", "Lead", "Supplier", "Prospect", "Contact")
MEDIA_TYPES = {"image": "image", "sticker": "image", "video": "video", "audio": "audio", "ptt": "audio",
               "document": "document"}
CACHE_KEY = "team_whatsapp_number_index"

CUSTOM_FIELDS = {
	"WhatsApp Message": [
		{"fieldname": "source", "label": "Source", "fieldtype": "Select", "options": "\nTeam WhatsApp",
		 "insert_after": "type", "read_only": 1, "in_standard_filter": 1},
		{"fieldname": "wa_employee", "label": "Team Member", "fieldtype": "Link", "options": "Employee",
		 "insert_after": "source", "read_only": 1, "in_standard_filter": 1, "depends_on": "eval:doc.wa_employee"},
		{"fieldname": "wa_employee_name", "label": "Team Member Name", "fieldtype": "Data",
		 "fetch_from": "wa_employee.employee_name", "insert_after": "wa_employee", "read_only": 1,
		 "in_list_view": 1, "depends_on": "eval:doc.wa_employee"},
		{"fieldname": "chat_jid", "label": "Chat", "fieldtype": "Data", "insert_after": "conversation_id",
		 "read_only": 1, "hidden": 1},
		{"fieldname": "media_preview", "label": "Media", "fieldtype": "HTML", "insert_after": "attach"},
	]
}


def setup():
	"""One-time setup (idempotent): fields, sync role, Employee read permission, message_id index."""
	from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
	from frappe.permissions import add_permission, update_permission_property

	create_custom_fields(CUSTOM_FIELDS, update=True)
	if not frappe.db.exists("Role", SYNC_ROLE):
		frappe.get_doc({"doctype": "Role", "role_name": SYNC_ROLE, "desk_access": 0}).insert(ignore_permissions=True)
	# Employees read their own (and their reportees') Team WhatsApp rows; the permission hooks narrow it.
	if not frappe.db.exists("Custom DocPerm", {"parent": "WhatsApp Message", "role": "Employee", "permlevel": 0}):
		add_permission("WhatsApp Message", "Employee", 0)
	update_permission_property("WhatsApp Message", "Employee", 0, "read", 1)
	frappe.db.add_index("WhatsApp Message", ["message_id"])
	frappe.clear_cache(doctype="WhatsApp Message")


# ------------------------------------------------------------------ numbers and people
def last10(number):
	d = re.sub(r"\D", "", number or "")
	return d[-10:] if len(d) >= 10 else ""


def _number_index():
	"""last 10 digits -> {contact, link_doctype, link_name} for business contacts; employees' numbers excluded."""
	idx = frappe.cache.get_value(CACHE_KEY)
	if idx is not None:
		return idx
	rows = frappe.db.sql(
		"""select c.name contact, cp.phone, dl.link_doctype, dl.link_name, c.modified
		from `tabContact` c
		join `tabContact Phone` cp on cp.parent = c.name and cp.parenttype = 'Contact'
		join `tabDynamic Link` dl on dl.parent = c.name and dl.parenttype = 'Contact'
		where dl.link_doctype in %(dts)s""",
		{"dts": LINK_ORDER}, as_dict=True)
	rows.sort(key=lambda r: (LINK_ORDER.index(r.link_doctype), -get_datetime(r.modified).timestamp()))
	staff = {last10(n) for (n,) in frappe.db.sql(
		"select cell_number from tabEmployee where status = 'Active' and ifnull(cell_number, '') != ''")}
	idx = {}
	for r in rows:
		k = last10(r.phone)
		if k and k not in staff and k not in idx:
			idx[k] = {"contact": r.contact, "link_doctype": r.link_doctype, "link_name": r.link_name}
	frappe.cache.set_value(CACHE_KEY, idx, expires_in_sec=600)
	return idx


def chain_employees(user=None):
	"""The user's Employee plus everyone below them in Reports-To; None = everything (Administrator)."""
	user = user or frappe.session.user
	if user == "Administrator":
		return None
	key = f"team_whatsapp_chain:{user}"
	cached = frappe.cache.get_value(key)
	if cached is not None:
		return set(cached)
	me = frappe.db.get_value("Employee", {"user_id": user}, "name")
	seen = set()
	if me:
		seen, frontier = {me}, [me]
		while frontier:
			nxt = frappe.get_all("Employee", filters={"reports_to": ["in", frontier]}, pluck="name")
			frontier = [e for e in nxt if e not in seen]
			seen.update(frontier)
	frappe.cache.set_value(key, sorted(seen), expires_in_sec=600)
	return seen


def _sees_official(user):
	return bool({"System Manager", "WhatsApp Manager"} & set(frappe.get_roles(user)))


# ------------------------------------------------------------------ permission hooks
def permission_query_conditions(user=None):
	user = user or frappe.session.user
	emps = chain_employees(user)
	if emps is None:
		return ""
	t = "`tabWhatsApp Message`"
	team = (f"({t}.source = 'Team WhatsApp' and {t}.wa_employee in ({', '.join(frappe.db.escape(e) for e in sorted(emps))}))"
			if emps else "1=0")
	if _sees_official(user):
		return f"(ifnull({t}.source, '') != 'Team WhatsApp' or {team})"
	return team


def has_permission(doc, ptype=None, user=None, debug=False):
	user = user or frappe.session.user
	if user == "Administrator":
		return True
	if doc.get("source") != SOURCE:
		return None if _sees_official(user) else False
	if ptype not in (None, "read", "select", "print", "email", "export", "report"):
		return False  # team rows are a read-only record
	emps = chain_employees(user)
	return bool(emps and doc.get("wa_employee") in emps)


# ------------------------------------------------------------------ API for the gateway
def _require_sync_role():
	if SYNC_ROLE not in frappe.get_roles():
		frappe.throw("Not permitted", frappe.PermissionError)


@frappe.whitelist(methods=["POST"])
def match_numbers(numbers):
	"""Which of these chat numbers belong to business contacts. Returns the matched ones as given."""
	_require_sync_role()
	numbers = json.loads(numbers) if isinstance(numbers, str) else numbers
	idx = _number_index()
	return [n for n in (numbers or [])[:5000] if last10(n) in idx]


@frappe.whitelist(methods=["POST"])
def ingest(member_email, own_number, messages):
	"""Store a batch of business messages for one member. Idempotent on (message_id, member)."""
	_require_sync_role()
	messages = json.loads(messages) if isinstance(messages, str) else messages
	emp = frappe.db.get_value("Employee", {"user_id": member_email, "status": "Active"}, ["name", "employee_name"],
							  as_dict=True)
	if not emp:
		frappe.throw(f"No active Employee for {member_email}")
	idx = _number_index()
	stored = skipped = 0
	for m in (messages or [])[:200]:
		peer = m.get("peer") or ""
		link = idx.get(last10(peer))
		mid = (m.get("message_id") or "")[:140]
		if not link or not mid or frappe.db.exists("WhatsApp Message", {"message_id": mid, "wa_employee": emp.name}):
			skipped += 1
			continue
		_insert(emp, own_number, peer, link, m, mid)
		stored += 1
	frappe.db.commit()
	return {"stored": stored, "skipped": skipped}


def _insert(emp, own_number, peer, link, m, mid):
	from_me = cint(m.get("from_me"))
	ts = _local(m.get("timestamp"))
	text = m.get("text") or ""
	kind = MEDIA_TYPES.get((m.get("media_type") or "").lower())
	doc = frappe.get_doc({
		"doctype": "WhatsApp Message",
		"source": SOURCE,
		"wa_employee": emp.name,
		"wa_employee_name": emp.employee_name,
		"type": "Outgoing" if from_me else "Incoming",
		"message_type": "Manual",
		"status": "Sent" if from_me else "Received",
		"from": own_number if from_me else peer,
		"to": peer if from_me else own_number,
		"message_id": mid,
		"chat_jid": m.get("chat_jid") or "",
		"content_type": kind or "text",
		"message": escape_html(text).replace("\n", "<br>") if text else "",
		"message_datetime": ts,
		"date": getdate(ts),
		"contact": link["contact"],
		"link_to": link["link_doctype"],
		"link_name": link["link_name"],
		"comment": None,
		"label": "Team WhatsApp",
	})
	doc.flags.ignore_permissions = True
	doc.flags.ignore_mandatory = True
	doc.insert()
	data = m.get("data_b64")
	if kind and data:
		content = base64.b64decode(data)
		if len(content) <= MAX_MEDIA:
			name = _filename(m.get("filename"), kind, mid)
			f = frappe.get_doc({"doctype": "File", "file_name": name, "is_private": 1, "content": content,
								"attached_to_doctype": "WhatsApp Message", "attached_to_name": doc.name,
								"attached_to_field": "attach"})
			f.flags.ignore_permissions = True
			f.insert()
			doc.db_set("attach", f.file_url, update_modified=False)


def _local(value):
	"""RFC3339 with any offset -> naive datetime in the site's timezone."""
	from datetime import datetime, timezone
	from zoneinfo import ZoneInfo

	from frappe.utils import get_system_timezone

	d = datetime.fromisoformat((value or "").replace("Z", "+00:00"))
	if d.tzinfo is None:
		d = d.replace(tzinfo=timezone.utc)
	return d.astimezone(ZoneInfo(get_system_timezone())).replace(tzinfo=None)


def _filename(name, kind, mid):
	name = re.sub(r"[^\w.\- ]", "_", (name or "").strip())[:120]
	if name and "." in name:
		return name
	ext = {"image": ".jpg", "video": ".mp4", "audio": ".ogg"}.get(kind, ".bin")
	return f"whatsapp-{re.sub(r'[^A-Za-z0-9]', '', mid)[:24]}{ext}"


# ------------------------------------------------------------------ display
def media_html(url, kind, name=""):
	if not url:
		return ""
	u = escape_html(url)
	if kind == "image":
		return (f'<a href="{u}" target="_blank" rel="noopener"><img src="{u}" loading="lazy" '
				'style="max-width:220px;max-height:220px;border-radius:8px;display:block;margin:4px 0"></a>')
	if kind == "video":
		return f'<video src="{u}" controls preload="none" style="max-width:280px;border-radius:8px;display:block;margin:4px 0"></video>'
	if kind == "audio":
		return f'<audio src="{u}" controls preload="none" style="display:block;margin:4px 0;max-width:280px"></audio>'
	label = escape_html(name or url.rsplit("/", 1)[-1])
	return f'<a href="{u}" target="_blank" rel="noopener">&#128196; {label}</a>'


@frappe.whitelist()
def preview(name):
	"""Media preview HTML for the WhatsApp Message form (permission checked)."""
	doc = frappe.get_doc("WhatsApp Message", name)
	doc.check_permission("read")
	return media_html(doc.attach, doc.content_type, (doc.attach or "").rsplit("/", 1)[-1])


def timeline(doctype, docname):
	"""additional_timeline_content: one card per team member per day, only rows the viewer may see."""
	emps = chain_employees()
	if emps is not None and not emps:
		return []
	filters = {"source": SOURCE}
	if doctype == "Contact":
		filters["contact"] = docname
	else:
		filters.update({"link_to": doctype, "link_name": docname})
	if emps is not None:
		filters["wa_employee"] = ["in", sorted(emps)]
	rows = frappe.get_all("WhatsApp Message", filters=filters, order_by="message_datetime asc", limit=500,
						  fields=["name", "type", "message", "message_datetime", "content_type", "attach",
								  "wa_employee", "wa_employee_name", "date", "contact"])
	groups = {}
	for r in rows:
		groups.setdefault((r.wa_employee, r.date), []).append(r)
	out = []
	for (_, day), msgs in groups.items():
		who = escape_html(msgs[0].wa_employee_name or msgs[0].wa_employee)
		lines = []
		for r in msgs:
			mine = r.type == "Outgoing"
			body = (r.message or "") + media_html(r.attach, r.content_type, (r.attach or "").rsplit("/", 1)[-1])
			lines.append(
				f'<div style="display:flex;justify-content:{"flex-end" if mine else "flex-start"};margin:4px 0">'
				f'<div style="max-width:80%;padding:6px 10px;border-radius:10px;'
				f'background:{"var(--blue-highlight-color, #e8f3fb)" if mine else "var(--control-bg)"}">'
				f'<div style="font-size:11px;color:var(--text-muted)">'
				f'{who if mine else escape_html(r.contact or "Contact")} &middot; {r.message_datetime.strftime("%H:%M")}</div>'
				f'<div>{body}</div></div></div>')
		head = (f'<div style="font-weight:600;margin-bottom:4px">WhatsApp &middot; {who} &middot; '
				f'{frappe.utils.formatdate(day)} &middot; {len(msgs)} message{"s" if len(msgs) != 1 else ""} '
				f'<a href="/app/whatsapp-message?source=Team%20WhatsApp&wa_employee={escape_html(msgs[0].wa_employee)}'
				f'&date={day}" style="font-weight:400;font-size:12px">open</a></div>')
		out.append({"icon": "message-1", "is_card": True, "creation": msgs[-1].message_datetime,
					"content": f'<div class="team-wa">{head}{"".join(lines)}</div>'})
	return out
