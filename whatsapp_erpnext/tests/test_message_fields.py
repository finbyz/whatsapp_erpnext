"""Every site must get the WhatsApp Message fields that the list, chat page, report and jobs filter on.
No bench, site or network needed. Run from the app folder:  python -m unittest whatsapp_erpnext.tests.test_message_fields"""

import importlib.util
import pathlib
import sys
import types
import unittest
from unittest.mock import MagicMock, patch

APP = pathlib.Path(__file__).resolve().parents[1]


def load(name, path, fakes):
	spec = importlib.util.spec_from_file_location(name, APP / path)
	mod = importlib.util.module_from_spec(spec)
	with patch.dict(sys.modules, fakes):
		spec.loader.exec_module(mod)
	return mod


class TestMessageFields(unittest.TestCase):
	def setUp(self):
		self.frappe = MagicMock()
		self.frappe.whitelist = lambda *a, **_: a[0] if a else (lambda fn: fn)
		self.create = MagicMock()
		self.permissions = MagicMock()
		self.fakes = {
			"frappe": self.frappe, "frappe.utils": MagicMock(), "frappe.permissions": self.permissions,
			"frappe.custom.doctype.custom_field.custom_field": types.SimpleNamespace(create_custom_fields=self.create),
		}
		self.team = load("team_whatsapp_under_test", "team_whatsapp.py", self.fakes)

	def test_install_and_patch_create_the_fields(self):
		hooks = (APP / "hooks.py").read_text(encoding="utf-8").splitlines()
		self.assertIn('after_install = "whatsapp_erpnext.team_whatsapp.create_fields"', hooks)
		self.assertIn("whatsapp_erpnext.patches.create_team_whatsapp_fields", (APP / "patches.txt").read_text().splitlines())
		mod = load("patch_under_test", "patches/create_team_whatsapp_fields.py",
				   {**self.fakes, "whatsapp_erpnext": MagicMock(), "whatsapp_erpnext.team_whatsapp": self.team})
		with patch.dict(sys.modules, self.fakes):
			mod.execute()
		self.assertIs(self.create.call_args.kwargs["update"], False)  # a site that has the fields keeps its own changes
		self.assertEqual(self.frappe.db.add_index.call_args.args[1][0], "source")
		made = {f["fieldname"] for f in self.create.call_args.args[0]["WhatsApp Message"]}
		self.assertLessEqual({"source", "wa_employee", "wa_visible_to", "wa_scope", "chat_jid", "wa_group", "wa_project"}, made)

	def test_creating_the_fields_gives_no_role_or_permission(self):
		with patch.dict(sys.modules, self.fakes):
			self.team.create_fields()
		self.permissions.add_permission.assert_not_called()
		self.permissions.update_permission_property.assert_not_called()
		self.frappe.get_doc.assert_not_called()


if __name__ == "__main__":
	unittest.main()
