"""WhatsApp chats that wait for a reply from us, longest wait first. The same list as Needs reply on the Team WhatsApp page, for print and export."""

import frappe
from frappe.utils import add_days, getdate, time_diff_in_seconds

from whatsapp_erpnext import team_reports as tr


def execute(filters=None):
	filters = filters or {}
	days = max(1, min(int(filters.get("days") or 7), 90))
	today = getdate()
	data = tr.collect(add_days(today, -days), today, member=filters.get("member"), party_type=filters.get("party_type"))
	out = []
	for c in sorted((c for c in data.chats if c.needs), key=lambda c: c.wait_since):
		secs = time_diff_in_seconds(data.now, c.wait_since)
		out.append({"chat": c.title, "kind": "Group" if c.kind == "group" else "One to one", "party_type": c.party_type or "Not linked",
			"party": c.party_name, "person": c.person, "project": c.project, "members": c.members, "waiting_since": c.wait_since,
			"waiting_hours": tr.hours(secs), "last_message": c.last_text})
	columns = [
		{"label": "Chat", "fieldname": "chat", "fieldtype": "Data", "width": 230},
		{"label": "Kind", "fieldname": "kind", "fieldtype": "Data", "width": 100},
		{"label": "Party Type", "fieldname": "party_type", "fieldtype": "Data", "width": 110},
		{"label": "Party", "fieldname": "party", "fieldtype": "Data", "width": 200},
		{"label": "Person", "fieldname": "person", "fieldtype": "Data", "width": 150},
		{"label": "Project", "fieldname": "project", "fieldtype": "Data", "width": 140},
		{"label": "On Number Of", "fieldname": "members", "fieldtype": "Data", "width": 220},
		{"label": "Waiting Since", "fieldname": "waiting_since", "fieldtype": "Datetime", "width": 160},
		{"label": "Waiting (hours)", "fieldname": "waiting_hours", "fieldtype": "Float", "precision": 1, "width": 120},
		{"label": "Last Message", "fieldname": "last_message", "fieldtype": "Data", "width": 320},
	]
	summary = [
		{"label": "Chats Waiting", "value": len(out), "datatype": "Int", "indicator": "Red" if out else "Green"},
		{"label": "Waiting Over 4 Hours", "value": sum(1 for r in out if r["waiting_hours"] > 4), "datatype": "Int", "indicator": "Orange"},
		{"label": "Waiting Over 24 Hours", "value": sum(1 for r in out if r["waiting_hours"] > 24), "datatype": "Int", "indicator": "Red"},
	]
	return columns, out, None, None, summary
