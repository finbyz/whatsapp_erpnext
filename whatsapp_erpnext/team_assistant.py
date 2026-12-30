"""Team WhatsApp for an AI assistant (Claude through the site's MCP connector, or any API client).

The same data and the same rules as the Team WhatsApp page (/app/team-inbox): a user sees and sends on their own
chats and on the chats of everyone below them in Reports To, nothing else. Nothing here needs the user's WhatsApp to
be connected to the assistant: a message goes out through the number that is linked to this site.

Typical use:
  whatsapp_pending_replies()                      what waits for a reply, mine and my team's
  whatsapp_find_chat("customer or person")        find the chat to write on
  whatsapp_read_chat(chat_id)                     read it before answering
  whatsapp_send_message(chat_id, text, from_account="name")   send, from my number or a reportee's
  whatsapp_send_new_chat(to, text)                first message to an Employee or Contact with no chat yet

With "Claude uses Team WhatsApp" on in WhatsApp Settings, each method passes the question on to the Team WhatsApp product
for the signed-in user and returns its answer (team_link.assistant). Chat ids of the two are not the same.
"""

import re
from html import unescape

import frappe
from frappe.utils import cint, now_datetime, strip_html, time_diff_in_seconds

from whatsapp_erpnext import team_inbox as ti
from whatsapp_erpnext import team_link

FIND_LIMIT = 15


def _wait(since, now):
	mins = max(0, int(time_diff_in_seconds(now, since) // 60))
	return f"{mins // 1440}d {mins % 1440 // 60}h" if mins >= 1440 else f"{mins // 60}h {mins % 60}m" if mins >= 60 else f"{mins}m"


def _text(html):
	return unescape(strip_html((html or "").replace("<br>", "\n"))).strip()


def _people(inbox):
	return {m["id"]: m for m in inbox["members"]}


def _pick(account, people, what="account"):
	"""One member from an employee id, a name, a first name or the last 4 digits of the number."""
	q = (account or "").strip().lower()
	if not q:
		return None
	hits = [m for m in people if q in (m["id"].lower(), m["name"].lower(), m["num"])]
	hits = hits or [m for m in people if q in m["name"].lower().split()] or [m for m in people if q in m["name"].lower()]
	if len(hits) != 1:
		names = ", ".join(f"{m['name']} (··{m['num']})" for m in (hits or people)[:20])
		frappe.throw(f"{'More than one' if hits else 'No'} {what} matches '{account}'. Choose one of: {names}")
	return hits[0]


def _row(c, people, now):
	title = c["group"] or c["party_name"] or c["contact_name"] or c["id"].split("|")[-1].split("@")[0]
	return {
		"chat_id": c["id"],
		"chat": title,
		"kind": c["kind"],
		"party_type": c["party_type"] or "",
		"party": c["party_name"],
		"person": "" if c["kind"] == "group" else c["contact_name"],
		"project": c["project"] or "",
		"on_number_of": [people[e]["name"] for e in c["owners"] if e in people],
		"waiting": bool(c["needs"]),
		"waiting_for": _wait(c["wait_since"], now) if c["needs"] else "",
		"unanswered_messages": c["new_count"],
		"last_message": ("" if c["last_dir"] == "out" else (c["last_sender"] + ": " if c["last_sender"] else ""))
			+ (c["last_text"] or f"[{c['last_kind']}]"),
		"last_from": "us" if c["last_dir"] == "out" else "them",
		"last_at": str(c["last_at"])[:16],
	}


def _of(chats, emp):
	return [c for c in chats if emp in c["owners"]]


@frappe.whitelist()
def whatsapp_accounts():
	"""WhatsApp numbers the user may read and send from on this site: their own and those of the members below
	them in Reports To. `linked` false means that member has not linked WhatsApp yet, so nothing can go from it.
	Pass `account` (or the name) as `account` / `from_account` to the other whatsapp_ methods."""
	if team_link.claude_uses_product():
		return team_link.assistant("accounts")
	inbox = ti.get_inbox(days=ti.MAX_DAYS)
	chats = inbox["chats"]
	return {"me": inbox["me"], "accounts": [
		{"account": m["id"], "name": m["name"], "role": m["role"], "number_ends": m["num"], "linked": bool(m["linked"]),
		 "me": m["id"] == inbox["me"], "reports_to": m["parent"] or "",
		 "waiting_for_reply": sum(1 for c in _of(chats, m["id"]) if c["needs"])}
		for m in inbox["members"]]}


@frappe.whitelist()
def whatsapp_pending_replies(account=None, days=7):
	"""WhatsApp chats that wait for a reply from us: the user's own and those of everyone below them, longest wait
	first. Same list as "Needs reply" on the Team WhatsApp page. `account`: only one member (employee id, name or the
	last 4 digits of the number; "me" for the user's own). `days`: how far back to look, default 7, at most 90.
	A closing "ok" or "thank you" after our reply is not counted as waiting."""
	if team_link.claude_uses_product():
		return team_link.assistant("pending_replies", account=account, days=max(1, min(cint(days) or 7, ti.MAX_DAYS)))
	inbox = ti.get_inbox(days=cint(days) or 7)
	people, now = _people(inbox), inbox["now"]
	chats = [c for c in inbox["chats"] if c["needs"]]
	who = None
	if account:
		who = people.get(inbox["me"]) if str(account).strip().lower() in ("me", "mine", "my") else _pick(account, inbox["members"])
		if not who:
			frappe.throw("Your own number is not linked, so there are no chats of yours.")
		chats = _of(chats, who["id"])
	chats.sort(key=lambda c: c["wait_since"])
	by = {}
	for c in chats:
		for e in c["owners"]:
			if e in people:
				by[people[e]["name"]] = by.get(people[e]["name"], 0) + 1
	return {"as_of": str(now)[:16], "days": inbox["days"], "account": who["name"] if who else "me and my team",
			"waiting": len(chats), "by_member": by, "chats": [_row(c, people, now) for c in chats]}


@frappe.whitelist()
def whatsapp_find_chat(query, account=None, days=90):
	"""Find WhatsApp chats by customer, lead, supplier, person, group or project name, or by phone number digits,
	among the chats the user may see. Returns up to 15, newest first, each with the `chat_id` to read or send on.
	`account`: only the chats on one member's number."""
	if team_link.claude_uses_product():
		return team_link.assistant("find_chat", query=query, account=account, days=max(1, min(cint(days) or ti.MAX_DAYS, ti.MAX_DAYS)))
	q = (query or "").strip().lower()
	if len(q) < 2:
		frappe.throw("Give at least 2 letters or digits to search for.")
	inbox = ti.get_inbox(days=cint(days) or ti.MAX_DAYS)
	people, now = _people(inbox), inbox["now"]
	chats = inbox["chats"]
	if account:
		chats = _of(chats, _pick(account, inbox["members"])["id"])
	digits = "".join(ch for ch in q if ch.isdigit())
	hits = [c for c in chats if any(q in (c.get(k) or "").lower() for k in ("party_name", "contact_name", "group", "project", "party"))
			or (len(digits) >= 4 and digits in c["id"])]
	return {"found": len(hits), "chats": [_row(c, people, now) for c in hits[:FIND_LIMIT]]}


@frappe.whitelist()
def whatsapp_read_chat(chat_id, limit=30, before=None, before_id=None):
	"""The last messages of one chat, oldest first, as plain text, with whose number a reply can go from.
	`chat_id` comes from whatsapp_pending_replies or whatsapp_find_chat. `limit` up to 100. `before`: a date-time, to read older.
	`before_id`: only when the last answer gave a `before_id`: give it back to read older ones, it is exact and wins over `before`."""
	if team_link.claude_uses_product():
		if before_id not in (None, ""):
			if not re.fullmatch(r"0*[1-9][0-9]{0,17}", str(before_id)):  # said, not left out: the newest messages would look like older ones
				frappe.throw("`before_id` must be the whole number from the last answer.")
			before_id = int(before_id)
		return team_link.assistant("read_chat", chat_id=chat_id, limit=max(1, min(cint(limit) or 30, 100)),
								   before=str(before).strip() if before else None, before_id=before_id)
	data = ti.get_thread(chat_id=chat_id, limit=max(1, min(cint(limit) or 30, 100)), before=before)
	senders, _ = ti._senders(chat_id, ti._scope())
	out = []
	for m in data["messages"]:
		text = _text(m["html"])
		if m["kind"] not in ("text", "") and not text:
			text = f"[{m['kind']}{': ' + m['file_name'] if m['file_name'] else ''}]"
		out.append({"at": str(m["at"])[:16], "from": "us" if m["dir"] == "out" else "them", "sender": m["sender"],
					"sent_by": m["by"], "text": text[:2000]})
	return {"chat_id": chat_id, "messages": out, "older_available": data["has_more"],
			"can_send_from": [{"account": s["emp"], "name": s["name"], "number_ends": s["num"], "me": s["me"],
							   "chat_is_on_this_number": s["owner"]} for s in senders]}


@frappe.whitelist(methods=["POST"])
def whatsapp_send_message(chat_id, text, from_account=None):
	"""Send a WhatsApp text on an existing chat, through the number linked to this site. It really goes to the
	customer, so show the user the text and the sending number and get their yes first.
	`from_account`: whose number it goes from (employee id, name, or last 4 digits; "me" for the user's own). Allowed:
	the user's own number or a member's below them; in a group only someone who is in the group. Left empty, a 1:1
	chat continues on the number the chat is on and a group uses the user's own number. A 1:1 message from a number
	other than the chat's own starts a separate chat for the customer. ERP records who sent it."""
	if team_link.claude_uses_product():
		return team_link.assistant("send_message", chat_id=chat_id, text=text, from_account=from_account)
	senders, _ = ti._senders(chat_id, ti._scope())
	if not senders:
		frappe.throw("You cannot send on this chat.", frappe.PermissionError)
	sender = senders[0]
	if from_account:
		if str(from_account).strip().lower() in ("me", "mine", "my"):
			sender = next((s for s in senders if s["me"]), None)
			if not sender:
				frappe.throw("Your own number cannot send on this chat (not linked, or you are not in this group).")
		else:
			pick = _pick(from_account, [{"id": s["emp"], "name": s["name"], "num": s["num"]} for s in senders],
						 "number that can send on this chat")
			sender = next(s for s in senders if s["emp"] == pick["id"])
	res = ti.send_reply(chat_id=chat_id, text=text, as_employee=sender["emp"])
	return {"sent": True, "message": res["name"], "from": sender["name"], "number_ends": sender["num"],
			"same_thread": bool(sender["owner"]) or chat_id.startswith("g|"),
			"at": str(now_datetime())[:16]}


def _digits(v):
	return "".join(ch for ch in str(v or "") if ch.isdigit())


def _recipient(to):
	"""One WhatsApp number from ERP records for a name or a number: (label, digits). Only people who are in ERP
	(Employee or Contact) can get a first message, never a number that is in no record."""
	q = (to or "").strip()
	d = _digits(q)
	by_number = len(d) >= 10 and len(d) >= len(q.replace(" ", "")) - 3
	found = {}
	emp_filters = {"status": "Active"}
	if not by_number:
		emp_filters["employee_name"] = ["like", f"%{q}%"]
	for e in frappe.get_all("Employee", filters=emp_filters, fields=["employee_name", "custom_company_mobile", "cell_number"], limit=0):
		num = _digits(e.custom_company_mobile) or _digits(e.cell_number)
		if len(num) >= 10 and (not by_number or num[-10:] == d[-10:]):
			found.setdefault(num[-10:], (e.employee_name + " (colleague)", num))
	contacts = frappe.get_list("Contact", fields=["name", "full_name"], limit=0,
		filters=[["Contact Phone", "phone", "like", f"%{d[-10:]}"]] if by_number else {"full_name": ["like", f"%{q}%"]})
	for c in contacts[:30]:
		for p in frappe.get_all("Contact Phone", filters={"parent": c.name}, fields=["phone"], order_by="is_primary_mobile_no desc, idx asc", limit=0):
			num = _digits(p.phone)
			if len(num) >= 10 and (not by_number or num[-10:] == d[-10:]):
				found.setdefault(num[-10:], (c.full_name or c.name, num))
				break
	if len(found) != 1:
		if not found:
			frappe.throw(f"'{to}' is not in ERP as an Employee or a Contact with a mobile number. Add the Contact first.")
		frappe.throw(f"More than one person matches '{to}': " + ", ".join(f"{n} (··{k[-4:]})" for k, (n, _) in list(found.items())[:15])
					 + ". Say which one, by full name or number.")
	label, num = next(iter(found.values()))
	return label, ("91" + num if len(num) == 10 else num)


@frappe.whitelist(methods=["POST"])
def whatsapp_send_new_chat(to, text, from_account=None):
	"""Send a WhatsApp text to a person the sending number has no chat with yet (for an existing chat use
	whatsapp_send_message). `to`: the name or the mobile number of an Employee or a Contact in ERP; a number that is in
	no ERP record is refused. `from_account`: whose number it goes from, the user's own when empty, or a member's
	below them (employee id, name or last 4 digits). It really goes out, so show the user the text, the person and
	the sending number and get their yes first. If a chat already exists on that number, the message continues it."""
	if team_link.claude_uses_product():
		return team_link.assistant("send_new_chat", to=to, text=text, from_account=from_account)
	text = (text or "").strip()
	if not text or len(text) > ti.MAX_CHARS:
		frappe.throw(f"Write a message of up to {ti.MAX_CHARS} characters.")
	emps = ti._scope()
	me = frappe.db.get_value("Employee", {"user_id": frappe.session.user, "status": "Active"}, "name")
	rows = frappe.get_all("Employee", filters={"status": "Active", "custom_company_mobile": ["is", "set"], "user_id": ["is", "set"],
		**({} if emps is None else {"name": ["in", list(emps)]})}, fields=["name", "employee_name", "user_id", "custom_company_mobile"], limit=0)
	allowed = [{"id": e.name, "name": e.employee_name, "num": ti.last10(e.custom_company_mobile)[-4:], "user": e.user_id}
			   for e in rows if e.name == me or e.name not in ti.LINKED_ONLY]
	if from_account and str(from_account).strip().lower() not in ("me", "mine", "my"):
		sender = _pick(from_account, allowed, "number you can send from")
	else:
		sender = next((a for a in allowed if a["id"] == me), None)
		if not sender:
			frappe.throw("Your own company number is not set up for WhatsApp. Say whose number to send from.")
	label, num = _recipient(to)
	jid = num + "@s.whatsapp.net"
	chat_id = f"d|{sender['id']}|{jid}"
	if ti._senders(chat_id, emps)[1]:
		res = whatsapp_send_message(chat_id, text, sender["id"])
		return {**res, "to": label, "new_chat": False}
	res = ti._gateway({"member_email": sender["user"], "chat_jid": jid, "text": text})
	frappe.logger("team_whatsapp").info(f"new chat send by {frappe.session.user} from {sender['id']} to ..{num[-4:]} id {res.get('message_id')}")
	return {"sent": True, "new_chat": True, "to": label, "to_ends": num[-4:], "from": sender["name"], "number_ends": sender["num"],
			"at": str(now_datetime())[:16], "note": "It shows on the Team WhatsApp page after the next sync, if that chat is one the page shows."}
