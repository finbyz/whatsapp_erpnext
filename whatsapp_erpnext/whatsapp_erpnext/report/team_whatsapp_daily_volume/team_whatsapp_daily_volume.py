"""WhatsApp messages received and sent by day, active chats and reply speed, to see busy days and trends."""

import frappe
from frappe.utils import add_days, getdate, time_diff_in_seconds

from whatsapp_erpnext import team_reports as tr


def execute(filters=None):
	filters = filters or {}
	a, b = tr.period(filters)
	data = tr.collect(a, b, member=filters.get("member"), party_type=filters.get("party_type"))
	days = {}
	for c in data.chats:
		for d, (rec, sent) in c.days.items():
			r = days.setdefault(d, frappe._dict(received=0, sent=0, chats=0, times=[]))
			r.received += rec
			r.sent += sent
			r.chats += 1
		for _e, secs, at in c.replies:
			days.setdefault(getdate(at), frappe._dict(received=0, sent=0, chats=0, times=[])).times.append(secs)
	out, d = [], a
	while d <= b:
		r = days.get(d) or frappe._dict(received=0, sent=0, chats=0, times=[])
		n, med, _avg, pct = tr.reply_stats(r.times)
		out.append({"date": d, "day": d.strftime("%a"), "received": r.received, "sent": r.sent, "chats": r.chats, "replies": n,
			"median_hours": med, "within_hour": pct})
		d = add_days(d, 1)
	columns = [
		{"label": "Date", "fieldname": "date", "fieldtype": "Date", "width": 110},
		{"label": "Day", "fieldname": "day", "fieldtype": "Data", "width": 70},
		{"label": "Messages Received", "fieldname": "received", "fieldtype": "Int", "width": 150},
		{"label": "Messages Sent", "fieldname": "sent", "fieldtype": "Int", "width": 120},
		{"label": "Active Chats", "fieldname": "chats", "fieldtype": "Int", "width": 110},
		{"label": "Replies Given", "fieldname": "replies", "fieldtype": "Int", "width": 110},
		{"label": "Median Reply (hours)", "fieldname": "median_hours", "fieldtype": "Float", "precision": 2, "width": 150},
		{"label": "Replied Within 1 Hour %", "fieldname": "within_hour", "fieldtype": "Percent", "width": 160},
	]
	chart = {"data": {"labels": [r["date"].strftime("%d %b") for r in out], "datasets": [{"name": "Received", "values": [r["received"] for r in out]},
		{"name": "Sent", "values": [r["sent"] for r in out]}]}, "type": "line", "colors": ["#1F6FEB", "#F5A524"]}
	busiest = max(out, key=lambda r: r["received"] + r["sent"]) if out else None
	summary = [
		{"label": "Received", "value": sum(r["received"] for r in out), "datatype": "Int"},
		{"label": "Sent", "value": sum(r["sent"] for r in out), "datatype": "Int"},
		{"label": "Chats", "value": len(data.chats), "datatype": "Int"},
		{"label": "Busiest Day", "value": busiest["date"].strftime("%d %b") if busiest and busiest["received"] + busiest["sent"] else "-", "datatype": "Data"},
	]
	return columns, out, None, chart, summary
