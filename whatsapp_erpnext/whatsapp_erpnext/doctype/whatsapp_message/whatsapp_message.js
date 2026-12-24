// Copyright (c) 2023, Finbyz Tech Pvt. Ltd. and contributors
// For license information, please see license.txt

function create_contact_from_chat(frm) {
	const d = new frappe.ui.Dialog({
		title: __("Create Contact"),
		fields: [
			{fieldname: "party_type", label: __("Party Type"), fieldtype: "Select", reqd: 1, default: "Customer",
				options: ["Customer", "Lead", "Supplier", "Prospect"]},
			{fieldname: "party", label: __("Party"), fieldtype: "Dynamic Link", options: "party_type", reqd: 1},
			{fieldname: "contact", label: __("Add to an existing contact"), fieldtype: "Link", options: "Contact"},
			{fieldname: "first_name", label: __("First Name"), fieldtype: "Data", depends_on: "eval:!doc.contact",
				default: frm.doc.wa_sender},
			{fieldname: "last_name", label: __("Last Name"), fieldtype: "Data", depends_on: "eval:!doc.contact"},
		],
		primary_action_label: __("Save"),
		primary_action(values) {
			frappe.call({
				method: "whatsapp_erpnext.team_whatsapp.create_contact",
				args: {name: frm.doc.name, ...values}, freeze: true,
			}).then(r => {
				d.hide();
				frappe.show_alert({message: __("{0} messages linked", [r.message.linked]), indicator: "green"});
				frm.reload_doc();
			});
		},
	});
	d.show();
}

frappe.ui.form.on('WhatsApp Message', {
	refresh: function(frm) {
		if (frm.doc.source == 'Team WhatsApp') {
			// Read-only copy from a team member's company number: show the media, no Reply/Retry
			frm.disable_form();
			if (frm.doc.attach && frm.fields_dict.media_preview) {
				frappe.call({method: "whatsapp_erpnext.team_whatsapp.preview", args: {name: frm.doc.name}})
					.then(r => frm.fields_dict.media_preview.$wrapper.html(r.message || ""));
			}
			if (frm.doc.wa_scope) {
				frm.set_intro(__("Not linked to a customer or any other record, so the team does not see it."));
			}
			if (frm.doc.wa_scope == 'Unlinked' && !frm.doc.wa_group) {
				frm.add_custom_button(__("Create Contact"), () => create_contact_from_chat(frm));
			}
			return;
		}
		if (frm.doc.type == 'Incoming'){
			frm.add_custom_button(__("Reply"), function(){
				frappe.new_doc("WhatsApp Message", {"to": frm.doc.from});

			});
		}
		if (frm.doc.status == "Failed"){
			frm.add_custom_button(__("Retry"), function(){
				frappe.call({
					method: "whatsapp_erpnext.whatsapp_erpnext.doc_events.notification.retry_message",
					args: {
						whatsapp_msg_id: frm.doc.name
					},
					
					callback: function(r){
						if (r.message){
							frappe.msgprint(r.message);
							frm.reload_doc();
						}
					}
				});
			});
		}
	}
});
