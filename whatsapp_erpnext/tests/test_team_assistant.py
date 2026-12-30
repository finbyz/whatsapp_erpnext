"""Tests of the switch "Claude uses Team WhatsApp" (team_assistant.py and team_link.assistant), with the fakes of test_team_link.py.
Run from the app folder:  python -m unittest whatsapp_erpnext.tests.test_team_assistant
All names and addresses here are made up."""

import types
import unittest
from unittest.mock import MagicMock, patch

from whatsapp_erpnext.tests import test_team_link as base
from whatsapp_erpnext.tests.test_team_link import PRODUCT, USER, PermissionError_, RequestException, Thrown, answer

READS = {
	"accounts": ("whatsapp_accounts", {}, {}),
	"pending_replies": ("whatsapp_pending_replies", {"account": "me", "days": "14"}, {"account": "me", "days": 14}),
	"find_chat": ("whatsapp_find_chat", {"query": "Test Party", "account": 7, "days": "30"}, {"query": "Test Party", "account": 7, "days": 30}),
	"read_chat": ("whatsapp_read_chat", {"chat_id": "d|7|x", "limit": "20", "before": " 2026-12-01 ", "before_id": "12"},
				  {"chat_id": "d|7|x", "limit": 20, "before": "2026-12-01", "before_id": 12}),
}
SENDS = {
	"send_message": ("whatsapp_send_message", {"chat_id": "d|7|x", "text": "secret words", "from_account": "Asha"},
					 {"chat_id": "d|7|x", "text": "secret words", "from_account": "Asha"}),
	"send_new_chat": ("whatsapp_send_new_chat", {"to": "Ravi", "text": "secret words", "from_account": "Asha"},
					  {"to": "Ravi", "text": "secret words", "from_account": "Asha"}),
}
TOOLS = {**READS, **SENDS}


class Base(base.Base):
	def setUp(self):
		super().setUp()
		self.settings["claude_uses_team_whatsapp"] = 1
		self.thread = {"anything": ["as", "it", "is"]}
		self.fakes["frappe.utils"].now_datetime = self.frappe.utils.now_datetime
		self.fakes["frappe.utils"].time_diff_in_seconds = lambda a, b: (a - b).total_seconds()
		self.ti = MagicMock(MAX_DAYS=90, MAX_CHARS=4000, LINKED_ONLY=())
		pkg = types.ModuleType("whatsapp_erpnext")
		pkg.team_inbox, pkg.team_link = self.ti, self.link
		self.claude = base.load("team_assistant_under_test", "team_assistant.py", {
			**self.fakes, "whatsapp_erpnext": pkg, "whatsapp_erpnext.team_inbox": self.ti, "whatsapp_erpnext.team_link": self.link})

	def ask(self, tool):
		name, given, _ = TOOLS[tool]
		return getattr(self.claude, name)(**given)

	def refused(self, tool, error=Thrown):
		with self.assertRaises(error) as e:
			self.ask(tool)
		return str(e.exception)

	def asked(self):
		return [(url, kw) for _, url, kw in self.calls if "/assistant/" in url]

	def after_hello(self, reply):
		"""The hello works, the tool gets this reply (an answer, or an error to raise)."""
		good = self.product

		def product(method, url, **kw):
			r = good(method, url, **kw)
			if url.endswith("/hello"):
				return r
			if isinstance(reply, Exception):
				raise reply
			return reply

		self.requests.request = product


class TestForward(Base):
	def test_each_tool_with_the_session_user(self):
		for tool, (_, _, args) in TOOLS.items():
			self.calls.clear()
			self.assertEqual(self.ask(tool), self.thread)
			[(url, kw)] = self.asked()
			self.assertEqual(url, f"{PRODUCT}/api/erplink/assistant/{tool}")
			self.assertEqual(kw["json"], {"user": USER, "args": args})
			self.assertEqual(kw["headers"], {"Authorization": "Bearer twl_1"})
			self.assertEqual((kw["timeout"], kw["allow_redirects"]), (45 if tool in SENDS else 8, False))
		self.assertEqual(self.tokens, 1)
		self.assertEqual(self.ti.mock_calls, [])

	def test_empty_arguments_are_left_out(self):
		self.claude.whatsapp_pending_replies()
		self.claude.whatsapp_find_chat("Test Party")
		self.claude.whatsapp_read_chat("d|7|x")
		self.claude.whatsapp_send_message("d|7|x", "hi")
		self.claude.whatsapp_send_new_chat("Ravi", "hi")
		self.assertEqual([kw["json"]["args"] for _, kw in self.asked()], [
			{"days": 7}, {"query": "Test Party", "days": 90}, {"chat_id": "d|7|x", "limit": 30}, {"chat_id": "d|7|x", "text": "hi"},
			{"to": "Ravi", "text": "hi"}])

	def test_no_user_from_an_argument(self):
		for name, given, _ in TOOLS.values():
			with self.assertRaises(TypeError):
				getattr(self.claude, name)(**given, user="boss@example.com")
		self.assertEqual(self.calls, [])

	def test_older_messages(self):
		for given, args in (({"before": "2026-12-01T10:00:00Z"}, {"before": "2026-12-01T10:00:00Z"}), ({"before_id": 12}, {"before_id": 12}),
							({"before": self.frappe.utils.now_datetime()}, {"before": "2026-12-30 10:00:00"}), ({"before": "", "before_id": ""}, {})):
			self.calls.clear()
			self.claude.whatsapp_read_chat("d|7|x", **given)
			self.assertEqual(self.asked()[0][1]["json"]["args"], {"chat_id": "d|7|x", "limit": 30, **args})

	def test_a_wrong_before_id_is_refused_not_ignored(self):
		for bad in ("abc", "12x", 0, "0", -5, 1.5, True, [12], "9" * 40):
			with self.assertRaises(Thrown):
				self.claude.whatsapp_read_chat("d|7|x", before_id=bad)
		self.assertEqual(self.calls, [])

	def test_days_of_find_chat_stay_within_1_and_90(self):
		for days, sent in ((1, 1), (90, 90), (500, 90), (-3, 1), (0, 90), (None, 90)):
			self.calls.clear()
			self.claude.whatsapp_find_chat("Test Party", days=days)
			self.assertEqual(self.asked()[0][1]["json"]["args"]["days"], sent)

	def test_guest(self):
		for user in ("Guest", None):
			self.frappe.session.user = user
			for tool in TOOLS:
				self.assertEqual(self.refused(tool, PermissionError_), self.link.SIGN_IN)
		self.assertEqual(self.calls, [])

	def test_whitelisted_as_before(self):
		for tool, (name, _, _) in TOOLS.items():
			self.assertEqual(self.whitelisted[name], {"methods": ["POST"]} if tool in SENDS else {})
		self.assertNotIn("assistant", self.whitelisted)


class TestProblems(Base):
	def test_401_one_fresh_hello_and_one_retry(self):
		for tool in TOOLS:
			self.ask(tool)
			self.calls.clear()
			self.valid = set()
			self.assertEqual(self.ask(tool), self.thread)
			self.assertEqual((self.count("/hello"), len(self.asked())), (1, 2))

	def test_401_again_gives_up(self):
		self.after_hello(answer(401, {}))
		self.assertEqual(self.refused("send_message"), self.link.NOT_SENT)
		self.assertEqual((self.count("/hello"), len(self.asked())), (2, 2))

	def test_404_is_switched_off(self):
		self.after_hello(answer(404, {"error": "Not found"}))
		for tool in TOOLS:
			self.assertEqual(self.refused(tool), self.link.CLAUDE_OFF)
		self.assertEqual(len(self.asked()), len(TOOLS))

	def test_403(self):
		self.after_hello(answer(403, {}))
		self.assertEqual(self.refused("accounts", PermissionError_), self.link.UNKNOWN_USER)
		self.after_hello(answer(403, {"error": "You cannot send on <b>this</b> chat."}))
		self.assertEqual(self.refused("send_message", PermissionError_), "You cannot send on this chat.")

	def test_other_refusals_in_the_words_of_the_product(self):
		for status in (400, 422, 429):
			self.after_hello(answer(status, {"error": "More than one account matches 'A'."}))
			self.assertEqual(self.refused("find_chat"), "More than one account matches 'A'.")
		for odd in ({}, {"error": ["x"]}, None):
			self.after_hello(answer(400, odd))
			self.assertEqual(self.refused("find_chat"), "Team WhatsApp did not accept this (400).")

	def test_read_timeout_message_and_pause(self):
		self.after_hello(RequestException("late"))
		self.assertEqual(self.refused("accounts"), self.link.NOT_REACHABLE)
		self.assertEqual(self.refused("find_chat"), self.link.NOT_REACHABLE)
		self.assertEqual(self.refused("send_message"), self.link.NOT_SENT)
		self.assertEqual(self.link.party_thread("Customer", "Test Party")["message"], self.link.UNAVAILABLE)
		self.assertEqual(len(self.asked()), 1)
		self.requests.request, self.frappe.cache.now = self.product, 31
		self.assertEqual(self.ask("accounts"), self.thread)

	def test_a_send_that_may_have_gone_out_is_never_tried_again(self):
		for reply in (RequestException("late"), answer(500, {}), answer(502, {"error": "x"}), answer(504, None),
					  answer(200, {}), answer(200, None), answer(302, {})):
			for tool in SENDS:
				self.calls.clear()
				self.frappe.cache.rows.clear()
				self.after_hello(reply)
				self.assertEqual(self.refused(tool), self.link.MAYBE_SENT)
				self.assertEqual(len(self.asked()), 1)

	def test_a_send_that_never_left(self):
		def down(*_):
			raise RequestException("refused")

		self.fail = down
		self.assertEqual(self.refused("send_message"), self.link.NOT_SENT)
		self.assertEqual(self.asked(), [])

	def test_a_hello_that_is_refused_is_not_called_unreachable(self):
		"""Both switches off there: the token has ended (401) and the new hello gets a 404."""
		self.ask("accounts")
		self.calls.clear()
		self.valid, self.fail = set(), lambda method, url: answer(404 if url.endswith("/hello") else 401, {"error": "x"})
		self.assertEqual(self.refused("accounts"), self.link.NOT_ACCEPTED)
		self.assertEqual((self.count("/hello"), len(self.asked())), (1, 1))
		self.assertEqual(self.refused("find_chat"), self.link.NOT_ACCEPTED)  # in the pause too
		self.assertEqual(self.refused("send_message"), self.link.NOT_ACCEPTED + " The message was not sent.")
		self.assertEqual(self.link.party_thread("Customer", "Test Party")["message"], self.link.UNAVAILABLE)
		self.assertEqual(self.count("/hello"), 1)
		self.frappe.cache.now = 31
		self.assertEqual(self.refused("send_message"), self.link.NOT_ACCEPTED + " The message was not sent.")

	def test_whatsapp_not_answering_the_product_is_no_pause(self):
		self.after_hello(answer(502, {"error": "Could not reach WhatsApp."}))
		self.refused("send_message")
		self.requests.request = self.product
		self.assertEqual(self.ask("read_chat"), self.thread)

	def test_nothing_private_in_cache_or_log(self):
		self.ask("send_message")
		self.after_hello(RequestException(f"late for {USER}"))
		self.refused("send_new_chat")
		kept = repr(self.frappe.cache.history) + repr(self.frappe.logger.mock_calls)
		for private in ("secret words", USER, "Ravi"):
			self.assertNotIn(private, kept)


class TestOff(Base):
	def old_way(self):
		"""Every tool on the old way, with a small inbox, and what came back."""
		self.ti.reset_mock()
		now = self.frappe.utils.now_datetime()
		member = {"id": "EMP-1", "name": "Asha", "num": "0001", "role": "", "linked": 1, "parent": None}
		chat = {"id": "d|7|x", "group": "", "party_name": "Test Party", "contact_name": "Ravi", "kind": "direct", "party_type": "Customer",
				"project": "", "party": "", "owners": ["EMP-1"], "needs": True, "wait_since": now, "new_count": 1, "last_dir": "in",
				"last_sender": "", "last_text": "hello", "last_kind": "text", "last_at": now}
		self.ti.get_inbox.return_value = {"me": "EMP-1", "members": [member], "chats": [chat], "now": now, "days": 14}
		self.ti.get_thread.return_value = {"messages": [], "has_more": False}
		self.ti._senders.return_value = ([{"emp": "EMP-1", "name": "Asha", "num": "0001", "me": True, "owner": True}], None)
		self.ti.send_reply.return_value = {"name": "MSG-1"}
		self.ti._gateway.return_value = {"message_id": "M1"}
		self.ti.last10 = lambda v: v
		self.frappe.db.get_value.return_value = "EMP-1"
		self.frappe.get_all.return_value = [types.SimpleNamespace(name="EMP-1", employee_name="Asha", user_id=USER, custom_company_mobile="0001")]
		with patch.object(self.claude, "_recipient", lambda to: ("Ravi", "0000000002")):
			return [
				self.claude.whatsapp_accounts(), self.claude.whatsapp_pending_replies("me", 14), self.claude.whatsapp_find_chat("test", days=30),
				self.claude.whatsapp_read_chat("d|7|x", 20, before="2026-12-01"), self.claude.whatsapp_send_message("d|7|x", "hi", "Asha"),
				self.claude.whatsapp_send_new_chat("Ravi", "hi", "Asha")]

	def test_the_old_way_is_untouched(self):
		on = {"show_team_whatsapp_chats": 1, "team_whatsapp_url": PRODUCT, "claude_uses_team_whatsapp": 1}
		for off in ({}, {**on, "claude_uses_team_whatsapp": 0}, {**on, "show_team_whatsapp_chats": 0}, {**on, "team_whatsapp_url": ""},
					{k: v for k, v in on.items() if k != "claude_uses_team_whatsapp"}):
			self.settings = off
			accounts, pending, found, read, sent, new = self.old_way()
			self.assertEqual(accounts["accounts"][0]["waiting_for_reply"], 1)
			self.assertEqual((pending["waiting"], pending["account"], found["found"]), (1, "Asha", 1))
			self.assertEqual(read["can_send_from"][0]["account"], "EMP-1")
			self.assertEqual((sent["message"], new["new_chat"]), ("MSG-1", True))
			self.assertEqual([c.kwargs["days"] for c in self.ti.get_inbox.mock_calls], [90, 14, 30])
			self.ti.get_thread.assert_called_once_with(chat_id="d|7|x", limit=20, before="2026-12-01")
			self.ti.send_reply.assert_called_once_with(chat_id="d|7|x", text="hi", as_employee="EMP-1")
			self.ti._gateway.assert_called_once_with({"member_email": USER, "chat_jid": "0000000002@s.whatsapp.net", "text": "hi"})
		self.assertEqual(self.calls, [])


if __name__ == "__main__":
	unittest.main()
