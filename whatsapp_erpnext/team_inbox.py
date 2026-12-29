# Team WhatsApp inbox (24 Dec 2026): read-only data for the desk page /app/team-inbox.
# One screen where a person sees their own Team WhatsApp chats and those of everyone below them in Reports-To:
# who is talking to which customer, lead or supplier, and what waits for a reply.
# A chat is one of our numbers plus one contact ("d|<employee>|<jid>"), or one customer group ("g|<jid>").
# Privacy is the Team WhatsApp rule (team_whatsapp.chain_employees); nothing here writes.

import re
from html import unescape

import frappe
from frappe.utils import add_days, cint, escape_html, get_datetime, getdate, now_datetime, strip_html
from frappe.utils.html_utils import sanitize_html

from whatsapp_erpnext.team_whatsapp import LINKED_ONLY, SOURCE, SYNC_ROLE, _member_condition, chain_employees, last10

SENT_HERE = "Team Inbox"  # label of a message sent from this page; its owner is the user who sent it
MAX_CHARS = 4000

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


CLOSING = set("""ok okay okk okey okie k kk oky thanks thank you thankyou thanku thx tnx tks ty u noted done sure great good
fine perfect nice super cool alright welcome sir sirji ji mam madam maam bhai bro dear team so much very a lot got it
received recieved yes yep ya yeah haan ha han hmm theek thik hai che saru barabar dhanyavad dhanyawad shukriya aabhar
all well for the your update help support quick same to and""".split())


def _closing(message, kind=None):
	"""A short closing from the customer (ok, thank you, a thumbs-up): it does not start a wait for our reply.
	Plain word match (Mukesh, 24 Dec 2026), so unusual wordings still count as waiting."""
	if kind and kind not in ("text", "reaction"):
		return False
	words = re.findall(r"[a-z]+", unescape(strip_html(message or "")).lower())
	if re.search(r"[0-9?]", message or "") or len(words) > 6:
		return False
	if not words:
		return bool((message or "").strip()) and not re.search(r"[^\W\d_]", strip_html(message or ""))  # emoji only
	return all(w in CLOSING for w in words) and any(w not in ("sir", "ji", "mam", "madam", "maam", "bhai", "bro", "dear", "team", "the", "your", "for", "to", "and", "a", "u", "you") for w in words)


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
			if not c["needs"] and _closing(r.message, r.content_type):
				pass  # "ok", "thank you" after our reply: nothing to answer
			else:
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
			wa_group, wa_sender, contact, `from`, `to`, label, owner
		from {T} where {" and ".join(where)}
		order by message_datetime desc, creation desc limit %(limit)s""", args, as_dict=True)
	has_more = len(rows) == args["limit"]
	rows = rows[: args["limit"] - 1][::-1]
	contacts = {r.contact for r in rows if r.contact}
	contact_names = {d.name: d.full_name or d.name for d in frappe.get_all(
		"Contact", filters={"name": ["in", list(contacts)]}, fields=["name", "full_name"], limit=0)} if contacts else {}
	sent_by = {r.owner for r in rows if r.label == SENT_HERE}
	users = {d.name: d for d in frappe.get_all("Employee", filters={"user_id": ["in", list(sent_by)]},
		fields=["user_id as name", "name as emp", "employee_name"], limit=0)} if sent_by else {}
	out = []
	for r in rows:
		incoming = r.type == "Incoming"
		who = users.get(r.owner) if r.label == SENT_HERE else None
		sender = r.wa_sender if r.wa_group else (contact_names.get(r.contact) or r.get("from") if incoming else r.wa_employee_name)
		out.append({"name": r.name, "chat_id": _chat_id(r), "dir": "in" if incoming else "out", "html": sanitize_html(r.message or ""),
					"at": r.message_datetime, "kind": r.content_type or "text", "attach": r.attach or "",
					"file_name": (r.attach or "").rsplit("/", 1)[-1], "sender": sender or "", "emp": r.wa_employee,
					"group": r.wa_group or "",
					"by": who.employee_name if who and who.emp != r.wa_employee else ""})
	return {"messages": out, "has_more": has_more}


# ---------------------------------------------------------------- reply from the page

def _senders(chat_id, emps):
	"""Whose number a reply on this chat may go from, for this user: [{emp, name, num, me, owner}], the default first.
	1:1 chat: the number the chat is on first, so the reply stays in the same thread (Mukesh, 24 Dec 2026), then the
	user's own number, then every other member below the user in Reports-To. Group: only members who are in the group, the user first.
	Nobody else sends from a LINKED_ONLY number (also the person's personal one). Hidden chats cannot be replied to."""
	me = frappe.db.get_value("Employee", {"user_id": frappe.session.user, "status": "Active"}, "name")
	parts = (chat_id or "").split("|")
	args = {"s": SOURCE}
	if parts[0] == "d" and len(parts) == 3 and "@" in parts[2]:
		args.update({"emp": parts[1], "jid": parts[2]})
		row = frappe.db.sql(f"""select name, wa_employee from {T} where source = %(s)s and {_cond(emps)}
			and wa_employee = %(emp)s and chat_jid = %(jid)s and ifnull(wa_group, '') = ''
			order by message_datetime desc limit 1""", args, as_dict=True)
		cands = []
		if row:
			below = frappe.get_all("Employee", filters={"status": "Active", "custom_company_mobile": ["is", "set"],
				**({} if emps is None else {"name": ["in", emps]})}, pluck="name", order_by="employee_name", limit=0)
			cands = [e for e in dict.fromkeys([parts[1]] + ([me] if me else []) + below) if e == parts[1] or e in below]
	elif parts[0] == "g" and len(parts) == 2:
		args["jid"] = parts[1]
		row = frappe.db.sql(f"""select name, wa_visible_to from {T} where source = %(s)s and {_cond(emps)}
			and chat_jid = %(jid)s and ifnull(wa_group, '') != '' order by message_datetime desc limit 20""", args, as_dict=True)
		seen = []
		for r in row:
			for e in (r.wa_visible_to or "").split(","):
				if e and e not in seen:
					seen.append(e)
		cands = [e for e in seen if emps is None or e in emps]
		cands.sort(key=lambda e: e != me)
	else:
		return [], None
	cands = [e for e in cands if e == me or e not in LINKED_ONLY]
	if not cands:
		return [], (row[0].name if row else None)
	info = {d.name: d for d in frappe.get_all("Employee", filters={"name": ["in", cands], "status": "Active"},
		fields=["name", "employee_name", "user_id", "custom_company_mobile"], limit=0)}
	out = [{"emp": e, "name": info[e].employee_name, "num": last10(info[e].custom_company_mobile)[-4:], "user": info[e].user_id,
			"me": e == me, "owner": parts[0] == "d" and e == parts[1]} for e in cands if e in info and info[e].user_id and last10(info[e].custom_company_mobile)]
	return out, row[0].name


@frappe.whitelist()
def send_options(chat_id):
	"""Whose number a reply on this chat would go from, for the reply box."""
	senders, _ = _senders(chat_id, _scope())
	return [{k: v for k, v in s.items() if k != "user"} for s in senders]


def _gateway_address(path):
	user = frappe.db.get_value("Has Role", {"role": SYNC_ROLE, "parenttype": "User"}, "parent")
	key = frappe.db.get_value("User", user, "api_key") if user else None
	if not key:
		frappe.throw("Sending is not set up on this site.")
	secret = frappe.utils.password.get_decrypted_password("User", user, "api_secret")
	base = (frappe.conf.get("team_whatsapp_gateway") or "http://127.0.0.1:3032").rstrip("/")
	return f"{base}/internal/{path}", {"Authorization": f"token {key}:{secret}"}


def post_gateway(url, headers, payload, timeout):
	"""The answer of the gateway, always a dict. No database here, so it may run in a thread."""
	import requests

	try:
		data = requests.post(url, json=payload, headers=headers, timeout=timeout).json()
		return data if data.get("ok") else {"ok": False, "error": data.get("error") or "The message was not sent."}
	except Exception:
		return {"ok": False, "error": "Could not reach WhatsApp. The message was not sent. Please try again."}


def _gateway(payload, timeout=45, path="send"):
	data = post_gateway(*_gateway_address(path), payload, timeout)
	if not data["ok"]:
		frappe.throw(data["error"])
	return data


@frappe.whitelist(methods=["POST"])
def send_reply(chat_id, text, as_employee=None, reply_to=None):
	"""Send a text reply on one chat from the member's own company number, and store it. The stored row is owned by
	the user who sent it, so it is always on record who wrote a reply that went from a colleague's number."""
	text = (text or "").strip()
	if not text or len(text) > MAX_CHARS:
		frappe.throw(f"Write a message of up to {MAX_CHARS} characters.")
	senders, last = _senders(chat_id, _scope())
	sender = next((s for s in senders if s["emp"] == as_employee), None) if as_employee else (senders[0] if senders else None)
	if not sender:
		frappe.throw("You cannot reply on this chat.", frappe.PermissionError)
	old = frappe.get_doc("WhatsApp Message", last)
	quote = frappe.db.get_value("WhatsApp Message", {"name": reply_to, "chat_jid": old.chat_jid, "source": SOURCE},
		"message_id") if reply_to else None
	res = _gateway({"member_email": sender["user"], "chat_jid": old.chat_jid, "text": text, "reply_to": quote})
	now = now_datetime()
	own = res.get("own_number") or ""
	doc = frappe.get_doc({
		"doctype": "WhatsApp Message", "source": SOURCE, "label": SENT_HERE, "type": "Outgoing", "message_type": "Manual",
		"status": "Sent", "content_type": "text", "message_id": (res.get("message_id") or "")[:140],
		"wa_employee": sender["emp"], "wa_employee_name": sender["name"], "chat_jid": old.chat_jid,
		"from": own, "to": old.chat_jid if old.wa_group else (old.get("to") if old.type == "Outgoing" else old.get("from")),
		"message": escape_html(text).replace("\n", "<br>"), "message_datetime": now, "date": getdate(now),
		"contact": None if old.wa_group else old.contact, "link_to": old.link_to, "link_name": old.link_name,
		"wa_group": old.wa_group, "wa_sender": sender["name"] if old.wa_group else None, "wa_project": old.wa_project,
		"wa_visible_to": ((old.wa_visible_to or ",") + ("" if f",{sender['emp']}," in (old.wa_visible_to or "") else sender["emp"] + ",")) if old.wa_group else None,
	})
	doc.flags.ignore_permissions = True
	doc.flags.ignore_mandatory = True
	doc.insert()
	frappe.db.commit()
	return {"name": doc.name, "from": sender["name"], "num": sender["num"]}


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


def last_chats(employees, numbers=()):
	"""{employee: {"linked": bool, "last": {last 10 digits: time}}} read from the members' own phones, dates only. Not callable
	from outside: the calling code decides whose phones may be looked at."""
	from whatsapp_erpnext.team_whatsapp import _local

	users = {u: e for e, u in frappe.get_all("Employee", {"name": ["in", list(employees)], "status": "Active", "user_id": ["is", "set"]}, ["name", "user_id"], as_list=True)}
	members = _gateway({"emails": list(users), "numbers": list(numbers)}, timeout=90, path="last_chats")["members"]
	return {users[u]: {"linked": m["linked"], "last": {n: _local(at) for n, at in m["last"].items()}} for u, m in members.items() if u in users}


def prepare_media(employee, number, media_url, media_type, caption, key):
	"""Everything one picture or video message needs. It is sent with `post_gateway`, which does not touch the database, so
	several numbers can send at the same moment. `key` makes WhatsApp drop a second try of the same message. Not callable from
	outside: the calling code decides who may send, to whom and when."""
	if media_type not in ("image", "video"):
		frappe.throw("Only a picture or a video can be sent.")
	emp = frappe.db.get_value("Employee", {"name": employee, "status": "Active"}, ["name", "employee_name", "user_id"], as_dict=True)
	if not emp or not emp.user_id:
		frappe.throw("This Employee cannot send.")
	payload = {"member_email": emp.user_id, "chat_jid": f"{number}@s.whatsapp.net", "text": caption, "media_url": media_url, "media_type": media_type, "key": key}
	return frappe._dict(emp=emp, number=number, payload=payload, request=(*_gateway_address("send"), payload, 150))


def store_media(job, answer, contact=None, link_to=None, link_name=None):
	"""Keeps a sent picture or video with the conversation of a Customer or Lead. Returns the message id."""
	p, emp, mid = job.payload, job.emp, (answer.get("message_id") or "")[:140]
	if link_to and not frappe.db.exists("WhatsApp Message", {"message_id": mid, "wa_employee": emp.name}):
		now = now_datetime()
		# one shared file: without this row the sync would store a copy of the picture for every person
		doc = frappe.get_doc({
			"doctype": "WhatsApp Message", "source": SOURCE, "label": SENT_HERE, "type": "Outgoing", "message_type": "Manual", "status": "Sent",
			"content_type": p["media_type"], "message_id": mid, "wa_employee": emp.name, "wa_employee_name": emp.employee_name, "chat_jid": p["chat_jid"],
			"from": answer.get("own_number") or "", "to": job.number, "message": escape_html(p["text"]).replace("\n", "<br>"),
			"message_datetime": now, "date": getdate(now), "contact": contact, "link_to": link_to, "link_name": link_name,
		})
		doc.flags.ignore_permissions = True
		doc.flags.ignore_mandatory = True
		try:
			doc.insert()
			# set afterwards: on insert Frappe would add a file record and a comment for every person
			doc.db_set("attach", p["media_url"], update_modified=False)
		except Exception:
			# it is with the customer already, so a problem in storing it must not look like a failed message
			frappe.log_error(title="WhatsApp picture sent but not stored")
	return mid
