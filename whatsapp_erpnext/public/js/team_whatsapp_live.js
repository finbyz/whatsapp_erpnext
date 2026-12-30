// Team WhatsApp, live (30 Dec 2026): fills the card that team_link.timeline_card puts on Customer, Lead, Supplier and
// Job Applicant. The stored cards stay as they are.
// Messages stay in this browser page only. Everything that comes from a message is set with .text().
(function () {
	const KEEP_MS = 30000; // the form redraws its timeline often: do not ask the server again each time
	const Base = window.frappe && frappe.ui && frappe.ui.BaseTimeline;
	if (!Base || Base.prototype.team_wa_live) return;
	const proto = Base.prototype;
	const make_item = proto.get_timeline_item;
	proto.team_wa_live = true;

	proto.get_timeline_item = function (item) {
		const el = make_item.call(this, item);
		if (this.frm && typeof item.content === "string" && item.content.includes("team-wa-live")) {
			const box = el.find(".team-wa-live");
			if (box.length) show(this, box);
		}
		return el;
	};

	function show(timeline, box) {
		const { doctype, docname } = timeline.frm;
		let s = timeline.team_wa;
		if (!s || s.doctype !== doctype || s.name !== docname || Date.now() - s.at > KEEP_MS) {
			s = timeline.team_wa = { doctype, name: docname, at: Date.now(), messages: [], loading: false };
		}
		s.box = box;
		if (s.answer || s.loading) draw(s);
		else load(s);
	}

	function load(s, before) {
		if (s.loading) return;
		s.loading = true;
		s.older = !!before;
		draw(s);
		const args = { doctype: s.doctype, name: s.name };
		if (before) Object.assign(args, { before: before.at, before_id: before.id });
		const done = (answer) => {
			s.loading = false;
			if (before && !answer.linked) {
				s.older_failed = answer.message || __("Could not load older messages.");
				return draw(s);
			}
			s.older_failed = "";
			s.answer = answer;
			const have = new Set(s.messages.map((m) => m.id));
			const fresh = (answer.messages || []).filter((m) => !m.id || !have.has(m.id));
			s.messages = fresh.concat(s.messages);
			// nothing new came: stop offering it, or the button would do nothing for ever
			s.more = !!answer.more && fresh.length > 0;
			draw(s, before ? "older" : "first");
		};
		frappe.call({ method: "whatsapp_erpnext.team_link.party_thread", type: "GET", args }).then(
			(r) => done((r && r.message) || {}),
			() => done({ available: false })
		);
	}

	const line = (text) => $("<div class='text-muted'>").css({ fontSize: "12px", margin: "4px 0" }).text(text);
	const button = (label, action) => $("<button class='btn btn-default btn-xs'>").text(label).on("click", action);

	function local(at) {
		const zone = frappe.boot.time_zone && (frappe.boot.time_zone.user || frappe.boot.time_zone.system);
		const d = moment.utc(at);
		return d.isValid() ? (zone ? d.tz(zone) : d.local()) : null;
	}

	function draw(s, moved) {
		const box = s.box.empty().removeClass("text-muted");
		const a = s.answer;
		const head = $("<div>").css({ fontWeight: 600, marginBottom: "4px" }).text(`${__("Live from Team WhatsApp")} `).appendTo(box);
		if (!a) return box.append(line(__("Loading WhatsApp chats...")));
		if (a.available && a.linked === false) {
			return box.append(line(__("You do not have access to these chats in Team WhatsApp.")));
		}
		if (!a.available || !a.linked) {
			const again = () => {
				s.answer = null;
				load(s);
			};
			return box.append(line(a.message || __("WhatsApp chats could not be loaded.")), button(__("Try again"), again));
		}
		if (/^https:\/\//.test(a.open_url || "")) {
			$("<a target='_blank' rel='noopener noreferrer'>")
				.attr("href", a.open_url)
				.css({ fontWeight: 400, fontSize: "12px" })
				.text(__("Open in Team WhatsApp"))
				.appendTo(head);
		}
		if (!s.messages.length) return box.append(line(__("No WhatsApp messages yet.")));

		const list = $("<div class='team-wa-list'>").css({ maxHeight: "420px", overflowY: "auto" });
		if (s.loading && s.older) list.append(line(__("Loading...")));
		else if (s.more) list.append(button(__("Load older"), () => load(s, s.messages[0])));
		if (s.older_failed) list.append(line(s.older_failed));
		let day = "";
		s.messages.forEach((m) => {
			const at = local(m.at);
			const date = at ? at.format(frappe.datetime.get_user_date_fmt().toUpperCase()) : "";
			if (date && date !== day) list.append(line((day = date)).css({ textAlign: "center" }));
			list.append(bubble(m, at));
		});
		const old = s.height || 0;
		box.append(list);
		// the card may be put on the page only after this function
		setTimeout(() => {
			const el = list[0];
			el.scrollTop = moved === "older" ? el.scrollHeight - old : s.older && s.loading ? 0 : el.scrollHeight;
			s.height = el.scrollHeight;
		}, 0);
	}

	function bubble(m, at) {
		const mine = m.direction === "out";
		const who = m.sender || (mine ? m.member : !m.group && m.chat) || __("Contact");
		const info = [who];
		if (m.group) info.push(m.chat ? __("Group: {0}", [m.chat]) : __("Group"));
		if (m.member && m.member !== who) info.push(__("on {0}'s number", [m.member]));
		if (at) info.push(at.format("HH:mm"));
		const inner = $("<div>").css({
			maxWidth: "80%",
			padding: "6px 10px",
			borderRadius: "10px",
			overflowWrap: "anywhere",
			background: mine ? "var(--blue-highlight-color, #e8f3fb)" : "var(--control-bg)",
		});
		$("<div>").css({ fontSize: "11px", color: "var(--text-muted)" }).text(info.join(" · ")).appendTo(inner);
		if (m.text) $("<div>").css({ whiteSpace: "pre-wrap" }).text(m.text).appendTo(inner);
		if (m.has_file) {
			const kind = m.type && m.type !== "text" ? ` (${m.type})` : "";
			line(`📎 ${__("Has a file")}${kind}`).appendTo(inner);
		} else if (!m.text) line(`[${m.type || __("message")}]`).appendTo(inner);
		return $("<div>")
			.css({ display: "flex", justifyContent: mine ? "flex-end" : "flex-start", margin: "4px 0" })
			.append(inner);
	}
})();
