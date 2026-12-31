# Team WhatsApp -> ERP (22 Dec 2026).
# Business chats from members' company WhatsApp numbers (wateam.finbyz.tech gateway) are stored as WhatsApp Message
# rows with source = "Team WhatsApp". 1:1 chats whose number belongs to a Contact of a Customer / Lead / Supplier /
# Prospect ... or to a Job Applicant are linked to it, and so are customer groups (see match_groups). A group message is
# stored once; wa_visible_to lists the members whose own WhatsApp holds it, and they and the people above them may read it.
# Hidden rows (Mukesh, 24 Dec 2026): the other 1:1 chats of company phones (wa_scope Unlinked), chats with colleagues and
# groups with a colleague in them (wa_scope Internal) are stored too, but only a System Manager above the member sees
# them. An Unlinked chat is linked, and shown, once its number is in a Contact. Groups without a colleague, customer or
# supplier (family, community) and archived groups are never sent. Members in LINKED_ONLY send linked chats only.
# Privacy: a Team WhatsApp row is visible only to the member it came from and to people above that member in the
# Reports-To chain (Administrator sees all). It never becomes a Comment (Comments are visible to every reader of the
# Customer); it shows on timelines through additional_timeline_content with the same rule.

import base64
import json
import re
from urllib.parse import quote

import frappe
from frappe.utils import cint, escape_html, get_datetime, getdate

SOURCE = "Team WhatsApp"
SYNC_ROLE = "Team WhatsApp Sync"
MAX_MEDIA = 2 * 1024 * 1024
LINK_ORDER = ("Customer", "Lead", "Supplier", "Prospect", "Opportunity", "Sales Partner")
MAX_GROUP_MEMBERS = 15
MAX_NAMED_GROUP_MEMBERS = 35  # when the group name has FinByz and a customer number is in it (Mukesh, 22 Dec 2026)
MEDIA_TYPES = {"image": "image", "sticker": "image", "video": "video", "audio": "audio", "ptt": "audio",
               "document": "document"}
CACHE_KEY = "team_whatsapp_number_index"
APPLICANT_KEY = "team_whatsapp_applicant_index"
UNLINKED, INTERNAL = "Unlinked", "Internal"
# Mukesh and Nishita: their company number is also their personal one, so nothing unlinked is taken from their phones,
# nor their chats from a colleague's phone (Mukesh, 24 Dec 2026)
LINKED_ONLY = ("EMP/0001", "EMP/0002")

# ignore_user_permissions: many users have a User Permission on their own Employee, which would hide their reportees' and
# shared group rows. Access is decided by permission_query_conditions / has_permission below, which are stricter.
CUSTOM_FIELDS = {
	"WhatsApp Message": [
		{"fieldname": "source", "label": "Source", "fieldtype": "Select", "options": "\nTeam WhatsApp",
		 "insert_after": "type", "read_only": 1, "in_standard_filter": 1},
		{"fieldname": "wa_employee", "label": "Team Member", "fieldtype": "Link", "options": "Employee",
		 "insert_after": "source", "read_only": 1, "in_standard_filter": 1, "ignore_user_permissions": 1, "depends_on": "eval:doc.wa_employee"},
		{"fieldname": "wa_employee_name", "label": "Team Member Name", "fieldtype": "Data",
		 "fetch_from": "wa_employee.employee_name", "insert_after": "wa_employee", "read_only": 1,
		 "in_list_view": 1, "depends_on": "eval:doc.wa_employee"},
		{"fieldname": "chat_jid", "label": "Chat", "fieldtype": "Data", "insert_after": "conversation_id",
		 "read_only": 1, "hidden": 1},
		{"fieldname": "wa_group", "label": "WhatsApp Group", "fieldtype": "Data", "insert_after": "wa_employee_name",
		 "read_only": 1, "in_standard_filter": 1, "depends_on": "eval:doc.wa_group"},
		{"fieldname": "wa_sender", "label": "Sender", "fieldtype": "Data", "insert_after": "wa_group",
		 "read_only": 1, "depends_on": "eval:doc.wa_sender"},
		{"fieldname": "wa_scope", "label": "Not Linked", "fieldtype": "Select", "options": "\nUnlinked\nInternal",
		 "insert_after": "wa_sender", "read_only": 1, "in_standard_filter": 1, "depends_on": "eval:doc.wa_scope"},
		{"fieldname": "wa_project", "label": "Project", "fieldtype": "Link", "options": "Project",
		 "insert_after": "wa_scope", "read_only": 1, "ignore_user_permissions": 1, "depends_on": "eval:doc.wa_project"},
		{"fieldname": "wa_visible_to", "label": "Visible To", "fieldtype": "Small Text", "insert_after": "chat_jid",
		 "read_only": 1, "hidden": 1},
		{"fieldname": "media_preview", "label": "Media", "fieldtype": "HTML", "insert_after": "attach"},
	]
}


def create_fields(update=False):
	"""Every site needs these fields, also one without Team WhatsApp: the WhatsApp Message list, the chat page, the
	report and the scheduled jobs filter on them. Runs on install and as a patch. Gives nobody any permission."""
	from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

	create_custom_fields(CUSTOM_FIELDS, update=update)
	# the timeline of every Customer, Lead, Contact... looks up source: without this it reads the whole table
	frappe.db.add_index("WhatsApp Message", ["source", "wa_employee", "message_datetime"])


def setup():
	"""One-time setup of Team WhatsApp (idempotent): fields, sync role, Employee read permission, message_id index."""
	from frappe.permissions import add_permission, update_permission_property

	create_fields(update=True)
	if not frappe.db.exists("Role", SYNC_ROLE):
		frappe.get_doc({"doctype": "Role", "role_name": SYNC_ROLE, "desk_access": 0}).insert(ignore_permissions=True)
	# Employees read their own (and their reportees') Team WhatsApp rows; the permission hooks narrow it.
	if not frappe.db.exists("Custom DocPerm", {"parent": "WhatsApp Message", "role": "Employee", "permlevel": 0}):
		add_permission("WhatsApp Message", "Employee", 0)
	update_permission_property("WhatsApp Message", "Employee", 0, "read", 1)
	for fields in (["message_id"], ["source", "wa_employee", "message_datetime"],
				   ["link_to", "link_name", "message_datetime"], ["contact"], ["wa_project"], ["wa_group"],
				   ["message_datetime"], ["chat_jid"], ["wa_scope"]):
		frappe.db.add_index("WhatsApp Message", fields)
	frappe.clear_cache(doctype="WhatsApp Message")


# ------------------------------------------------------------------ numbers and people
def last10(number):
	d = re.sub(r"\D", "", number or "")
	return d[-10:] if len(d) >= 10 else ""


def _norm_company(name):
	words = re.sub(r"[^a-z0-9]", " ", (name or "").lower())
	return " ".join(re.sub(r"\b(pvt|private|ltd|limited|fze|llp)\b", " ", words).split())


def _own_companies():
	"""Our own companies, which are also saved as Customer / Supplier."""
	return {_norm_company(c) for c in frappe.get_all("Company", pluck="name")} - {""}


def _staff():
	"""last 10 digits -> name, for our own people: active employees' personal and company mobiles, and contacts
	linked to our own company."""
	out = {}
	own = _own_companies()
	for contact, phone, dt, dn in frappe.db.sql(
		"""select dl.parent, cp.phone, dl.link_doctype, dl.link_name from `tabContact Phone` cp
		join `tabDynamic Link` dl on dl.parent = cp.parent and dl.parenttype = 'Contact'
		where cp.parenttype = 'Contact' and dl.link_doctype in ('Company', 'Customer', 'Supplier')"""):
		if last10(phone) and _norm_company(dn) in own:
			out[last10(phone)] = contact
	fields = ["employee_name", "cell_number"]
	if frappe.get_meta("Employee").has_field("custom_company_mobile"):
		fields.append("custom_company_mobile")
	for e in frappe.get_all("Employee", filters={"status": "Active"}, fields=fields, limit=0):
		for f in fields[1:]:
			if last10(e.get(f)):
				out[last10(e.get(f))] = e.employee_name
	return out


def _number_index():
	"""last 10 digits -> {contact, link_doctype, link_name} for business contacts; employees' numbers excluded."""
	idx = frappe.cache.get_value(CACHE_KEY)
	if idx is not None:
		return idx
	rows = frappe.db.sql(
		"""select c.name contact, cp.phone, dl.link_doctype, dl.link_name, c.modified
		from `tabContact` c
		join `tabContact Phone` cp on cp.parent = c.name and cp.parenttype = 'Contact'
		join `tabDynamic Link` dl on dl.parent = c.name and dl.parenttype = 'Contact'
		where dl.link_doctype in %(dts)s""",
		{"dts": LINK_ORDER}, as_dict=True)
	own = _own_companies()
	rows.sort(key=lambda r: (LINK_ORDER.index(r.link_doctype), -get_datetime(r.modified).timestamp()))
	staff = _staff()
	idx = {}
	for r in rows:
		k = last10(r.phone)
		if k and k not in staff and k not in idx and _norm_company(r.link_name) not in own:
			idx[k] = {"contact": r.contact, "link_doctype": r.link_doctype, "link_name": r.link_name}
	frappe.cache.set_value(CACHE_KEY, idx, expires_in_sec=600)
	return idx


def _applicant_index():
	"""last 10 digits -> newest Job Applicant with that number, when it is no contact's and no colleague's number."""
	idx = frappe.cache.get_value(APPLICANT_KEY)
	if idx is not None:
		return idx
	taken, staff, idx = _number_index(), _staff(), {}
	for name, phone, mobile in frappe.db.sql(
		"select name, phone_number, mobile_number from `tabJob Applicant` order by creation desc"):
		for k in (last10(mobile), last10(phone)):
			if k and k not in idx and k not in taken and k not in staff:
				idx[k] = {"contact": None, "link_doctype": "Job Applicant", "link_name": name}
	frappe.cache.set_value(APPLICANT_KEY, idx, expires_in_sec=600)
	return idx


def _member(email):
	return frappe.db.get_value("Employee", {"user_id": email, "status": "Active"}, ["name", "employee_name"],
							   as_dict=True) if email else None


def _numbers_of(employees):
	fields = ["cell_number"] + (["custom_company_mobile"] if frappe.get_meta("Employee").has_field(
		"custom_company_mobile") else [])
	rows = frappe.get_all("Employee", filters={"name": ["in", employees]}, fields=fields)
	return {last10(r.get(f)) for r in rows for f in fields} - {""}


def _peer_link(number, emp, idx, applicants, staff, skip):
	"""Where a 1:1 chat of this member belongs: a link, a hidden scope, or None = do not take it."""
	k = last10(number)
	if not k:
		return None
	if k in idx:
		return idx[k]
	if not emp or emp.name in LINKED_ONLY or k in skip:
		return None
	if k in applicants:
		return applicants[k]
	return {"contact": None, "link_doctype": None, "link_name": None, "scope": INTERNAL if k in staff else UNLINKED}


def _link_context(emp):
	if not emp or emp.name in LINKED_ONLY:
		return _number_index(), {}, {}, set()
	return _number_index(), _applicant_index(), _staff(), _numbers_of([*LINKED_ONLY, emp.name])


def relink(force=False):
	"""Link stored Unlinked chats whose number has since been added to a Contact or a Job Applicant. Runs with the sync,
	at most every 5 minutes. Internal chats stay hidden for good. Returns the number of messages linked."""
	if not force and frappe.cache.get_value("team_whatsapp_relinked"):
		return 0
	if force:
		frappe.cache.delete_value(CACHE_KEY)
		frappe.cache.delete_value(APPLICANT_KEY)
	frappe.cache.set_value("team_whatsapp_relinked", 1, expires_in_sec=290)
	idx, applicants, done = _number_index(), _applicant_index(), 0
	for (jid,) in frappe.db.sql("select distinct chat_jid from `tabWhatsApp Message` where wa_scope = 'Unlinked'"):
		k = last10((jid or "").split("@")[0])
		link = idx.get(k) or applicants.get(k)
		if not link:
			continue
		where = {"chat_jid": jid, "wa_scope": UNLINKED, "source": SOURCE}
		done += frappe.db.count("WhatsApp Message", where)
		frappe.db.set_value("WhatsApp Message", where, {"link_to": link["link_doctype"], "link_name": link["link_name"],
							"contact": link["contact"], "wa_scope": ""}, update_modified=False)
	return done


def _party_index():
	"""last 10 digits -> every Customer and Supplier that number's contacts belong to (own staff excluded)."""
	staff = _staff()
	# our own companies are also saved as Customer / Supplier; they must not claim a group
	own = _own_companies()
	out = {}
	for phone, dt, dn in frappe.db.sql(
		"""select distinct cp.phone, dl.link_doctype, dl.link_name from `tabContact Phone` cp
		join `tabDynamic Link` dl on dl.parent = cp.parent and dl.parenttype = 'Contact'
		where cp.parenttype = 'Contact' and dl.link_doctype in ('Customer', 'Supplier')"""):
		k = last10(phone)
		if k and k not in staff and _norm_company(dn) not in own:
			out.setdefault(k, {}).setdefault(dt, set()).add(dn)
	return out


def group_limit(name):
	return MAX_NAMED_GROUP_MEMBERS if "finbyz" in (name or "").lower() else MAX_GROUP_MEMBERS


def group_link(numbers, parties, calls_project, project_customer, open_projects, limit=MAX_GROUP_MEMBERS):
	"""Customer (or Supplier) and Project of a group, None when no customer or supplier number is in it.

	One customer: that customer. Several: the one we bill, which ERP holds as Customer.default_calls_project ->
	Project.customer (Lorenzo and Millennium Vitrified -> project Millennium Tiles -> Millennium Inframarket).
	Without that, the customer with an open project, then the one with most numbers in the group.
	"""
	numbers = {last10(n) for n in numbers or []} - {""}
	if not numbers or len(numbers) > limit:
		return None
	count = {"Customer": {}, "Supplier": {}}
	for n in numbers:
		for dt, names in parties.get(n, {}).items():
			for name in names:
				count[dt][name] = count[dt].get(name, 0) + 1
	customers = count["Customer"]
	if not customers:
		if not count["Supplier"] or len(numbers) > MAX_GROUP_MEMBERS:
			return None
		best = min(count["Supplier"], key=lambda x: (-count["Supplier"][x], x))
		return {"link_doctype": "Supplier", "link_name": best, "project": None}
	project = None
	if len(customers) == 1:
		customer = next(iter(customers))
		project = calls_project.get(customer)
	else:
		votes = {}
		for c, n in customers.items():
			p = calls_project.get(c)
			if p and project_customer.get(p):
				votes[p] = votes.get(p, 0) + n
		if votes:
			project = min(votes, key=lambda x: (-votes[x], x))
			customer = project_customer[project]
		else:
			customer = min(customers, key=lambda c: (not open_projects.get(c), -customers[c], c))
	if not project and len(open_projects.get(customer) or []) == 1:
		project = open_projects[customer][0]
	return {"link_doctype": "Customer", "link_name": customer, "project": project}


def chain_employees(user=None):
	"""The user's Employee plus everyone below them in Reports-To; None = everything (Administrator)."""
	user = user or frappe.session.user
	if user == "Administrator":
		return None
	key = f"team_whatsapp_chain:{user}"
	cached = frappe.cache.get_value(key)
	if cached is not None:
		return set(cached)
	me = frappe.db.get_value("Employee", {"user_id": user}, "name")
	seen = set()
	if me:
		seen, frontier = {me}, [me]
		while frontier:
			nxt = frappe.get_all("Employee", filters={"reports_to": ["in", frontier]}, pluck="name")
			frontier = [e for e in nxt if e not in seen]
			seen.update(frontier)
	frappe.cache.set_value(key, sorted(seen), expires_in_sec=600)
	return seen


def _sees_official(user):
	return bool({"System Manager", "WhatsApp Manager"} & set(frappe.get_roles(user)))


# ------------------------------------------------------------------ permission hooks
def _member_condition(emps):
	"""Row came from one of these members, or is a group message one of them also has. instr: no % in the SQL."""
	t = "`tabWhatsApp Message`"
	shared = " or ".join(f"instr({t}.wa_visible_to, {frappe.db.escape(',' + e + ',')})" for e in sorted(emps))
	return (f"({t}.wa_employee in ({', '.join(frappe.db.escape(e) for e in sorted(emps))})"
			f" or (ifnull({t}.wa_visible_to, '') != '' and ({shared})))")


def permission_query_conditions(user=None):
	user = user or frappe.session.user
	emps = chain_employees(user)
	if emps is None:
		return ""
	t = "`tabWhatsApp Message`"
	team = f"({t}.source = 'Team WhatsApp' and {_member_condition(emps)})" if emps else "1=0"
	if "System Manager" not in frappe.get_roles(user):
		team = f"({team} and ifnull({t}.wa_scope, '') = '')"
	if _sees_official(user):
		return f"(ifnull({t}.source, '') != 'Team WhatsApp' or {team})"
	return team


def has_permission(doc, ptype=None, user=None, debug=False):
	user = user or frappe.session.user
	if user == "Administrator":
		return True
	if ptype not in (None, "read", "select", "print", "email", "export", "report", "create") and doc.get("name"):
		# the caller may hand in a changed copy of the row (frappe.client.save), so judge the row as it is stored
		doc = frappe.db.get_value("WhatsApp Message", doc.get("name"),
								  ["source", "wa_employee", "wa_visible_to", "wa_scope"], as_dict=True) or doc
	if doc.get("source") != SOURCE:
		return _sees_official(user)  # a bool: since v16 Frappe reads None as a refusal
	if ptype == "delete":
		# a stored message is a company record: only a System Manager who may see it can delete it (Mukesh, 24 Dec 2026)
		if "System Manager" not in frappe.get_roles(user):
			return False
	elif ptype not in (None, "read", "select", "print", "email", "export", "report"):
		return False  # nobody edits it
	if doc.get("wa_scope") and "System Manager" not in frappe.get_roles(user):
		return False
	emps = chain_employees(user)
	members = {doc.get("wa_employee"), *(doc.get("wa_visible_to") or "").split(",")} - {None, ""}
	return bool(emps and members & emps)


# ------------------------------------------------------------------ API for the gateway
def _require_sync_role():
	if SYNC_ROLE not in frappe.get_roles():
		frappe.throw("Not permitted", frappe.PermissionError)


@frappe.whitelist(methods=["POST"])
def member_number(member_email):
	"""Company Mobile (last 10 digits) of this member's active Employee: the only phone they may link. "" if not filled."""
	_require_sync_role()
	return last10(frappe.db.get_value("Employee", {"user_id": member_email, "status": "Active"}, "custom_company_mobile"))


@frappe.whitelist(methods=["POST"])
def match_numbers(numbers, member_email=None):
	"""Which of these chat numbers are stored for this member. Returns them as given."""
	_require_sync_role()
	relink()
	numbers = json.loads(numbers) if isinstance(numbers, str) else numbers
	emp = _member(member_email)
	ctx = _link_context(emp)
	return [n for n in (numbers or [])[:5000] if _peer_link(n, emp, *ctx)]


@frappe.whitelist(methods=["POST"])
def match_groups(groups, member_email=None):
	"""groups: [{jid, name, numbers}] -> {jid: {link_doctype, link_name, project, scope}} for groups with a customer or
	supplier; those with only a colleague of this member in them come back without a link, as Internal."""
	_require_sync_role()
	groups = json.loads(groups) if isinstance(groups, str) else groups
	parties = _party_index()
	calls_project = dict(frappe.db.sql(
		"select name, default_calls_project from tabCustomer where ifnull(default_calls_project, '') != ''"))
	project_customer, open_projects = {}, {}
	for name, customer, status in frappe.db.sql(
		"select name, customer, status from tabProject where ifnull(customer, '') != ''"):
		project_customer[name] = customer
		if status == "Open":
			open_projects.setdefault(customer, []).append(name)
	emp = _member(member_email)
	colleagues = set() if not emp or emp.name in LINKED_ONLY else set(_staff()) - _numbers_of([*LINKED_ONLY, emp.name])
	out = {}
	for g in (groups or [])[:500]:
		link = group_link(g.get("numbers"), parties, calls_project, project_customer, open_projects,
						  group_limit(g.get("name")))
		if link:
			out[g["jid"]] = link
			hidden = {"chat_jid": g["jid"], "wa_scope": INTERNAL, "source": SOURCE}
			if frappe.db.exists("WhatsApp Message", hidden):
				# a customer or supplier has joined: the group is now a customer group from the start
				frappe.db.set_value("WhatsApp Message", hidden, {"link_to": link["link_doctype"],
									"link_name": link["link_name"], "wa_project": link["project"], "wa_scope": ""},
									update_modified=False)
			continue
		numbers = {last10(n) for n in g.get("numbers") or []} - {""}
		if len(numbers) <= group_limit(g.get("name")) and numbers & colleagues:
			out[g["jid"]] = {"link_doctype": None, "link_name": None, "project": None, "scope": INTERNAL}
	return out


def _deleted_in_erp():
	"""(message_id, chat_jid, wa_employee) of messages a System Manager deleted, so the sync does not bring them back."""
	out = set()
	for (data,) in frappe.db.sql("select data from `tabDeleted Document` where deleted_doctype = 'WhatsApp Message'"):
		d = json.loads(data or "{}")
		if d.get("source") == SOURCE:
			out.add((d.get("message_id"), d.get("chat_jid") or "", d.get("wa_employee")))
	return out


@frappe.whitelist(methods=["POST"])
def known_messages(chat_jid, message_ids, member_email=None):
	"""Messages already stored, so the phone need not send them again. Group (no member_email): those with nothing
	missing, so the next member's phone need not download the media. 1:1: this member's own rows."""
	_require_sync_role()
	ids = json.loads(message_ids) if isinstance(message_ids, str) else message_ids
	if not ids:
		return []
	if member_email:
		emp = frappe.db.get_value("Employee", {"user_id": member_email, "status": "Active"}, "name")
		return frappe.get_all("WhatsApp Message", filters={"message_id": ["in", ids[:500]], "wa_employee": emp,
							  "source": SOURCE}, pluck="message_id") if emp else []
	return [r[0] for r in frappe.db.sql(
		"""select message_id from `tabWhatsApp Message` where message_id in %(ids)s and chat_jid = %(jid)s
		and source = 'Team WhatsApp' and (content_type = 'text' or ifnull(attach, '') != '')""",
		{"ids": tuple(ids[:500]), "jid": chat_jid})]


@frappe.whitelist(methods=["POST"])
def ingest(member_email, own_number, messages, group=None):
	"""Store a batch of business messages for one member. Idempotent on (message_id, member)."""
	_require_sync_role()
	messages = json.loads(messages) if isinstance(messages, str) else messages
	emp = frappe.db.get_value("Employee", {"user_id": member_email, "status": "Active"}, ["name", "employee_name"],
							  as_dict=True)
	if not emp:
		frappe.throw(f"No active Employee for {member_email}")
	group = json.loads(group) if isinstance(group, str) else group
	if group:
		return _ingest_group(emp, own_number, group, messages or [])
	ctx = _link_context(emp)
	stored = skipped = 0
	deleted = None
	for m in (messages or [])[:200]:
		peer = m.get("peer") or ""
		link = _peer_link(peer, emp, *ctx)
		mid = (m.get("message_id") or "")[:140]
		if not link or not mid or frappe.db.exists("WhatsApp Message", {"message_id": mid, "wa_employee": emp.name}):
			skipped += 1
			continue
		deleted = _deleted_in_erp() if deleted is None else deleted
		if (mid, m.get("chat_jid") or "", emp.name) in deleted:
			skipped += 1
			continue
		_insert(emp, own_number, peer, link, m, mid, {
			"wa_scope": link["scope"], "wa_sender": (m.get("sender_name") or "")[:140]} if link.get("scope") else None)
		stored += 1
	frappe.db.commit()
	return {"stored": stored, "skipped": skipped}


MENTION = re.compile(r"@(\d{8,20})\b")


def name_mentions(text, mentions, idx, staff):
	"""'@<number>' of a tagged person -> '@Name': a colleague, else the Contact, else the name WhatsApp shows, else the
	number with a +. `mentions` is {number: WhatsApp name} of the tags the gateway resolved (Mukesh, 24 Dec 2026)."""
	if not text or "@" not in text:
		return text
	mentions = mentions or {}

	def name(mt):
		num = mt.group(1)
		contact = (idx.get(last10(num)) or {}).get("contact")
		who = staff.get(last10(num)) or (contact and (frappe.db.get_value("Contact", contact, "full_name", cache=True)
			or contact)) or mentions.get(num)
		return "@" + who.strip() if who and who.strip() else ("@+" + num if num in mentions else mt.group(0))

	return MENTION.sub(name, text)


def _ingest_group(emp, own_number, group, messages):
	hidden = group.get("scope") == INTERNAL and emp.name not in LINKED_ONLY
	if not hidden and (group.get("link_doctype") not in ("Customer", "Supplier") or not frappe.db.exists(
		group["link_doctype"], group.get("link_name"))):
		frappe.throw("Group without a customer or supplier")
	idx = _number_index()
	staff = _staff()
	stored = skipped = 0
	deleted = None
	for m in messages[:200]:
		mid = (m.get("message_id") or "")[:140]
		if not mid:
			skipped += 1
			continue
		mine = cint(m.get("from_me"))
		old = frappe.db.get_value("WhatsApp Message", {"message_id": mid, "chat_jid": group["jid"], "source": SOURCE},
								  ["name", "wa_visible_to", "attach", "message"], as_dict=True)
		if old:
			# another member's copy of the same message: share the row instead of storing it twice
			change = {}
			if f",{emp.name}," not in (old.wa_visible_to or ""):
				change["wa_visible_to"] = (old.wa_visible_to or ",") + emp.name + ","
			if change and mine:
				change.update({"type": "Outgoing", "wa_sender": emp.employee_name})
			if change:
				frappe.db.set_value("WhatsApp Message", old.name, change, update_modified=False)
			if not old.attach and _attach(old.name, m, mid):
				# the first phone could not fetch this file, this one could: drop the "not available" note
				frappe.db.set_value("WhatsApp Message", old.name, "message", re.sub(
					r"(<br>)?\[\w+ no longer available on WhatsApp[^\]]*\]", "", old.message or ""), update_modified=False)
			skipped += 1
			continue
		deleted = {d[:2] for d in _deleted_in_erp()} if deleted is None else deleted
		if (mid, group["jid"]) in deleted:
			skipped += 1
			continue
		number = m.get("peer") or ""
		m["text"] = name_mentions(m.get("text"), m.get("mentions"), idx, staff)
		person = idx.get(last10(number)) or {}
		ours = staff.get(last10(number)) if last10(number) else None
		sender = emp.employee_name if mine else (ours or person.get("contact") or m.get("sender_name") or number)
		link = {"contact": None if (mine or ours or hidden) else person.get("contact"),
				"link_doctype": group["link_doctype"], "link_name": group["link_name"]}
		_insert(emp, own_number, number, link, m, mid, {
			"type": "Outgoing" if (mine or ours) else "Incoming",
			"from": own_number if mine else number, "to": group["jid"], "chat_jid": group["jid"],
			"wa_group": (group.get("name") or "")[:140], "wa_sender": (sender or "")[:140],
			"wa_project": group.get("project"), "wa_scope": INTERNAL if hidden else "", "wa_visible_to": f",{emp.name},"})
		stored += 1
	frappe.db.commit()
	return {"stored": stored, "skipped": skipped}


def _insert(emp, own_number, peer, link, m, mid, extra=None):
	from_me = cint(m.get("from_me"))
	ts = _local(m.get("timestamp"))
	text = m.get("text") or ""
	kind = MEDIA_TYPES.get((m.get("media_type") or "").lower())
	doc = frappe.get_doc({
		"doctype": "WhatsApp Message",
		"source": SOURCE,
		"wa_employee": emp.name,
		"wa_employee_name": emp.employee_name,
		"type": "Outgoing" if from_me else "Incoming",
		"message_type": "Manual",
		"status": "Sent" if from_me else "Received",
		"from": own_number if from_me else peer,
		"to": peer if from_me else own_number,
		"message_id": mid,
		"chat_jid": m.get("chat_jid") or "",
		"content_type": kind or "text",
		"message": escape_html(text).replace("\n", "<br>") if text else "",
		"message_datetime": ts,
		"date": getdate(ts),
		"contact": link["contact"],
		"link_to": link["link_doctype"],
		"link_name": link["link_name"],
		"comment": None,
		"label": "Team WhatsApp",
		**(extra or {}),
	})
	doc.flags.ignore_permissions = True
	doc.flags.ignore_mandatory = True
	doc.insert()
	_attach(doc.name, m, mid)


def _attach(docname, m, mid):
	"""Save the message's media (up to 2 MB) as a private File on the row. True when saved."""
	kind = MEDIA_TYPES.get((m.get("media_type") or "").lower())
	if not kind or not m.get("data_b64"):
		return False
	content = base64.b64decode(m["data_b64"])
	if len(content) > MAX_MEDIA:
		return False
	f = frappe.get_doc({"doctype": "File", "file_name": _filename(m.get("filename"), kind, mid), "is_private": 1,
						"content": content, "attached_to_doctype": "WhatsApp Message", "attached_to_name": docname,
						"attached_to_field": "attach"})
	f.flags.ignore_permissions = True
	f.insert()
	frappe.db.set_value("WhatsApp Message", docname, "attach", f.file_url, update_modified=False)
	return True


def _local(value):
	"""RFC3339 with any offset -> naive datetime in the site's timezone."""
	from datetime import datetime, timezone
	from zoneinfo import ZoneInfo

	from frappe.utils import get_system_timezone

	d = datetime.fromisoformat((value or "").replace("Z", "+00:00"))
	if d.tzinfo is None:
		d = d.replace(tzinfo=timezone.utc)
	return d.astimezone(ZoneInfo(get_system_timezone())).replace(tzinfo=None)


def _filename(name, kind, mid):
	name = re.sub(r"[^\w.\- ]", "_", (name or "").strip())[:120]
	if name and "." in name:
		return name
	ext = {"image": ".jpg", "video": ".mp4", "audio": ".ogg"}.get(kind, ".bin")
	return f"whatsapp-{re.sub(r'[^A-Za-z0-9]', '', mid)[:24]}{ext}"


# ------------------------------------------------------------------ display
def media_html(url, kind, name=""):
	if not url:
		return ""
	u = escape_html(url)
	if kind == "image":
		return (f'<a href="{u}" target="_blank" rel="noopener"><img src="{u}" loading="lazy" '
				'style="max-width:220px;max-height:220px;border-radius:8px;display:block;margin:4px 0"></a>')
	if kind == "video":
		return f'<video src="{u}" controls preload="none" style="max-width:280px;border-radius:8px;display:block;margin:4px 0"></video>'
	if kind == "audio":
		return f'<audio src="{u}" controls preload="none" style="display:block;margin:4px 0;max-width:280px"></audio>'
	label = escape_html(name or url.rsplit("/", 1)[-1])
	return f'<a href="{u}" target="_blank" rel="noopener">&#128196; {label}</a>'


@frappe.whitelist(methods=["POST"])
def create_contact(name, party_type, party, first_name=None, last_name=None, contact=None):
	"""From an Unlinked chat: put its number in a new Contact (or an existing one) of this party, and link the chat."""
	doc = frappe.get_doc("WhatsApp Message", name)
	doc.check_permission("read")
	if doc.wa_scope != UNLINKED or doc.wa_group:
		frappe.throw("This chat is already linked, or is not with an outside number.")
	if party_type not in LINK_ORDER:
		frappe.throw("Choose a Customer, Lead, Supplier or Prospect.")
	phone = "+" + re.sub(r"\D", "", doc.chat_jid.split("@")[0])
	if contact:
		c = frappe.get_doc("Contact", contact)
	else:
		if not first_name:
			frappe.throw("First Name is needed for a new contact.")
		c = frappe.new_doc("Contact")
		c.update({"first_name": first_name, "last_name": last_name})
	if last10(phone) not in {last10(p.phone) for p in c.phone_nos}:
		c.append("phone_nos", {"phone": phone, "is_primary_mobile_no": 0 if any(
			p.is_primary_mobile_no for p in c.phone_nos) else 1})
	if not any(l.link_doctype == party_type and l.link_name == party for l in c.links):
		c.append("links", {"link_doctype": party_type, "link_name": party})
	c.save()
	return {"contact": c.name, "linked": relink(force=True)}


@frappe.whitelist()
def preview(name):
	"""Media preview HTML for the WhatsApp Message form (permission checked)."""
	doc = frappe.get_doc("WhatsApp Message", name)
	doc.check_permission("read")
	return media_html(doc.attach, doc.content_type, (doc.attach or "").rsplit("/", 1)[-1])


def timeline(doctype, docname):
	"""additional_timeline_content: one card per chat (member or group) per day, only rows the viewer may see.
	With "Show chats from Team WhatsApp" on, the parties the product knows get one live card as well (team_link.py): the
	stored cards stay, for numbers that have not moved yet and for old history."""
	from whatsapp_erpnext import team_link

	return (team_link.timeline_card() if team_link.is_live(doctype) else []) + _stored_timeline(doctype, docname)


def _stored_timeline(doctype, docname):
	emps = chain_employees()
	if emps is not None and not emps:
		return []
	where = {"Contact": "contact = %(n)s", "Project": "wa_project = %(n)s"}.get(
		doctype, "link_to = %(dt)s and link_name = %(n)s")
	rows = frappe.db.sql(
		f"""select name, type, message, message_datetime, content_type, attach, wa_employee, wa_employee_name, date,
			contact, chat_jid, wa_group, wa_sender
		from `tabWhatsApp Message`
		where source = 'Team WhatsApp' and {where} and {_member_condition(emps) if emps is not None else "1=1"}
		order by message_datetime desc limit 500""", {"n": docname, "dt": doctype}, as_dict=True)
	groups = {}
	for r in reversed(rows):
		groups.setdefault((r.chat_jid if r.wa_group else r.wa_employee, r.date), []).append(r)
	out = []
	for (_, day), msgs in groups.items():
		first = msgs[0]
		who = escape_html(first.wa_group or first.wa_employee_name or first.wa_employee)
		lines = []
		for r in msgs:
			mine = r.type == "Outgoing"
			sender = r.wa_sender if r.wa_group else (r.wa_employee_name if mine else r.contact)
			body = (r.message or "") + media_html(r.attach, r.content_type, (r.attach or "").rsplit("/", 1)[-1])
			lines.append(
				f'<div style="display:flex;justify-content:{"flex-end" if mine else "flex-start"};margin:4px 0">'
				f'<div style="max-width:80%;padding:6px 10px;border-radius:10px;'
				f'background:{"var(--blue-highlight-color, #e8f3fb)" if mine else "var(--control-bg)"}">'
				f'<div style="font-size:11px;color:var(--text-muted)">'
				f'{escape_html(sender or "Contact")} &middot; {r.message_datetime.strftime("%H:%M")}</div>'
				f'<div>{body}</div></div></div>')
		key, val = ("wa_group", first.wa_group) if first.wa_group else ("wa_employee", first.wa_employee)
		head = (f'<div style="font-weight:600;margin-bottom:4px">WhatsApp{" group" if first.wa_group else ""} &middot; {who} '
				f'&middot; {frappe.utils.formatdate(day)} &middot; {len(msgs)} message{"s" if len(msgs) != 1 else ""} '
				f'<a href="/app/whatsapp-message?source=Team%20WhatsApp&{key}={quote(val)}&date={day}" '
				'style="font-weight:400;font-size:12px">open</a></div>')
		out.append({"icon": "message-1", "is_card": True, "creation": msgs[-1].message_datetime,
					"content": f'<div class="team-wa">{head}{"".join(lines)}</div>'})
	return out
