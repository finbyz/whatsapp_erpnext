"""Numbers behind the Team WhatsApp reports and the workspace cards.

Same rights as the Team WhatsApp page: a user gets their own chats and the chats of everyone below them in
Reports To. Reply time is clock time from the first unanswered message of the other side to our next message on that
chat; office hours and holidays are not taken out. A closing "ok" or "thank you" after our reply is not a wait.
"""

from html import unescape
from statistics import median

import frappe
from frappe.utils import add_days, cint, get_datetime, getdate, now_datetime, strip_html, time_diff_in_seconds

from whatsapp_erpnext import team_inbox as ti

MAX_SPAN = 186  # days one report run may cover


def period(filters, default_days=30):
	filters = filters or {}
	to_date = getdate(filters.get("to_date") or now_datetime())
	from_date = getdate(filters.get("from_date") or add_days(to_date, -default_days + 1))
	if from_date > to_date:
		frappe.throw("From Date is after To Date.")
	if (to_date - from_date).days > MAX_SPAN:
		frappe.throw(f"Choose a period of up to {MAX_SPAN} days.")
	return from_date, to_date


def plain(text):
	"""Report cells are drawn as HTML, and chat text and group names come from outside: no markup characters."""
	return (text or "").replace("<", "\u2039").replace(">", "\u203a")


def hours(seconds):
	return round(seconds / 3600.0, 2)


def collect(from_date, to_date, member=None, party_type=None):
	"""Chats with messages in the period: {"now", "names", "chats": [{id, title, kind, party_type, party_name, person,
	project, owners, received, sent, sent_by {employee: n}, replies: [(employee, seconds, at)], needs, wait_since, last_at, last_text, days}]}."""
	emps = ti._scope()
	rows = frappe.db.sql(
		f"""select type, message, message_datetime, content_type, message_id, wa_employee, wa_employee_name, chat_jid,
			wa_group, wa_sender, wa_project, wa_visible_to, link_to, link_name, contact, `from`, `to`
		from {ti.T}
		where source = %(s)s and message_datetime >= %(a)s and message_datetime < %(b)s and {ti._cond(emps)}
		order by message_datetime asc, creation asc""",
		{"s": ti.SOURCE, "a": get_datetime(from_date), "b": get_datetime(add_days(to_date, 1))}, as_dict=True)
	chats, names, seen = {}, {}, set()
	# A group message is stored once, under the member whose phone synced it first, with the real sender's name in
	# wa_sender. So in a group the sender is found by name; a sender who is not an employee gets no member row.
	by_name = {d.employee_name: d.name for d in frappe.get_all("Employee", filters={"status": "Active"},
		fields=["name", "employee_name"], limit=0)} if any(r.wa_group for r in rows) else {}
	for r in rows:
		key = ti._chat_id(r)
		if r.message_id:  # a group message can be stored once for each member who is in the group
			if (key, r.message_id) in seen:
				continue
			seen.add((key, r.message_id))
		c = chats.get(key)
		if not c:
			c = chats[key] = frappe._dict(id=key, kind="group" if r.wa_group else "direct", group=r.wa_group or "", owners=[],
				party_type=r.link_to, party=r.link_name, contact=None, project="", received=0, sent=0, replies=[],
				needs=False, wait_since=None, last_at=None, last_text="", days={}, sent_by={})
		names[r.wa_employee] = r.wa_employee_name or names.get(r.wa_employee) or r.wa_employee
		who = (by_name.get(r.wa_sender) if r.wa_sender else r.wa_employee) if r.wa_group else r.wa_employee
		if who and r.wa_group:
			names.setdefault(who, r.wa_sender)
		if r.wa_group:
			for e in (r.wa_visible_to or "").split(","):
				if e and e not in c.owners and (emps is None or e in emps):
					c.owners.append(e)
		elif not c.owners:
			c.owners = [r.wa_employee]
		day = c.days.setdefault(getdate(r.message_datetime), [0, 0])
		if r.type == "Incoming":
			c.received += 1
			day[0] += 1
			if c.needs or not ti._closing(r.message, r.content_type):
				if not c.needs:
					c.needs, c.wait_since = True, r.message_datetime
		else:
			c.sent += 1
			day[1] += 1
			c.sent_by[who] = c.sent_by.get(who, 0) + 1
			if c.needs:
				c.replies.append((who, max(0, time_diff_in_seconds(r.message_datetime, c.wait_since)), r.message_datetime))
			c.needs, c.wait_since = False, None
		if r.contact and not r.wa_group:
			c.contact = r.contact
		c.project = r.wa_project or c.project
		if r.link_to and r.link_name:
			c.party_type, c.party = r.link_to, r.link_name
		c.last_at = r.message_datetime
		c.last_text = plain(unescape(strip_html((r.message or "").replace("<br>", " "))).strip()[:140]) or f"[{r.content_type or 'message'}]"

	out = list(chats.values())
	missing = {e for c in out for e in c.owners if e not in names}
	if missing:
		names.update({d.name: d.employee_name for d in frappe.get_all("Employee", filters={"name": ["in", list(missing)]},
			fields=["name", "employee_name"], limit=0)})
	if member:
		q = member.strip().lower()
		picked = {e for e, n in names.items() if q in (e.lower(), (n or "").lower()) or q in (n or "").lower()}
		out = [c for c in out if picked & set(c.owners)]
		for c in out:
			c.only = picked
	if party_type:
		out = [c for c in out if (c.party_type or "Not linked") == party_type]
	parties, contacts = {}, set()
	for c in out:
		if c.party_type and c.party:
			parties.setdefault(c.party_type, set()).add(c.party)
		if c.contact:
			contacts.add(c.contact)
	titles = {dt: ti._titles(dt, n) for dt, n in parties.items()}
	people = {d.name: d.full_name or d.name for d in frappe.get_all("Contact", filters={"name": ["in", list(contacts)]},
		fields=["name", "full_name"], limit=0)} if contacts else {}
	for c in out:
		c.party_name = plain(titles.get(c.party_type, {}).get(c.party) or c.party)
		c.person = plain(people.get(c.contact)) if c.contact else ""
		c.title = plain(c.group) or c.party_name or c.person or c.id.split("|")[-1].split("@")[0]
		c.members = ", ".join(names.get(e) or e for e in c.owners)
	return frappe._dict(now=now_datetime(), names=names, chats=out, scope=emps)


def reply_stats(seconds):
	"""(replies, median hours, average hours, percent within one hour) of a list of reply times in seconds."""
	if not seconds:
		return 0, None, None, None
	return (len(seconds), hours(median(seconds)), hours(sum(seconds) / len(seconds)),
			round(100.0 * sum(1 for s in seconds if s <= 3600) / len(seconds), 1))


# ---------------------------------------------------------------- workspace cards (each user sees their own team)

def _card(value, fieldtype="Int"):
	return {"value": value, "fieldtype": fieldtype, "route": ["team-inbox"]}


def _now_chats():
	if not frappe.db.get_value("Employee", {"user_id": frappe.session.user}, "name") and "System Manager" not in frappe.get_roles():
		return None
	try:
		return ti.get_inbox(days=7)
	except frappe.PermissionError:
		return None


@frappe.whitelist()
def card_waiting(filters=None):
	"""Chats that wait for our reply right now (last 7 days), the user's own and their team's."""
	inbox = _now_chats()
	return _card(sum(1 for c in inbox["chats"] if c["needs"]) if inbox else 0)


@frappe.whitelist()
def card_longest_wait(filters=None):
	"""Hours the longest waiting chat has been waiting (last 7 days)."""
	inbox = _now_chats()
	waits = [time_diff_in_seconds(inbox["now"], c["wait_since"]) for c in inbox["chats"] if c["needs"]] if inbox else []
	return _card(round(max(waits) / 3600.0, 1) if waits else 0, "Float")


@frappe.whitelist()
def card_active_chats(filters=None):
	"""Chats with any message in the last 7 days."""
	inbox = _now_chats()
	return _card(len(inbox["chats"]) if inbox else 0)
