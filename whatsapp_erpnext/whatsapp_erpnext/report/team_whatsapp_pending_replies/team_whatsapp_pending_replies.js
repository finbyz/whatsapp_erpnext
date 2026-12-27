frappe.query_reports["Team WhatsApp Pending Replies"] = {
	onload(report) {
		report.page.add_inner_button(__("Open Team Inbox"), () => frappe.set_route("team-inbox"));
	},
	filters: [
		{ fieldname: "days", label: __("Look Back (days)"), fieldtype: "Int", default: 7, reqd: 1 },
		{ fieldname: "member", label: __("Team Member (name)"), fieldtype: "Data" },
		{ fieldname: "party_type", label: __("Party Type"), fieldtype: "Select", options: ["", "Customer", "Lead", "Supplier", "Job Applicant", "Not linked"] },
	],
};
