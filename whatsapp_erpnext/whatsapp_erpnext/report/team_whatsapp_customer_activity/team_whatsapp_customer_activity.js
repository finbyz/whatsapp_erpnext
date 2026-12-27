frappe.query_reports["Team WhatsApp Customer Activity"] = {
	onload(report) {
		report.page.add_inner_button(__("Open Team Inbox"), () => frappe.set_route("team-inbox"));
	},
	filters: [
		{ fieldname: "from_date", label: __("From Date"), fieldtype: "Date", default: frappe.datetime.add_days(frappe.datetime.get_today(), -29), reqd: 1 },
		{ fieldname: "to_date", label: __("To Date"), fieldtype: "Date", default: frappe.datetime.get_today(), reqd: 1 },
		{ fieldname: "party_type", label: __("Party Type"), fieldtype: "Select", options: ["", "Customer", "Lead", "Supplier", "Job Applicant", "Not linked"] },
		{ fieldname: "member", label: __("Team Member (name)"), fieldtype: "Data" },
	],
};
