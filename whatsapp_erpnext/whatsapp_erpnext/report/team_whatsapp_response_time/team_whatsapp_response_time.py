"""How fast each team member answers on WhatsApp: replies, median and average reply time, share within one hour, what waits now."""

import frappe
from frappe.utils import add_days, getdate, time_diff_in_seconds

from whatsapp_erpnext import team_reports as tr


def execute(filters=None):
	a, b = tr.period(filters)
	data = tr.collect(a, b, party_type=(filters or {}).get("party_type"))
	rows = {}

	def row(emp):
		return rows.setdefault(emp, frappe._dict(member=data.names.get(emp) or emp, chats=0, received=0, sent=0, times=[], waiting=0, longest=0))

	def mine(emp):  # a colleague outside the user's team can be in the same group: no row for them
		return bool(emp) and (data.scope is None or emp in data.scope)

	for c in data.chats:
		for e in c.owners:
			r = row(e)
			r.chats += 1
			r.received += c.received
			if c.needs:
				r.waiting += 1
				r.longest = max(r.longest, time_diff_in_seconds(data.now, c.wait_since))
		for emp, n in c.sent_by.items():
			if mine(emp):
				row(emp).sent += n
		for emp, secs, _at in c.replies:
			if mine(emp):
				row(emp).times.append(secs)
	out, all_times = [], []
	for r in sorted(rows.values(), key=lambda r: (r.member or "").lower()):
		n, med, avg, pct = tr.reply_stats(r.times)
		all_times += r.times
		out.append({"member": r.member, "chats": r.chats, "received": r.received, "sent": r.sent, "replies": n, "median_hours": med,
			"average_hours": avg, "within_hour": pct, "waiting": r.waiting, "longest_wait": tr.hours(r.longest) if r.longest else None})
	n, med, avg, pct = tr.reply_stats(all_times)
	columns = [
		{"label": "Team Member", "fieldname": "member", "fieldtype": "Data", "width": 220},
		{"label": "Chats", "fieldname": "chats", "fieldtype": "Int", "width": 80},
		{"label": "Messages Received", "fieldname": "received", "fieldtype": "Int", "width": 140},
		{"label": "Messages Sent", "fieldname": "sent", "fieldtype": "Int", "width": 120},
		{"label": "Replies Given", "fieldname": "replies", "fieldtype": "Int", "width": 110},
		{"label": "Median Reply (hours)", "fieldname": "median_hours", "fieldtype": "Float", "precision": 2, "width": 150},
		{"label": "Average Reply (hours)", "fieldname": "average_hours", "fieldtype": "Float", "precision": 2, "width": 150},
		{"label": "Replied Within 1 Hour %", "fieldname": "within_hour", "fieldtype": "Percent", "width": 160},
		{"label": "Waiting Now", "fieldname": "waiting", "fieldtype": "Int", "width": 110},
		{"label": "Longest Wait Now (hours)", "fieldname": "longest_wait", "fieldtype": "Float", "precision": 1, "width": 170},
	]
	shown = [r for r in out if r["median_hours"] is not None]
	chart = {"data": {"labels": [r["member"].split(" ")[0] for r in shown], "datasets": [{"name": "Median reply (hours)", "values": [r["median_hours"] for r in shown]}]},
		"type": "bar", "colors": ["#1F6FEB"]} if shown else None
	summary = [
		{"label": "Replies Given", "value": n, "datatype": "Int"},
		{"label": "Median Reply (hours)", "value": med or 0, "datatype": "Float"},
		{"label": "Within 1 Hour %", "value": pct or 0, "datatype": "Percent", "indicator": "Green" if (pct or 0) >= 60 else "Orange"},
		{"label": "Chats Still Waiting", "value": sum(1 for c in data.chats if c.needs), "datatype": "Int", "indicator": "Red"},
	]
	note = "Reply time is clock time from the first unanswered message to our next message on that chat. Office hours are not taken out. A group chat counts for every member who is in it."
	return columns, out, note, chart, summary
