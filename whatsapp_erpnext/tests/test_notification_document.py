"""Tests of the PDF sent with a WhatsApp notification. No bench, site or network needed: frappe and requests are fakes.
Run from the app folder:  python -m unittest whatsapp_erpnext.tests.test_notification_document
All names and numbers here are made up."""

import ast
import importlib.util
import json
import pathlib
import sys
import types
import unittest
from unittest.mock import MagicMock, patch

PATH = pathlib.Path(__file__).resolve().parents[1] / "whatsapp_erpnext/doc_events/notification.py"
GRAPH = "https://graph.example.com/v25.0/111"


class HTTPError(Exception):
	pass


class Doc(dict):
	def as_dict(self):
		return self


def answer(status, data):
	return types.SimpleNamespace(status_code=status, ok=status < 400, json=lambda: data)


class TestNotificationDocument(unittest.TestCase):
	def setUp(self):
		f = self.frappe = MagicMock()
		f.whitelist = lambda **_: lambda fn: fn
		f.db.sql.return_value = []
		f.get_print.return_value = b"%PDF-test"
		f.utils.escape_html = str
		self.template = types.SimpleNamespace(language_code="en_US", buttons=None)
		self.header_type = "DOCUMENT"
		self.template.get = lambda key: {"header_type": self.header_type, "template": "Dear {{1}}, {{2}}"}.get(key)
		f.db.get_value.return_value = self.template
		settings = MagicMock(url="https://graph.example.com", version="v25.0", phone_id="111")
		settings.get_password.return_value = "test-token"
		self.saved = []

		def get_doc(*args):
			if isinstance(args[0], dict):
				self.saved.append(args[0])
				return MagicMock()
			return settings

		f.get_doc = get_doc
		self.requests = types.SimpleNamespace(HTTPError=HTTPError, post=MagicMock(return_value=answer(200, {"id": "9001"})))
		self.send_message = MagicMock(return_value={"messages": [{"id": "wamid.1"}]})
		fakes = {
			"frappe": f, "requests": self.requests,
			"frappe.model": MagicMock(), "frappe.model.document": MagicMock(),
			"frappe.utils": f.utils, "frappe.utils.safe_exec": MagicMock(),
			"frappe.integrations": MagicMock(), "frappe.integrations.utils": types.SimpleNamespace(make_post_request=self.send_message),
		}
		spec = importlib.util.spec_from_file_location("notification_under_test", PATH)
		self.mod = importlib.util.module_from_spec(spec)
		with patch.dict(sys.modules, fakes):
			spec.loader.exec_module(self.mod)

		self.notification = types.SimpleNamespace(
			enabled=1, condition=None, custom_whatsapp_template="test_invoice", attach_print=1, print_format="Test Print",
			doctype="Notification", name="Test Notification", message="",
			recipients=[types.SimpleNamespace(receiver_by_document_field="contact_mobile")],
			fields=[types.SimpleNamespace(field_name="customer_name"), types.SimpleNamespace(field_name="name")],
		)
		self.doc = Doc(doctype="Sales Invoice", name="TEST/26/1", customer_name="Test Party",
					   contact_mobile="910000000001", mobile_no="910000000002")

	def send(self):
		self.mod.send_template_message(self.notification, self.doc)

	def payload(self, call=0):
		return json.loads(self.send_message.call_args_list[call].kwargs["data"])

	def header(self, components):
		return next(c for c in components if c["type"] == "header")["parameters"][0]["document"]

	def test_pdf_goes_by_media_id(self):
		self.send()
		upload = self.requests.post.call_args
		self.assertEqual(upload.args[0], f"{GRAPH}/media")
		self.assertEqual(upload.kwargs["data"], {"messaging_product": "whatsapp", "type": "application/pdf"})
		self.assertEqual(upload.kwargs["files"]["file"], ("document.pdf", b"%PDF-test", "application/pdf"))
		document = self.header(self.payload()["template"]["components"])
		self.assertEqual(document["id"], "9001")
		self.assertNotIn("link", document)
		self.assertTrue(document["filename"].startswith("TEST/26/1-") and document["filename"].endswith("-Test Party.pdf"))

	def test_no_file_is_stored_on_the_site(self):
		self.send()
		self.assertEqual([d["doctype"] for d in self.saved], ["WhatsApp Message"])
		self.frappe.enqueue.assert_not_called()

	def test_stored_message_keeps_the_media_id_for_the_retry(self):
		self.send()
		stored = ast.literal_eval(self.saved[0]["mesaage_data"])
		self.assertEqual(self.header(stored["components"])["id"], "9001")

	def test_one_upload_for_all_recipients(self):
		self.notification.recipients.append(types.SimpleNamespace(receiver_by_document_field="mobile_no"))
		self.send()
		self.assertEqual(self.requests.post.call_count, 1)
		self.assertEqual([self.payload(i)["to"] for i in (0, 1)], ["910000000001", "910000000002"])
		self.assertEqual(self.header(self.payload(1)["template"]["components"])["id"], "9001")

	def test_failed_upload_sends_nothing_and_does_not_raise(self):
		for bad in (answer(400, {"error": {"message": "Bad file"}}), answer(200, {})):
			self.requests.post.return_value = bad
			self.send()
		self.requests.post.side_effect = OSError("timeout")
		self.send()
		self.send_message.assert_not_called()
		titles = [c.kwargs.get("title") for c in self.frappe.log_error.call_args_list]
		self.assertEqual(titles, ["WhatsApp Media Upload Failed"] * 3)
		self.assertIn("Bad file", self.frappe.log_error.call_args_list[0].kwargs["message"])

	def test_template_without_document_header_uploads_nothing(self):
		self.header_type = "TEXT"
		self.send()
		self.requests.post.assert_not_called()
		self.assertEqual([c["type"] for c in self.payload()["template"]["components"]], ["body"])


if __name__ == "__main__":
	unittest.main()
