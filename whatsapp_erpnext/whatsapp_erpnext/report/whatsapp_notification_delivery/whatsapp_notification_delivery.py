"""Messages sent by ERP itself through the WhatsApp Cloud API (notifications and templates): how many went out, were delivered, read or failed."""

import frappe
from frappe.utils import add_days, get_datetime

from whatsapp_erpnext import team_reports as tr


def execute(filters=None):
	a, b = tr.period(filters)
	rows = frappe.db.sql(
		"""select ifnull(nullif(notification, ''), if(message_type = 'Template', 'Template without notification', 'Manual message')) as source_name,
			ifnull(nullif(document_name, ''), '') as document_type, lower(ifnull(status, '')) as status, count(*) as n,
			sum(if(ifnull(error_field, '') != '' or ifnull(rejection_remarks, '') != '', 1, 0)) as errors, max(creation) as last_sent
		from `tabWhatsApp Message`
		where ifnull(source, '') != 'Team WhatsApp' and type = 'Outgoing' and creation >= %s and creation < %s
		group by 1, 2, 3""", (get_datetime(a), get_datetime(add_days(b, 1))), as_dict=True)
	out = {}
	for r in rows:
		o = out.setdefault((r.source_name, r.document_type), frappe._dict(notification=r.source_name, document_type=r.document_type,
			total=0, delivered=0, read=0, failed=0, other=0, last_sent=None))
		o.total += r.n
		if r.status in ("failed", "rejected", "error") :
			o.failed += r.n
		elif r.status == "read":
			o.read += r.n
			o.delivered += r.n
		elif r.status == "delivered":
			o.delivered += r.n
		else:
			o.other += r.n
		o.last_sent = max(o.last_sent, r.last_sent) if o.last_sent else r.last_sent
	data = sorted(out.values(), key=lambda o: -o.total)
	for o in data:
		o.failed_percent = round(100.0 * o.failed / o.total, 1) if o.total else 0
	columns = [
		{"label": "Notification / Kind", "fieldname": "notification", "fieldtype": "Data", "width": 260},
		{"label": "Document Type", "fieldname": "document_type", "fieldtype": "Data", "width": 160},
		{"label": "Sent", "fieldname": "total", "fieldtype": "Int", "width": 90},
		{"label": "Delivered", "fieldname": "delivered", "fieldtype": "Int", "width": 100},
		{"label": "Read", "fieldname": "read", "fieldtype": "Int", "width": 90},
		{"label": "Failed", "fieldname": "failed", "fieldtype": "Int", "width": 90},
		{"label": "Failed %", "fieldname": "failed_percent", "fieldtype": "Percent", "width": 100},
		{"label": "Status Not Reported", "fieldname": "other", "fieldtype": "Int", "width": 160},
		{"label": "Last Sent", "fieldname": "last_sent", "fieldtype": "Datetime", "width": 160},
	]
	summary = [
		{"label": "Sent", "value": sum(o.total for o in data), "datatype": "Int"},
		{"label": "Failed", "value": sum(o.failed for o in data), "datatype": "Int", "indicator": "Red"},
	]
	return columns, data, "Status Not Reported: WhatsApp accepted the message and no delivery update was stored.", None, summary
