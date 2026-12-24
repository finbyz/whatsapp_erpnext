# Team WhatsApp inbox (24 Dec 2026): read-only data for the desk page /app/team-inbox.
# One screen where a person sees their own Team WhatsApp chats and those of everyone below them in Reports-To:
# who is talking to which customer, lead or supplier, and what waits for a reply.
# A chat is one of our numbers plus one contact ("d|<employee>|<jid>"), or one customer group ("g|<jid>").
# Privacy is the Team WhatsApp rule (team_whatsapp.chain_employees); nothing here writes.

from html import unescape

import frappe
from frappe.utils import add_days, cint, get_datetime, now_datetime, strip_html
from frappe.utils.html_utils import sanitize_html

from whatsapp_erpnext.team_whatsapp import SOURCE, _member_condition, chain_employees, last10

T = "`tabWhatsApp Message`"
PARTY_TITLE = {"Customer": "customer_name", "Lead": "company_name", "Supplier": "supplier_name",
			   "Prospect": "company_name", "Sales Partner": "partner_name", "Opportunity": "title",
			   "Job Applicant": "applicant_name"}
MAX_DAYS = 90


def _scope():
	"""Employees the user may see (None = all). Throws when the user has no Employee."""
	emps = chain_employees()
	if emps is not None and not emps:
		frappe.throw("Your user is not linked to an Employee, so there are no team chats to show.", frappe.PermissionError)
	return emps


def _cond(emps):
	"""Rows of these members, without the hidden ones (wa_scope Unlinked / Internal: unlinked and colleague chats)."""
	shown = f"ifnull({T}.wa_scope, '') = ''" if frappe.get_meta("WhatsApp Message").has_field("wa_scope") else "1=1"
	return shown if emps is None else f"({shown} and {_member_condition(emps)})"


def _short(name):
	return (name or "").split(" ")[0]


def _chat_id(r):
	if r.wa_group:
		return f"g|{r.chat_jid}"
	return f"d|{r.wa_employee}|{r.chat_jid or last10(r.get('from') if r.type == 'Incoming' else r.get('to'))}"


def _titles(doctype, names):
	field = PARTY_TITLE.get(doctype)
	if not names or not field or not frappe.db.exists("DocType", doctype) or not frappe.get_meta(doctype).has_field(field):
		return {}
	fields = ["name", field] + (["lead_name"] if doctype == "Lead" else [])
	return {d.name: d.get(field) or d.get("lead_name") or d.name
			for d in frappe.get_all(doctype, filters={"name": ["in", list(names)]}, fields=fields, limit=0)}


def _members(emps, linked):
	"""Linked members the user may see, plus the managers between them, in tree order."""
	meta = frappe.get_meta("Employee")
	fields = ["name", "employee_name", "designation", "reports_to", "user_id"]
	if meta.has_field("custom_company_mobile"):
		fields.append("custom_company_mobile")
	filters = {"status": "Active"} if emps is None else {"name": ["in", list(emps)]}
	everyone = {e.name: e for e in frappe.get_all("Employee", filters=filters, fields=fields, limit=0)}
	for name in linked - set(everyone):  # a member who left: keep their chats readable
		e = frappe.db.get_value("Employee", name, fields, as_dict=True)
		if e:
			everyone[name] = e
	keep = set()
	for name in linked & set(everyone):
		while name and name in everyone and name not in keep:
			keep.add(name)
			name = everyone[name].reports_to
	children = {}
	for name in keep:
		parent = everyone[name].reports_to if everyone[name].reports_to in keep else None
		children.setdefault(parent, []).append(name)
	out = []

	def walk(parent, depth):
		for name in sorted(children.get(parent, []), key=lambda n: everyone[n].employee_name or n):
			e = everyone[name]
			out.append({"id": name, "name": e.employee_name or name, "short": _short(e.employee_name or name),
						"role": e.designation or "", "parent": parent, "depth": depth, "linked": name in linked,
						"num": (last10(e.get("custom_company_mobile")) or "")[-4:]})
			walk(name, depth + 1)

	walk(None, 0)
	return out


@frappe.whitelist()
def get_inbox(days=30):
	"""Chats of the last `days` days that the user may see, with the members tree."""
	emps = _scope()
	days = max(1, min(cint(days) or 30, MAX_DAYS))
	rows = frappe.db.sql(
		f"""select type, message, message_datetime, content_type, wa_employee, wa_employee_name, chat_jid, wa_group,
			wa_sender, wa_project, wa_visible_to, link_to, link_name, contact, `from`, `to`
		from {T}
		where source = %(s)s and message_datetime >= %(since)s and {_cond(emps)}
		order by message_datetime asc, creation asc""",
		{"s": SOURCE, "since": add_days(now_datetime(), -days)}, as_dict=True)

	chats, contacts, parties = {}, set(), {}
	for r in rows:
		key = _chat_id(r)
		c = chats.get(key)
		if not c:
			c = chats[key] = {"id": key, "kind": "group" if r.wa_group else "direct", "owners": [],
							  "owner": None if r.wa_group else r.wa_employee, "party_type": r.link_to, "party": r.link_name,
							  "contact": None, "group": r.wa_group or "", "project": None, "needs": False,
							  "wait_since": None, "new_count": 0, "msg_count": 0}
		if r.wa_group:
			for e in (r.wa_visible_to or "").split(","):
				if e and e not in c["owners"] and (emps is None or e in emps):
					c["owners"].append(e)
		elif not c["owners"]:
			c["owners"] = [r.wa_employee]
		incoming = r.type == "Incoming"
		if incoming:
			if not c["needs"]:
				c.update({"needs": True, "wait_since": r.message_datetime, "new_count": 0})
			c["new_count"] += 1
		else:
			c.update({"needs": False, "wait_since": None, "new_count": 0})
		c["msg_count"] += 1
		if r.contact and not r.wa_group:
			c["contact"] = r.contact
		c["project"] = r.wa_project or c["project"]
		if r.link_to and r.link_name:
			c["party_type"], c["party"] = r.link_to, r.link_name
		c.update({"last_text": unescape(strip_html((r.message or "").replace("<br>", " "))).strip()[:160], "last_kind": r.content_type or "text",
				  "last_dir": "in" if incoming else "out", "last_at": r.message_datetime,
				  "last_sender": _short(r.wa_sender if r.wa_group else (r.contact if incoming else r.wa_employee_name))})

	for c in chats.values():
		if c["contact"]:
			contacts.add(c["contact"])
		if c["party_type"] and c["party"]:
			parties.setdefault(c["party_type"], set()).add(c["party"])
	titles = {dt: _titles(dt, names) for dt, names in parties.items()}
	contact_names = {d.name: d.full_name or d.name for d in frappe.get_all(
		"Contact", filters={"name": ["in", list(contacts)]}, fields=["name", "full_name"], limit=0)} if contacts else {}
	for c in chats.values():
		c["party_name"] = titles.get(c["party_type"], {}).get(c["party"]) or c["party"] or ""
		c["contact_name"] = contact_names.get(c.pop("contact"), "") or ""
		if c["kind"] == "direct" and c["last_dir"] == "in":
			c["last_sender"] = _short(c["contact_name"]) or c["last_sender"]

	linked = set(frappe.db.sql_list(f"select distinct wa_employee from {T} where source = %s and {_cond(emps)}", SOURCE))
	for c in chats.values():
		linked.update(c["owners"])
	if emps is not None:
		linked &= emps
	return {"now": now_datetime(), "days": days,
			"me": frappe.db.get_value("Employee", {"user_id": frappe.session.user}, "name"),
			"members": _members(emps, linked),
			"chats": sorted(chats.values(), key=lambda c: c["last_at"], reverse=True)}


@frappe.whitelist()
def get_thread(chat_id=None, party_type=None, party=None, before=None, limit=60):
	"""Messages of one chat, or of every team chat with one party (merged timeline), oldest first."""
	emps = _scope()
	args = {"s": SOURCE, "limit": max(1, min(cint(limit) or 60, 200)) + 1}
	where = [f"source = %(s)s and {_cond(emps)}"]
	parts = (chat_id or "").split("|")
	if parts[0] == "g" and len(parts) == 2:
		where.append("chat_jid = %(jid)s and ifnull(wa_group, '') != ''")
		args["jid"] = parts[1]
	elif parts[0] == "d" and len(parts) == 3:
		where.append("wa_employee = %(emp)s and ifnull(wa_group, '') = ''")
		args["emp"] = parts[1]
		if "@" in parts[2]:
			where.append("chat_jid = %(jid)s")
			args["jid"] = parts[2]
		else:  # old rows without a chat id: match the other side's number
			where.append("ifnull(chat_jid, '') = '' and right(if(type = 'Incoming', `from`, `to`), 10) = %(peer)s")
			args["peer"] = parts[2]
	elif party_type and party:
		where.append("link_to = %(dt)s and link_name = %(dn)s")
		args.update({"dt": party_type, "dn": party})
	else:
		frappe.throw("Give a chat or a party.")
	if before:
		where.append("message_datetime < %(before)s")
		args["before"] = get_datetime(before)
	rows = frappe.db.sql(
		f"""select name, type, message, message_datetime, content_type, attach, wa_employee, wa_employee_name, chat_jid,
			wa_group, wa_sender, contact, `from`, `to`
		from {T} where {" and ".join(where)}
		order by message_datetime desc, creation desc limit %(limit)s""", args, as_dict=True)
	has_more = len(rows) == args["limit"]
	rows = rows[: args["limit"] - 1][::-1]
	contacts = {r.contact for r in rows if r.contact}
	contact_names = {d.name: d.full_name or d.name for d in frappe.get_all(
		"Contact", filters={"name": ["in", list(contacts)]}, fields=["name", "full_name"], limit=0)} if contacts else {}
	out = []
	for r in rows:
		incoming = r.type == "Incoming"
		sender = r.wa_sender if r.wa_group else (contact_names.get(r.contact) or r.get("from") if incoming else r.wa_employee_name)
		out.append({"name": r.name, "chat_id": _chat_id(r), "dir": "in" if incoming else "out", "html": sanitize_html(r.message or ""),
					"at": r.message_datetime, "kind": r.content_type or "text", "attach": r.attach or "",
					"file_name": (r.attach or "").rsplit("/", 1)[-1], "sender": sender or "", "emp": r.wa_employee,
					"group": r.wa_group or ""})
	return {"messages": out, "has_more": has_more}


@frappe.whitelist()
def get_party(party_type, party):
	"""A few ERP facts about the customer, lead or supplier, for the side panel."""
	emps = _scope()
	if not frappe.db.sql(f"select 1 from {T} where source = %s and link_to = %s and link_name = %s and {_cond(emps)} limit 1",
						 (SOURCE, party_type, party)):
		frappe.throw("Not permitted", frappe.PermissionError)
	title = _titles(party_type, [party]).get(party) or party
	if not frappe.has_permission(party_type, "read", party):
		return {"title": title, "rows": [], "route": None}
	rows = []
	doc = frappe.db.get_value(party_type, party, "*", as_dict=True) or {}
	if party_type == "Customer":
		projects = frappe.get_all("Project", filters={"customer": party, "status": "Open"}, pluck="name", limit=0)
		names = frappe.get_all("Project", filters={"name": ["in", projects]}, pluck="project_name", limit=3) if projects else []
		rows.append(["Open projects", ", ".join(names) + (f" +{len(projects) - 3}" if len(projects) > 3 else "") if names else "None"])
		if projects:
			rows.append(["Open tasks", str(frappe.db.count("Task", {"project": ["in", projects],
																   "status": ["not in", ["Completed", "Cancelled", "Template"]]}))])
		rows.append(["Open issues", str(frappe.db.count("Issue", {"customer": party, "status": ["not in", ["Closed", "Resolved"]]}))])
		for label, field in (("Customer group", "customer_group"), ("Territory", "territory")):
			if doc.get(field):
				rows.append([label, doc[field]])
	elif party_type == "Lead":
		for label, field in (("Lead status", "status"), ("Source", "source"), ("Lead owner", "lead_owner"), ("City", "city")):
			if doc.get(field):
				rows.append([label, doc[field]])
	elif party_type == "Supplier":
		for label, field in (("Supplier group", "supplier_group"), ("Country", "country")):
			if doc.get(field):
				rows.append([label, doc[field]])
	return {"title": title, "rows": rows, "route": frappe.utils.get_url_to_form(party_type, party).replace(frappe.utils.get_url(), "")}
