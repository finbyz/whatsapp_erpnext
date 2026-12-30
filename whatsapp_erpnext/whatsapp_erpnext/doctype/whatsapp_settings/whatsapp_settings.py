# Copyright (c) 2023, Finbyz Tech Pvt. Ltd. and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document
from frappe.utils import cint

from whatsapp_erpnext.team_link import clean_address


class WhatsAppSettings(Document):
	def validate(self):
		self.check_team_whatsapp()

	def check_team_whatsapp(self):
		"""The host at this address is trusted to read chats in the name of this site, so a WhatsApp Manager may not set it."""
		if self.team_whatsapp_url:
			address = clean_address(self.team_whatsapp_url)
			if not address:
				frappe.throw("Team WhatsApp Address must be a plain https address, like https://team-whatsapp.example.com")
			self.team_whatsapp_url = address
		if self.show_team_whatsapp_chats and not self.team_whatsapp_url:
			frappe.throw("Enter the Team WhatsApp Address first.")
		if self.get("claude_uses_team_whatsapp") and not self.show_team_whatsapp_chats:
			self.claude_uses_team_whatsapp = 0  # its box is hidden then, so it must not come back on by itself later
		# compared here, not with has_value_changed: a field that was never saved is None there and 0 on the form
		old = self.get_doc_before_save() or {}
		changed = (cint(self.show_team_whatsapp_chats) != cint(old.get("show_team_whatsapp_chats"))
				   or cint(self.get("claude_uses_team_whatsapp")) != cint(old.get("claude_uses_team_whatsapp"))
				   or (self.team_whatsapp_url or "") != (old.get("team_whatsapp_url") or ""))
		if changed and "System Manager" not in frappe.get_roles():
			frappe.throw("Only a System Manager can change the Team WhatsApp settings.", frappe.PermissionError)
