"""WhatsApp activity by customer, lead, supplier or applicant: how much we talk, who talks to them, how fast we answer, who has gone quiet."""

import frappe
from frappe.utils import add_days, getdate, time_diff_in_seconds

from whatsapp_erpnext import team_reports as tr


def execute(filters=None):
	filters = filters or {}
	a, b = tr.period(filters)
	data = tr.collect(a, b, member=filters.get("member"), party_type=filters.get("party_type"))
	rows = {}
	for c in data.chats:
		key = (c.party_type or "Not linked", c.party_name or c.title)
		r = rows.setdefault(key, frappe._dict(chats=0, received=0, sent=0, times=[], members=set(), waiting=0, last=None))
		r.chats += 1
		r.received += c.received
		r.sent += c.sent
		r.times += [s for _e, s, _at in c.replies]
		r.members.update(data.names.get(e) or e for e in c.owners)
		r.waiting += 1 if c.needs else 0
		r.last = max(r.last, c.last_at) if r.last else c.last_at
	out = []
	for (ptype, party), r in rows.items():
		n, med, _avg, pct = tr.reply_stats(r.times)
		out.append({"party_type": ptype, "party": party, "chats": r.chats, "received": r.received, "sent": r.sent,
			"members": ", ".join(sorted(r.members)), "people": len(r.members), "median_hours": med, "within_hour": pct,
			"waiting": r.waiting, "last_message": r.last, "quiet_days": (getdate(data.now) - getdate(r.last)).days})
	out.sort(key=lambda r: -(r["received"] + r["sent"]))
	columns = [
		{"label": "Party Type", "fieldname": "party_type", "fieldtype": "Data", "width": 110},
		{"label": "Party", "fieldname": "party", "fieldtype": "Data", "width": 260},
		{"label": "Chats", "fieldname": "chats", "fieldtype": "Int", "width": 70},
		{"label": "Received", "fieldname": "received", "fieldtype": "Int", "width": 90},
		{"label": "Sent", "fieldname": "sent", "fieldtype": "Int", "width": 80},
		{"label": "Team Members", "fieldname": "people", "fieldtype": "Int", "width": 120},
		{"label": "Who Talks To Them", "fieldname": "members", "fieldtype": "Data", "width": 260},
		{"label": "Median Reply (hours)", "fieldname": "median_hours", "fieldtype": "Float", "precision": 2, "width": 150},
		{"label": "Replied Within 1 Hour %", "fieldname": "within_hour", "fieldtype": "Percent", "width": 160},
		{"label": "Chats Waiting", "fieldname": "waiting", "fieldtype": "Int", "width": 110},
		{"label": "Last Message", "fieldname": "last_message", "fieldtype": "Datetime", "width": 160},
		{"label": "Quiet For (days)", "fieldname": "quiet_days", "fieldtype": "Int", "width": 120},
	]
	top = out[:10]
	chart = {"data": {"labels": [r["party"][:22] for r in top], "datasets": [{"name": "Received", "values": [r["received"] for r in top]},
		{"name": "Sent", "values": [r["sent"] for r in top]}]}, "type": "bar", "barOptions": {"stacked": 1}, "colors": ["#1F6FEB", "#F5A524"]} if top else None
	summary = [
		{"label": "Parties", "value": len(out), "datatype": "Int"},
		{"label": "Messages", "value": sum(r["received"] + r["sent"] for r in out), "datatype": "Int"},
		{"label": "With a Chat Waiting", "value": sum(1 for r in out if r["waiting"]), "datatype": "Int", "indicator": "Red"},
	]
	return columns, out, None, chart, summary
