"""Tests of team_link.py that need no bench, no site and no network: frappe and requests are replaced by small fakes.
Run from the app folder:  python -m unittest whatsapp_erpnext.tests.test_team_link
All names and addresses here are made up."""

import datetime
import hashlib
import importlib.util
import pathlib
import re
import sys
import types
import unittest
from unittest.mock import MagicMock, patch

APP = pathlib.Path(__file__).resolve().parents[1]
PRODUCT = "https://wa.example.com"
USER = "asha@example.com"


class PermissionError_(Exception):
	pass


class Thrown(Exception):
	pass


class RequestException(Exception):
	pass


class Cache:
	"""frappe.cache with a clock that the test moves. Keeps every key and value it was ever given."""

	def __init__(self):
		self.now, self.rows, self.history = 0, {}, []

	def make_key(self, key):
		return f"site|{key}"

	def set_value(self, key, val, expires_in_sec=None):
		assert expires_in_sec, "everything here must expire"
		self.rows[self.make_key(key)] = (val, self.now + expires_in_sec)
		self.history.append((key, val))

	def get_value(self, key, expires=False):
		val, until = self.rows.get(self.make_key(key), (None, 0))
		return val if self.now < until else None

	def delete(self, key):
		return 1 if self.rows.pop(key, None) else 0

	def delete_value(self, key):
		self.delete(self.make_key(key))


def answer(status, data):
	return types.SimpleNamespace(status_code=status, json=lambda: data)


def load(name, path, fakes):
	"""Loads one file of the app with the fakes in place, and leaves the real modules as they were (safe on a bench)."""
	spec = importlib.util.spec_from_file_location(name, APP / path)
	mod = importlib.util.module_from_spec(spec)
	with patch.dict(sys.modules, fakes):
		spec.loader.exec_module(mod)
	return mod


class Base(unittest.TestCase):
	def setUp(self):
		self.settings = {"show_team_whatsapp_chats": 1, "team_whatsapp_url": PRODUCT}
		self.whitelisted, self.limits = {}, []
		f = self.frappe = MagicMock()
		f.cache = Cache()
		f.session = types.SimpleNamespace(user=USER)
		f.local = types.SimpleNamespace(response={})
		f.form_dict = {"user": "boss@example.com"}
		f.PermissionError = PermissionError_
		f.get_cached_doc = lambda *_: self.settings
		f.has_permission = MagicMock(return_value=True)
		f.utils.now_datetime = lambda: datetime.datetime(2026, 12, 30, 10)

		def throw(msg, exc=Thrown):
			raise exc(msg)

		def whitelist(**opts):
			return lambda fn: (self.whitelisted.setdefault(fn.__name__, opts), fn)[1]

		def rate_limit(**opts):
			return lambda fn: self.limits.append((fn.__name__, opts)) or fn

		f.throw, f.whitelist = throw, whitelist
		utils = types.SimpleNamespace(cint=lambda v: int(v or 0), get_url=lambda: "https://erp.example.com",
									  escape_html=str, get_datetime=str, getdate=str,
									  strip_html=lambda s: re.sub(r"<[^>]*>", "", s))
		self.requests = types.SimpleNamespace(RequestException=RequestException, request=self.product)
		self.fakes = {"frappe": f, "frappe.utils": utils, "requests": self.requests,
					  "frappe.rate_limiter": types.SimpleNamespace(rate_limit=rate_limit)}
		self.link = load("team_link_under_test", "team_link.py", self.fakes)

		# the fake product
		self.calls, self.tokens, self.valid = [], 0, set()
		self.confirmed = []
		self.thread = {"linked": True, "party": "Test Party", "count": 1, "more": False, "open_url": PRODUCT + "/c/1",
					   "messages": [{"id": "1", "at": "2026-12-29T10:00:00Z", "direction": "in", "text": "secret words",
									 "type": "text", "member": "Asha", "sender": "Ravi", "chat": "Ravi", "group": False, "has_file": False}]}
		self.fail = None

	def product(self, method, url, **kw):
		self.calls.append((method, url, kw))
		if self.fail:
			return self.fail(method, url)
		if url.endswith("/hello"):
			self.nonce = kw["json"]["nonce"]
			self.confirmed.append(self.link.confirm(self.nonce)["ok"])
			self.tokens += 1
			token = f"twl_{self.tokens}"
			self.valid = {token}
			return answer(200, {"token": token, "expires_in": 3600})
		if kw["headers"]["Authorization"].removeprefix("Bearer ") not in self.valid:
			return answer(401, {})
		return answer(200, self.thread)

	def count(self, part):
		return sum(part in url for _, url, _ in self.calls)


class TestConfirm(Base):
	def wait_for(self, nonce):
		h = hashlib.sha256(nonce.encode()).hexdigest()
		self.frappe.cache.set_value(f"team_link_nonce:{h}", h, expires_in_sec=60)

	def test_yes_once_only(self):
		self.wait_for("n" * 43)
		self.assertEqual(self.link.confirm("n" * 43), {"ok": True})
		self.assertIs(self.frappe.local.response["ok"], True)
		self.assertEqual(self.link.confirm("n" * 43), {"ok": False})
		self.assertIs(self.frappe.local.response["ok"], False)

	def test_only_one_of_two_calls_at_the_same_moment(self):
		self.wait_for("n" * 43)
		self.frappe.cache.delete = lambda key: 0  # the other call deleted it between our read and our delete
		self.assertEqual(self.link.confirm("n" * 43), {"ok": False})

	def test_expired_after_a_minute(self):
		self.wait_for("n" * 43)
		self.frappe.cache.now = 60
		self.assertEqual(self.link.confirm("n" * 43), {"ok": False})

	def test_wrong_input(self):
		self.wait_for("n" * 43)
		for bad in (None, "", "n" * 42, "x" * 43, "n" * 5000, ["n" * 43], 5):
			self.assertEqual(self.link.confirm(bad), {"ok": False})

	def test_open_to_guests_by_get_and_rate_limited(self):
		self.assertEqual(self.whitelisted["confirm"], {"allow_guest": True, "methods": ["GET"]})
		self.assertEqual(self.limits, [("confirm", {"limit": 30, "seconds": 60})])
		for name in ("party_thread", "party_summary"):
			self.assertNotIn("allow_guest", self.whitelisted[name])


class TestClient(Base):
	def test_hello_then_thread(self):
		out = self.link.party_thread("Customer", "Test Party")
		self.assertEqual((out["available"], out["linked"], out["messages"][0]["text"]), (True, True, "secret words"))
		self.assertEqual(self.confirmed, [True])
		self.assertGreaterEqual(len(self.nonce), 43)
		self.assertEqual(self.link.confirm(self.nonce), {"ok": False})
		for _, url, kw in self.calls:
			self.assertTrue(url.startswith(PRODUCT + "/api/erplink/"))
			self.assertEqual((kw["timeout"], kw["allow_redirects"]), (8, False))

	def test_the_nonce_itself_and_message_text_are_never_kept(self):
		self.link.party_thread("Customer", "Test Party")
		kept = repr(self.frappe.cache.history)
		self.assertNotIn(self.nonce, kept)
		self.assertNotIn("secret words", kept)
		self.frappe.get_doc.assert_not_called()
		self.assertEqual(self.frappe.db.mock_calls, [])

	def test_unused_nonce_is_forgotten(self):
		self.fail = lambda *_: answer(500, {})
		self.link.party_thread("Customer", "Test Party")
		self.assertEqual([k for k in self.frappe.cache.rows if "nonce" in k], [])

	def test_token_is_used_again_until_shortly_before_it_ends(self):
		self.link.party_thread("Customer", "Test Party")
		self.frappe.cache.now = 3400
		self.link.party_summary("Lead", "Test Lead")
		self.assertEqual(self.count("/hello"), 1)
		self.frappe.cache.now = 3500
		self.link.party_thread("Customer", "Test Party")
		self.assertEqual(self.count("/hello"), 2)

	def test_token_is_not_used_for_another_address(self):
		self.link.party_thread("Customer", "Test Party")
		self.settings["team_whatsapp_url"] = "https://other.example.com"
		self.link.party_thread("Customer", "Test Party")
		self.assertEqual(self.count("https://other.example.com/api/erplink/hello"), 1)

	def test_401_one_fresh_hello_and_one_retry(self):
		self.link.party_thread("Customer", "Test Party")
		self.valid = set()
		self.assertTrue(self.link.party_thread("Customer", "Test Party")["available"])
		self.assertEqual((self.count("/hello"), self.count("/thread")), (2, 3))

	def test_401_again_gives_up(self):
		good = self.product

		def refuse(method, url, **kw):
			r = good(method, url, **kw)
			return r if url.endswith("/hello") else answer(401, {})

		self.requests.request = refuse
		self.assertFalse(self.link.party_thread("Customer", "Test Party")["available"])
		self.assertEqual((self.count("/hello"), self.count("/thread")), (2, 2))

	def test_product_down_is_a_short_message_and_a_pause(self):
		def down(*_):
			raise RequestException(f"refused for {USER}")

		self.fail = down
		for _ in range(3):
			self.assertEqual(self.link.party_thread("Customer", "Test Party"),
							 {"available": False, "message": self.link.UNAVAILABLE})
		self.assertEqual(len(self.calls), 1)
		self.assertNotIn(USER, repr(self.frappe.logger.mock_calls))
		self.fail, self.frappe.cache.now = None, 31
		self.assertTrue(self.link.party_thread("Customer", "Test Party")["available"])

	def test_strange_answers(self):
		for bad in (answer(302, {}), answer(200, []), answer(200, {"linked": "yes"}), answer(200, {"token": "x"})):
			self.fail = lambda *_, bad=bad: bad
			self.frappe.cache.rows.clear()
			self.assertFalse(self.link.party_thread("Customer", "Test Party")["available"])

	def test_a_problem_with_one_record_does_not_pause_the_others(self):
		self.link.party_thread("Customer", "Test Party")
		self.fail = lambda *_: answer(404, {})
		self.assertFalse(self.link.party_thread("Customer", "Odd Party")["available"])
		self.fail = None
		self.assertTrue(self.link.party_thread("Customer", "Test Party")["available"])

	def test_only_a_link_to_the_product_is_passed_on(self):
		for bad in ("javascript:alert(1)", "https://wa.example.com.evil.example/", "http://wa.example.com/c", None, 5):
			self.thread["open_url"] = bad
			self.assertEqual(self.link.party_thread("Customer", "Test Party")["open_url"], "")

	def test_not_linked_passes_nothing_else(self):
		self.thread["linked"] = False
		self.assertEqual(self.link.party_thread("Customer", "Test Party"), {"available": True, "linked": False})


class TestAccess(Base):
	def test_no_read_permission_no_call(self):
		self.frappe.has_permission.return_value = False
		for fn in (self.link.party_thread, self.link.party_summary):
			with self.assertRaises(PermissionError_):
				fn("Customer", "Test Party")
		self.assertEqual(self.calls, [])
		self.frappe.has_permission.assert_called_with("Customer", "read", "Test Party")

	def test_other_document_types_and_empty_names(self):
		for doctype in ("User", "Salary Slip", "Contact", None):
			with self.assertRaises(Thrown):
				self.link.party_thread(doctype, "x")
		with self.assertRaises(PermissionError_):
			self.link.party_thread("Customer", "")
		self.assertEqual(self.calls, [])

	def test_user_is_always_the_session_user(self):
		self.link.party_thread("Customer", "Test Party", before="2026-12-29T10:00:00Z", before_id="m1")
		self.link.party_summary("Customer", "Test Party")
		asked = [kw["json"] for _, url, kw in self.calls if "/hello" not in url]
		self.assertEqual([p["user"] for p in asked], [USER, USER])
		self.assertEqual(asked[0], {"doctype": "Customer", "name": "Test Party", "user": USER, "limit": 50,
									"before": "2026-12-29T10:00:00Z", "before_id": "m1"})
		for method, url, kw in self.calls:
			self.assertEqual((method, "?" in url, "params" in kw), ("POST", False, False))
		with self.assertRaises(TypeError):
			self.link.party_thread("Customer", "Test Party", user="boss@example.com")

	def test_before_must_be_a_time(self):
		for bad in ("yesterday", "2026-12-29T10:00:00Z&user=boss@example.com", ["2026"]):
			with self.assertRaises(Thrown):
				self.link.party_thread("Customer", "Test Party", before=bad)
		for args in ({"before_id": "m1"}, {"before": "2026-12-29T10:00:00Z", "before_id": ["m1"]},
					 {"before": "2026-12-29T10:00:00Z", "before_id": "m" * 201}):
			with self.assertRaises(Thrown):
				self.link.party_thread("Customer", "Test Party", **args)
		self.assertEqual(self.calls, [])


class TestSwitch(Base):
	def test_off_asks_nothing(self):
		for off in ({}, {"show_team_whatsapp_chats": 0, "team_whatsapp_url": PRODUCT}, {"show_team_whatsapp_chats": 1}):
			self.settings = off
			self.assertFalse(self.link.is_live("Customer"))
			self.assertFalse(self.link.party_thread("Customer", "Test Party")["available"])
		self.assertEqual(self.calls, [])

	def test_address(self):
		self.assertEqual(self.link.clean_address(" https://wa.example.com/ "), PRODUCT)
		self.assertEqual(self.link.clean_address("https://wa.example.com:8443"), "https://wa.example.com:8443")
		for bad in ("http://wa.example.com", "wa.example.com", "https://a:b@wa.example.com", "https://wa.example.com/x",
					"https://wa.example.com?x=1", "https://", "https://wa.example.com:port", None):
			self.assertEqual(self.link.clean_address(bad), "")

	def test_timeline(self):
		pkg = types.ModuleType("whatsapp_erpnext")
		pkg.team_link = self.link
		fakes = {**self.fakes, "whatsapp_erpnext": pkg, "whatsapp_erpnext.team_link": self.link}
		tw = load("team_whatsapp_under_test", "team_whatsapp.py", fakes)
		tw.chain_employees = MagicMock(return_value=set())
		with patch.dict(sys.modules, fakes):
			for doctype in ("Customer", "Lead", "Supplier", "Job Applicant"):
				cards = tw.timeline(doctype, "x")
				self.assertEqual(len(cards), 1)
				self.assertIn("team-wa-live", cards[0]["content"])
			tw.chain_employees.reset_mock()
			for doctype in ("Prospect", "Contact", "Project"):
				self.assertEqual(tw.timeline(doctype, "x"), [])
			self.assertEqual(tw.chain_employees.call_count, 3)
			self.settings = {}
			self.assertEqual(tw.timeline("Customer", "x"), [])
			self.assertEqual(tw.chain_employees.call_count, 4)
			# the stored cards are the same with the switch on or off
			tw.chain_employees.return_value = {"EMP-TEST"}
			tw._member_condition, tw.escape_html = lambda emps: "1=1", str
			row = MagicMock(wa_group=None, wa_employee="EMP-TEST", wa_employee_name="Asha", type="Incoming", contact="Ravi",
							message="stored words", attach=None, date="2026-12-01")
			self.frappe.db.sql.return_value = [row]
			stored = tw.timeline("Customer", "x")
			self.assertIn("stored words", stored[0]["content"])
			self.settings = {"show_team_whatsapp_chats": 1, "team_whatsapp_url": PRODUCT}
			both = tw.timeline("Customer", "x")
			self.assertIn("team-wa-live", both[0]["content"])
			self.assertEqual(repr(both[1:]), repr(stored))
		self.assertEqual(self.calls, [])


class TestSettings(Base):
	def save(self, new, old=None, roles=("WhatsApp Manager",)):
		self.frappe.get_roles = lambda: list(roles)
		pkg = types.ModuleType("whatsapp_erpnext")
		document = types.SimpleNamespace(Document=type("Document", (), {"get": lambda self, key: getattr(self, key, None)}))
		mod = load("settings_under_test", "whatsapp_erpnext/doctype/whatsapp_settings/whatsapp_settings.py", {
			**self.fakes, "frappe.model": types.ModuleType("frappe.model"), "frappe.model.document": document,
			"whatsapp_erpnext": pkg, "whatsapp_erpnext.team_link": self.link})
		doc = mod.WhatsAppSettings()
		doc.show_team_whatsapp_chats = new.get("show_team_whatsapp_chats")
		doc.team_whatsapp_url = new.get("team_whatsapp_url")
		if "claude_uses_team_whatsapp" in new:  # before the migrate the field is not there at all
			doc.claude_uses_team_whatsapp = new["claude_uses_team_whatsapp"]
		doc.get_doc_before_save = lambda: old
		doc.validate()
		return doc

	def test_only_a_system_manager_changes_it(self):
		on = {"show_team_whatsapp_chats": 1, "team_whatsapp_url": PRODUCT}
		self.assertEqual(self.save({**on, "team_whatsapp_url": PRODUCT + "/"}, roles=["System Manager"]).team_whatsapp_url, PRODUCT)
		for new, old in ((on, {}), ({}, on), ({**on, "team_whatsapp_url": "https://other.example.com"}, on)):
			with self.assertRaises(PermissionError_):
				self.save(new, old)

	def test_a_whatsapp_manager_can_still_save_the_rest(self):
		on = {"show_team_whatsapp_chats": 1, "team_whatsapp_url": PRODUCT}
		self.save(on, on)
		self.save({"show_team_whatsapp_chats": 0, "team_whatsapp_url": ""}, {"show_team_whatsapp_chats": None})

	def test_claude_switch(self):
		on = {"show_team_whatsapp_chats": 1, "team_whatsapp_url": PRODUCT}
		claude = {**on, "claude_uses_team_whatsapp": 1}
		for new, old in ((claude, on), (on, claude), ({**on, "claude_uses_team_whatsapp": 0}, claude)):
			with self.assertRaises(PermissionError_):
				self.save(new, old)
		self.save(claude, claude)
		self.save({**on, "claude_uses_team_whatsapp": 0}, on)
		self.assertEqual(self.save(claude, on, ["System Manager"]).claude_uses_team_whatsapp, 1)
		off = self.save({**claude, "show_team_whatsapp_chats": 0}, claude, ["System Manager"])
		self.assertEqual(off.claude_uses_team_whatsapp, 0)

	def test_address_is_needed_and_https(self):
		for bad in ({"show_team_whatsapp_chats": 1}, {"team_whatsapp_url": "http://wa.example.com"}):
			with self.assertRaises(Thrown):
				self.save(bad, roles=["System Manager"])


if __name__ == "__main__":
	unittest.main()
