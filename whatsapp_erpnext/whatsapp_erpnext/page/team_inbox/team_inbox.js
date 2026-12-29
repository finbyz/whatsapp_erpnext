// Team WhatsApp (/app/team-inbox): read-only view of the team's WhatsApp chats.
// Everything from the server is escaped here, except message `html`, which the API sends safe.
(function () {
	const PAGE = "team-inbox";
	const API = "whatsapp_erpnext.team_inbox.";
	const AI = "whatsapp_erpnext.team_reply_ai.suggest_replies";
	const REFRESH_MS = 60000;
	const COLORS = ["#12284C", "#1F6FEB", "#4B5563", "#B45309", "#7C3AED", "#0E7490", "#BE185D", "#8A5A2B",
		"#9333EA", "#0369A1", "#A16207", "#C2410C", "#334155", "#6D28D9", "#155E75", "#9D174D"];
	const GREY = "#6B7280";
	const NAVY = "#12284C";
	const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
	const VIEWS = [["inbox", "Inbox"], ["board", "Team board"], ["map", "Customer map"]];
	const CHIPS = [["all", "All"], ["needs", "Needs reply"], ["over4", "Waiting 4h+"], ["groups", "Groups"]];
	const PTYPES = [["all", "All parties"], ["Customer", "Customers"], ["Lead", "Leads"], ["Supplier", "Suppliers"], ["Job Applicant", "Applicants"]];
	const GROUPS = [["none", "None"], ["party", "Customer"], ["member", "Team member"]];
	const SORTS = [["waiting", "Longest waiting"], ["recent", "Newest"]];
	const CHIP_TEST = {
		all: () => true,
		needs: (c) => c.needs,
		over4: (c) => c.needs && c.wait >= 240,
		groups: (c) => c.kind === "group",
	};
	const ICON_SEARCH = '<svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#5B6577" stroke-width="2" stroke-linecap="round"><circle cx="11" cy="11" r="7"></circle><path d="M20 20l-3.5-3.5"></path></svg>';
	const SPEECH = window.SpeechRecognition || window.webkitSpeechRecognition;
	const ICON_MIC = '<svg aria-hidden="true" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/></svg>';
	const sgParts = (t) => String(t || "").split(/\n\s*\n/).map((x) => x.trim()).filter(Boolean);
	const ICON_BACK = '<svg aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="#12284C" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M15 5l-7 7 7 7"></path></svg>';
	const ICON_FILE = '<svg aria-hidden="true" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="#1A4FB0" stroke-width="2" stroke-linejoin="round"><path d="M6 3h8l4 4v14H6z"></path><path d="M14 3v4h4"></path></svg>';

	// Web addresses inside a message become real links. Only text is touched, markup that is already there stays.
	const URL_RE = /((?:https?:\/\/|www\.)[^\s<>"']*[^\s<>"'.,;:!?)\]}])/gi;
	function linkify(html) {
		if (!html || !/(https?:\/\/|www\.)/i.test(html)) return html;
		const t = document.createElement("template");
		t.innerHTML = html;
		const walker = document.createTreeWalker(t.content, NodeFilter.SHOW_TEXT);
		const nodes = [];
		while (walker.nextNode()) nodes.push(walker.currentNode);
		nodes.forEach((n) => {
			if (!n.parentNode || (n.parentElement && n.parentElement.closest("a"))) return;
			const parts = n.nodeValue.split(URL_RE);
			if (parts.length < 2) return;
			const frag = document.createDocumentFragment();
			parts.forEach((part, i) => {
				if (i % 2 === 0) { if (part) frag.appendChild(document.createTextNode(part)); return; }
				const a = document.createElement("a");
				a.href = /^www\./i.test(part) ? "https://" + part : part;
				a.textContent = part;
				frag.appendChild(a);
			});
			n.parentNode.replaceChild(frag, n);
		});
		t.content.querySelectorAll("a[href]").forEach((a) => {
			if (!/^https?:\/\//i.test(a.getAttribute("href"))) return;
			a.target = "_blank";
			a.rel = "noopener noreferrer";
			a.classList.add("twi-link");
		});
		return t.innerHTML;
	}

	const esc = (v) => frappe.utils.escape_html(String(v === null || v === undefined ? "" : v));
	const initials = (name) => String(name || "?").trim().split(/\s+/).map((w) => w.charAt(0)).slice(0, 2).join("").toUpperCase();
	const pad2 = (n) => (n < 10 ? "0" : "") + n;

	// "YYYY-MM-DD HH:MM:SS" in server time. Only differences and calendar parts are used.
	function parseTime(s) {
		const m = /^(\d{4})-(\d\d)-(\d\d)[ T](\d\d):(\d\d)(?::(\d\d))?/.exec(s || "");
		return m ? new Date(+m[1], m[2] - 1, +m[3], +m[4], +m[5], +(m[6] || 0)).getTime() : 0;
	}
	function fw(m) {
		if (m < 60) return m + "m";
		if (m < 1440) return Math.floor(m / 60) + "h" + (m % 60 ? " " + (m % 60) + "m" : "");
		return Math.floor(m / 1440) + "d " + Math.floor((m % 1440) / 60) + "h";
	}
	const clock = (ms) => { const d = new Date(ms); return pad2(d.getHours()) + ":" + pad2(d.getMinutes()); };

	function call(method, args) {
		return new Promise((resolve, reject) => {
			const req = frappe.call({ method: API + method, args: args, callback: (r) => resolve(r.message), error: reject });
			if (req && req.fail) req.fail(reject);
		});
	}

	// Replace markup only when it changed, and keep keyboard focus on the same control.
	function setHtml(el, html) {
		if (el.twiHtml === html) return false;
		const active = document.activeElement;
		let keep = null;
		if (active && el.contains(active) && active.dataset.act) keep = [active.dataset.act, active.dataset.val];
		el.innerHTML = html;
		el.twiHtml = html;
		if (keep) {
			const next = Array.from(el.querySelectorAll("[data-act]")).find((n) => n.dataset.act === keep[0] && n.dataset.val === keep[1]);
			if (next) next.focus({ preventScroll: true });
		}
		return true;
	}

	const btn = (cls, act, val, inner, extra) =>
		`<button type="button" class="${cls}" data-act="${act}" data-val="${esc(val)}" ${extra || ""}>${inner}</button>`;
	const toggles = (cls, act, options, current) =>
		options.map((o) => btn(cls + (o[0] === current ? " twi-on" : ""), act, o[0], esc(o[1]), `aria-pressed="${o[0] === current}"`)).join("");
	const dot = (color) => `<span aria-hidden="true" class="twi-dot" style="background:${color}"></span>`;
	const typeClass = (type) => (type === "Customer" ? "twi-t-cust" : type === "Lead" ? "twi-t-lead" : "twi-t-other");
	// A wait older than OLD_DAYS is usually a finished chat where the customer spoke last: not counted as waiting
	// unless "Older waits" is switched on (Mukesh, 24 Dec 2026).
	const OLD_DAYS = 7;
	const pillClass = (c) => (c.old ? "twi-w-old" : !c.needs ? "twi-w-ok" : c.wait >= 240 ? "twi-w-red" : "twi-w-amber");
	const pillText = (c) => (c.old ? "No reply, " + fw(c.rawWait) : !c.needs ? "Replied" : "Waiting " + fw(c.wait));
	const shortPill = (c) => (c.old ? "Old " + fw(c.rawWait) : !c.needs ? "Replied" : fw(c.wait));
	const chatName = (c) => (c.kind === "group" ? c.group || c.party_name : c.party_name || c.contact_name) || c.contact_name || c.id;
	const chatType = (c) => (c.kind === "group" ? "Group" : c.party_type || "Other");
	const byWaiting = (a, b) => b.wait - a.wait || b.lastTs - a.lastTs;
	const byRecent = (a, b) => b.lastTs - a.lastTs;

	class TeamInbox {
		constructor(wrapper) {
			this.wrapper = wrapper;
			this.page = frappe.ui.make_app_page({ parent: wrapper, title: "Team WhatsApp", single_column: true });
			wrapper.classList.add("twi-page");
			this.s = { view: "inbox", member: "all", chip: "all", ptype: "all", groupBy: "none", sort: "waiting", sel: null,
				merged: false, q: "", pane: "list", info: false, days: 30 };
			this.data = null;
			this.failed = false;
			this.seq = 0;
			this.loading = false;
			this.timer = null;
			this.parties = new Map();
			this.thread = { key: null, messages: [], hasMore: false };
			this.scroll = {};
			this.build();
			this.bind();
		}

		build() {
			const $root = $(`<div class="twi-root twi-pane-list">
				<div class="twi-top">
					<h1 class="twi-title">Team <span>WhatsApp</span></h1>
					<div class="twi-views" data-r="views"></div>
					<div class="twi-sp"></div>
					<div class="twi-stats" data-r="stats"></div>
					<select class="twi-period" aria-label="Period">
						<option value="7">Last 7 days</option>
						<option value="30" selected>Last 30 days</option>
						<option value="90">Last 90 days</option>
					</select>
				</div>
				<div class="twi-message" data-r="message" role="status">Loading team chats...</div>
				<div class="twi-inbox twi-hide" data-r="inbox">
					<div class="twi-rail" data-r="rail"></div>
					<div class="twi-list">
						<div class="twi-filters">
							<label class="twi-search">${ICON_SEARCH}<input type="search" class="twi-q" aria-label="Search chats" placeholder="Search name, number or message text"></label>
							<div data-r="filters" class="twi-filterset"></div>
						</div>
						<div class="twi-rows" data-r="rows"></div>
					</div>
					<div class="twi-thread">
						<div class="twi-thead" data-r="thead"></div>
						<div class="twi-lane" data-r="lane"></div>
						<div class="twi-msgs" data-r="msgs"></div>
						<div class="twi-reply" data-r="reply"></div>
					</div>
					<div class="twi-info" data-r="info"></div>
				</div>
				<div class="twi-pad twi-hide" data-r="board">
					<div class="twi-intro"><h2>Who is talking to whom</h2><span>One column per team member, longest waiting on top. Click a card to open the chat.</span></div>
					<div class="twi-cols" data-r="cols"></div>
				</div>
				<div class="twi-pad twi-hide" data-r="map">
					<div class="twi-intro"><h2>Customer map</h2><span>Each row is a customer, lead or supplier. Each column is one of our numbers. Click a cell to open that chat.</span></div>
					<div class="twi-mapwrap" data-r="table"></div>
					<div class="twi-legend">
						<span><span class="twi-key twi-w-red">5h 20m</span> waiting over 4 hours</span>
						<span><span class="twi-key twi-w-amber">25m</span> waiting for our reply</span>
						<span><span class="twi-key twi-w-ok">Replied</span> we spoke last</span>
						<span>G = customer group</span>
					</div>
				</div>
			</div>`);
			$(this.page.main).empty().append($root);
			this.$root = $root;
			this.el = {};
			$root.find("[data-r]").each((i, n) => { this.el[n.dataset.r] = n; });
		}

		bind() {
			this.$root.on("click.twi", "[data-act]", (e) => {
				const n = e.currentTarget;
				this.act(n.dataset.act, n.dataset.val);
			});
			this.$root.on("input.twi", ".twi-q", (e) => {
				this.s.q = e.target.value;
				this.render();
			});
			this.$root.on("change.twi", ".twi-period", (e) => {
				this.s.days = cint(e.target.value) || 30;
				this.parties.clear();
				this.thread = { key: null, messages: [], hasMore: false };
				this.load();
			});
			this.$root.on("input.twi", ".twi-compose", (e) => {
				if (this.reply) this.drafts.set(this.reply.key, e.target.value);
				this.syncReply();
				this.drawSuggest();
			});
			this.$root.on("input.twi", ".twi-ask-in", (e) => {
				if (!this.reply) return;
				this.reply.ask = e.target.value;
				this.reply.askTyping = !!e.target.value.trim();
				this.drawSuggest();
			});
			this.$root.on("keydown.twi", ".twi-ask-in", (e) => {
				if (e.key === "Enter") { e.preventDefault(); this.startSuggest(true, e.target.value); }
			});
			this.$root.on("keydown.twi", ".twi-compose", (e) => {
				if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); this.sendReply(); }
			});
			this.$root.on("change.twi", ".twi-from", (e) => {
				if (this.reply) { this.reply.as = e.target.value; this.syncReply(); }
			});
			this.$root.on("keydown.twi", (e) => {
				if (e.key === "Escape" && this.s.info) {
					this.s.info = false;
					this.render();
				}
			});
			// Scroll does not bubble, so bind on the persistent containers.
			["rail", "rows", "msgs", "board", "map"].forEach((k) => {
				this.el[k].addEventListener("scroll", () => {
					if (this.el[k].clientHeight) this.scroll[k] = this.el[k].scrollTop;
				}, { passive: true });
			});
			// Stay on the latest message when the list changes height (reply box appears, window is resized).
			const msgs = this.el.msgs;
			msgs.addEventListener("scroll", () => {
				if (msgs.clientHeight) this.atEnd = msgs.scrollHeight - msgs.scrollTop - msgs.clientHeight < 40;
			}, { passive: true });
			if (window.ResizeObserver) {
				this.msgsRO = new ResizeObserver(() => {
					if (this.atEnd && msgs.clientHeight) msgs.scrollTop = msgs.scrollHeight;
				});
				this.msgsRO.observe(msgs);
			}
			$(window).on("resize.twi", () => this.fit());
			// Frappe does not always fire on_page_hide, the wrapper's own hide event does fire.
			$(this.wrapper).on("hide.twi", (e) => { if (e.target === this.wrapper) this.stop(); });
		}

		// ---------- data ----------

		// The page fills the window below Frappe's own header, whatever its height is.
		fit() {
			const root = this.$root[0];
			if (!root || !root.offsetParent) return;
			const top = Math.max(0, Math.round(root.getBoundingClientRect().top + window.scrollY));
			if (top !== this.top) { this.top = top; root.style.setProperty("--twi-top", top + "px"); }
		}

		start() {
			this.stop();
			this.fit();
			setTimeout(() => this.fit(), 300);
			this.parties.clear();
			this.load();
			this.timer = setInterval(() => {
				if (frappe.get_route()[0] !== PAGE) return this.stop();
				if (!document.hidden && !this.loading) this.load();
			}, REFRESH_MS);
			if (this.data) {
				this.render();
				this.restoreScroll();
			}
		}

		stop() {
			if (this.timer) clearInterval(this.timer);
			this.timer = null;
		}

		load() {
			const seq = ++this.seq;
			this.loading = true;
			call("get_inbox", { days: this.s.days }).then((res) => {
				if (seq !== this.seq) return;
				this.loading = false;
				this.failed = false;
				this.accept(res || {});
				this.render();
			}).catch((err) => {
				if (seq !== this.seq) return;
				this.loading = false;
				this.failed = true;
				if (err instanceof Error) console.error(err);
				if (!this.data) this.render();
			});
		}

		accept(res) {
			const members = {};
			const order = [];
			(res.members || []).forEach((m, i) => {
				members[m.id] = Object.assign({}, m, { color: m.linked ? COLORS[i % COLORS.length] : GREY, ini: initials(m.name) });
				order.push(m.id);
			});
			const chats = (res.chats || []).map((c) => {
				const owners = (c.owners && c.owners.length ? c.owners : [c.owner]).filter(Boolean);
				return Object.assign({}, c, {
					owners: owners,
					lastTs: parseTime(c.last_at),
					waitTs: parseTime(c.wait_since || c.last_at),
					pkey: c.party_type && c.party ? c.party_type + "|" + c.party : "chat|" + c.id,
				});
			});
			const byId = new Map();
			const byParty = new Map();
			chats.forEach((c) => {
				byId.set(c.id, c);
				if (!byParty.has(c.pkey)) byParty.set(c.pkey, []);
				byParty.get(c.pkey).push(c);
			});
			this.data = { members, order, chats, byId, byParty, me: res.me || null, now: parseTime(res.now), at: Date.now() };
		}

		now() {
			return this.data.now + (Date.now() - this.data.at);
		}

		member(id) {
			return this.data.members[id] || { id: id, name: id || "Unknown", short: id || "Unknown", role: "", num: "", color: GREY, ini: initials(id), linked: false };
		}

		numText(m) {
			return m.num ? "··" + m.num : "";
		}

		subtree(id) {
			const d = this.data;
			const out = [id];
			for (let i = 0; i < out.length; i++) {
				d.order.forEach((o) => { if (d.members[o].parent === out[i] && out.indexOf(o) < 0) out.push(o); });
			}
			return out;
		}

		day(ms) {
			const start = (t) => new Date(t).setHours(0, 0, 0, 0);
			const diff = Math.round((start(this.now()) - start(ms)) / 86400000);
			if (diff === 0) return "Today";
			if (diff === 1) return "Yesterday";
			const d = new Date(ms);
			const year = d.getFullYear() !== new Date(this.now()).getFullYear() ? " " + d.getFullYear() : "";
			return d.getDate() + " " + MONTHS[d.getMonth()] + year;
		}

		when(ms) {
			return this.day(ms) === "Today" ? clock(ms) : this.day(ms);
		}

		preview(c) {
			let who = c.last_sender;
			if (!who) who = c.last_dir === "out" ? this.member(c.owners[0]).short : (c.contact_name || "").split(" ")[0];
			const kind = c.last_kind || "text";
			const text = c.last_text || (kind === "text" ? "" : "[" + kind + "]");
			return (who ? who + ": " : "") + text;
		}

		ownerText(c) {
			if (c.kind === "group") return "Group: " + c.owners.map((o) => this.member(o).short).join(", ");
			const m = this.member(c.owners[0]);
			return (m.short + " " + this.numText(m)).trim();
		}

		color(c) {
			return c.kind === "group" ? NAVY : this.member(c.owners[0]).color;
		}

		// ---------- actions ----------

		act(name, val) {
			const s = this.s;
			const reset = { member: "all", chip: "all", ptype: "all", q: "" };
			if (name === "retry") return this.load();
			if (name === "older") return this.loadOlder();
			if (name === "send") return this.sendReply();
			if (name === "suggest") return this.startSuggest(false);
			if (name === "moresugg") return this.startSuggest(true);
			if (name === "togglesugg") {
				this.sgHidden = !this.sgHidden;
				try { localStorage.setItem("twi_sg_hidden", this.sgHidden ? "1" : ""); } catch (e) { /* private mode */ }
				return this.drawSuggest();
			}
			if (name === "mic") return this.toggleMic();
			if (name === "asksugg") {
				const inp = this.el.reply.querySelector(".twi-ask-in");
				return this.startSuggest(true, inp ? inp.value : "");
			}
			if (name === "usesugg" || name === "sendsugg") {
				const r = this.reply;
				const text = r && r.sg && r.sg.items ? r.sg.items[cint(val)] : "";
				if (!text) return;
				if (name === "sendsugg") return this.sendReply(text);
				const ta = this.el.reply.querySelector(".twi-compose");
				if (!ta) return;
				ta.value = text;
				this.drafts.set(r.key, text);
				this.syncReply();
				ta.focus();
				return;
			}
			if (!this.data) {
				if (name === "view") { s.view = val; this.render(); }
				return;
			}
			if (name === "view") Object.assign(s, { view: val, pane: "list", info: false });
			else if (name === "member") s.member = val;
			else if (name === "chip") s.chip = val;
			else if (name === "old") s.old = !s.old;
			else if (name === "ptype") s.ptype = val;
			else if (name === "group") s.groupBy = val;
			else if (name === "sort") s.sort = val;
			else if (name === "saved") {
				const filters = { over4: { chip: "over4" }, leads: { chip: "needs", ptype: "Lead" }, groups: { chip: "groups" }, suppliers: { ptype: "Supplier" } };
				Object.assign(s, reset, { groupBy: "none" }, filters[val]);
			}
			else if (name === "pick") Object.assign(s, { sel: val, merged: false, pane: "thread" });
			else if (name === "open") Object.assign(s, reset, { view: "inbox", sel: val, merged: false, pane: "thread", info: false });
			else if (name === "column") Object.assign(s, reset, { view: "inbox", member: val, pane: "list" });
			else if (name === "one") s.merged = false;
			else if (name === "all") s.merged = true;
			else if (name === "back") s.pane = "list";
			else if (name === "info") s.info = true;
			else if (name === "close") s.info = false;
			this.$root.find(".twi-q").val(s.q);
			this.render();
			if (name === "view" || name === "open" || name === "column" || name === "back") this.restoreScroll();
		}

		restoreScroll() {
			["rail", "rows", "board", "map"].forEach((k) => {
				if (this.scroll[k] && this.el[k].clientHeight) this.el[k].scrollTop = this.scroll[k];
			});
			const box = this.el.msgs;
			if (box.clientHeight && !this.thread.needBottom && this.scroll.msgs) box.scrollTop = this.scroll.msgs;
		}

		// ---------- render ----------

		render() {
			const s = this.s;
			this.$root.toggleClass("twi-pane-list", s.pane === "list")
				.toggleClass("twi-pane-thread", s.pane === "thread")
				.toggleClass("twi-info-on", s.info);
			setHtml(this.el.views, toggles("twi-view", "view", VIEWS, s.view));

			const show = (key) => ["message", "inbox", "board", "map"].forEach((k) => this.el[k].classList.toggle("twi-hide", k !== key));
			if (!this.data) {
				setHtml(this.el.message, this.failed
					? `Could not load team chats. ${btn("twi-btn", "retry", "", "Try again")}`
					: "Loading team chats...");
				return show("message");
			}
			const d = this.data;
			const now = this.now();
			d.chats.forEach((c) => {
				if (c.needsRaw === undefined) c.needsRaw = !!c.needs;
				c.rawWait = c.needsRaw ? Math.max(0, Math.floor((now - c.waitTs) / 60000)) : 0;
				c.isOld = c.needsRaw && c.rawWait >= OLD_DAYS * 1440;
				c.old = c.isOld && !this.s.old;
				c.needs = c.needsRaw && !c.old;
				c.wait = c.needs ? c.rawWait : 0;
			});
			this.renderStats();
			if (!d.chats.length) {
				setHtml(this.el.message, "No team WhatsApp chats in this period.");
				return show("message");
			}
			show(s.view);
			if (s.view === "inbox") this.renderInbox();
			else if (s.view === "board") this.renderBoard();
			else this.renderMap();
		}

		renderStats() {
			const d = this.data;
			const waiting = d.chats.filter((c) => c.needs);
			const longest = waiting.reduce((a, c) => Math.max(a, c.wait), 0);
			const linked = d.order.filter((o) => d.members[o].linked).length;
			const stats = [
				[waiting.length, "waiting for reply", "twi-s-amber"],
				[fw(longest), "longest wait", "twi-s-red"],
				[d.chats.length, "active chats", ""],
				[linked + " of " + d.order.length, "numbers linked", ""],
			];
			setHtml(this.el.stats, stats.map((x) => `<div><b class="${x[2]}">${esc(x[0])}</b> <span>${x[1]}</span></div>`).join(""));
		}

		memberIds() {
			const s = this.s;
			const d = this.data;
			if (s.member === "me" && d.me) return new Set([d.me]);
			if (s.member !== "all" && d.members[s.member]) return new Set(this.subtree(s.member));
			s.member = "all";
			return null;
		}

		renderInbox() {
			const s = this.s;
			const d = this.data;
			const ids = this.memberIds();
			const inIds = (c) => !ids || c.owners.some((o) => ids.has(o));
			this.renderRail();

			const base = d.chats.filter(inIds);
			const chips = CHIPS.map((x) => [x[0], x[1] + " " + base.filter(CHIP_TEST[x[0]]).length]);
			setHtml(this.el.filters, `
				<div class="twi-line">${toggles("twi-chip", "chip", chips, s.chip)}${btn("twi-chip twi-oldchip" + (s.old ? " twi-on" : ""), "old", "", "Older waits " + base.filter((c) => c.isOld).length, `aria-pressed="${!!s.old}" title="Chats where the customer spoke last more than ${OLD_DAYS} days ago. Click to count them as waiting."`)}</div>
				<div class="twi-line">${toggles("twi-ptype", "ptype", PTYPES, s.ptype)}</div>
				<div class="twi-line twi-opts">
					<span>Group by ${toggles("twi-opt", "group", GROUPS, s.groupBy)}</span>
					<span>Sort ${toggles("twi-opt", "sort", SORTS, s.sort)}</span>
				</div>`);

			const q = s.q.trim().toLowerCase();
			const list = base.filter(CHIP_TEST[s.chip])
				.filter((c) => s.ptype === "all" || c.party_type === s.ptype)
				.filter((c) => {
					if (!q) return true;
					const hay = [c.party_name, c.contact_name, c.group, c.last_text]
						.concat(c.owners.map((o) => this.member(o).name + " " + this.member(o).num));
					return hay.join(" ").toLowerCase().indexOf(q) >= 0;
				});
			list.sort(s.sort === "waiting" ? byWaiting : byRecent);
			if (!s.sel || !d.byId.has(s.sel)) {
				s.sel = (list[0] || d.chats[0]).id;
				s.merged = false;
			}

			let rows = "";
			if (s.groupBy === "none") {
				rows = list.map((c) => this.rowHtml(c)).join("");
			} else {
				const groups = new Map();
				list.forEach((c) => {
					const keys = s.groupBy === "party" ? [c.pkey] : c.owners.filter((o) => !ids || ids.has(o));
					keys.forEach((k) => {
						if (!groups.has(k)) groups.set(k, []);
						groups.get(k).push(c);
					});
				});
				groups.forEach((chats, k) => {
					const waiting = chats.filter((c) => c.needs).length;
					let title;
					if (s.groupBy === "party") title = chats[0].party_name || chatName(chats[0]);
					else title = (this.member(k).name + " " + this.numText(this.member(k))).trim();
					const meta = chats.length + (chats.length === 1 ? " chat" : " chats") + (waiting ? ", " + waiting + " waiting" : "");
					rows += `<div class="twi-grouphead"><span class="twi-one">${esc(title)}</span><span>${meta}</span></div>`;
					rows += chats.map((c) => this.rowHtml(c)).join("");
				});
			}
			setHtml(this.el.rows, rows || '<div class="twi-empty">No chats match these filters.</div>');

			const cur = d.byId.get(s.sel);
			this.renderHead(cur);
			this.renderInfo(cur);
			this.ensureThread(cur);
			this.renderReply(cur);
			this.scrollIfNeeded();
		}

		renderRail() {
			const s = this.s;
			const d = this.data;
			const waiting = d.chats.filter((c) => c.needs);
			const count = (ids) => waiting.filter((c) => c.owners.some((o) => ids.indexOf(o) >= 0)).length;
			const row = (key, name, sub, ini, color, depth, n) => btn(
				"twi-member" + (s.member === key ? " twi-on" : ""), "member", key,
				`<span aria-hidden="true" class="twi-av" style="background:${color}">${esc(ini)}</span>
				<span class="twi-rt"><span class="twi-one twi-mname">${esc(name)}</span><span class="twi-one twi-rs">${esc(sub)}</span></span>
				${n ? `<span class="twi-badge" title="Chats waiting for our reply">${n}</span>` : ""}`,
				`title="${esc(name)}" aria-label="${esc(name + (n ? ", " + n + " waiting" : ""))}" aria-pressed="${s.member === key}" style="padding-left:${8 + depth * 14}px"`);

			let html = '<div class="twi-rl">WHOSE CHATS</div>';
			html += row("all", "All team", "Everyone below me", "All", NAVY, 0, waiting.length);
			const me = d.me ? this.member(d.me) : null;
			if (me) html += row("me", "My chats", me.num ? "Number " + this.numText(me) : "Not linked", "Me", "#1F6FEB", 0, count([d.me]));
			// When I am the single top of the tree, "My chats" stands for me and the rest moves up one level.
			const roots = d.order.filter((o) => (d.members[o].depth || 0) === 0);
			const hideMe = roots.length === 1 && roots[0] === d.me;
			d.order.forEach((o) => {
				if (hideMe && o === d.me) return;
				const m = d.members[o];
				const tree = this.subtree(o);
				const team = tree.length - 1;
				const sub = [m.linked ? this.numText(m) || "Linked" : "Not linked", team ? "team of " + team : ""].filter(Boolean).join(" · ");
				html += row(o, m.name, sub, m.ini, m.color, Math.max(0, (m.depth || 0) - (hideMe ? 1 : 0)), count(tree));
			});

			const saved = [
				["over4", "Waiting over 4 hours", waiting.filter((c) => c.wait >= 240).length],
				["leads", "Leads waiting", waiting.filter((c) => c.party_type === "Lead").length],
				["groups", "Customer groups", d.chats.filter((c) => c.kind === "group").length],
				["suppliers", "Suppliers", d.chats.filter((c) => c.party_type === "Supplier").length],
			];
			html += '<div class="twi-rl twi-rl-saved">SAVED VIEWS</div>';
			html += saved.map((v) => btn("twi-sv", "saved", v[0], `<span>${v[1]}</span><span class="twi-svn">${v[2]}</span>`)).join("");
			setHtml(this.el.rail, html);
		}

		rowHtml(c) {
			const isGroup = c.kind === "group";
			const name = chatName(c);
			const others = [];
			this.data.byParty.get(c.pkey).forEach((k) => {
				if (k.id === c.id) return;
				k.owners.forEach((o) => {
					const short = this.member(o).short;
					if (c.owners.indexOf(o) < 0 && others.indexOf(short) < 0) others.push(short);
				});
			});
			const selected = c.id === this.s.sel;
			return btn("twi-row" + (selected ? " twi-on" : ""), "pick", c.id, `
				<span aria-hidden="true" class="twi-rowav ${typeClass(c.party_type)}${isGroup ? " twi-square" : ""}">${esc(initials(name))}</span>
				<span class="twi-rowbody">
					<span class="twi-l1"><span class="twi-one twi-name">${esc(name)}</span><span class="twi-time">${esc(this.when(c.lastTs))}</span></span>
					<span class="twi-l2"><span class="twi-type ${typeClass(c.party_type)}">${esc(chatType(c))}</span><span class="twi-one">${esc(isGroup ? c.party_name : c.contact_name)}</span></span>
					<span class="twi-one twi-preview${c.needs ? " twi-strong" : ""}">${esc(this.preview(c))}</span>
					<span class="twi-l4">
						${dot(this.color(c))}
						<span class="twi-one twi-owner"><b>${esc(this.ownerText(c))}</b> ${others.length ? "· also " + esc(others.join(", ")) : ""}</span>
						<span class="twi-pill ${pillClass(c)}">${pillText(c)}</span>
						${c.needs && c.new_count ? `<span class="twi-new" title="New messages">${cint(c.new_count)}</span>` : ""}
					</span>
				</span>`, `aria-current="${selected}"`);
		}

		renderHead(cur) {
			const s = this.s;
			const isGroup = cur.kind === "group";
			const same = this.data.byParty.get(cur.pkey);
			const hasParty = !!(cur.party_type && cur.party);
			if (!hasParty) s.merged = false;
			const sub = isGroup
				? [cur.party_name, cur.party_type ? cur.party_type.toLowerCase() + " group" : "group"].filter(Boolean).join(" · ")
				: [cur.contact_name, cur.party_name].filter(Boolean).join(" · ");
			const seg = (on) => "twi-seg-btn" + (on ? " twi-on" : "");
			setHtml(this.el.thead, `
				${btn("twi-back", "back", "", ICON_BACK, 'aria-label="Back to chat list"')}
				<div class="twi-headname">
					<div class="twi-headline"><h2 class="twi-one">${esc(chatName(cur))}</h2><span class="twi-type ${typeClass(cur.party_type)}">${esc(chatType(cur))}</span></div>
					<div class="twi-one twi-sub">${esc(sub)}</div>
				</div>
				<div class="twi-seg">
					${btn(seg(!s.merged), "one", "", "This chat", `aria-pressed="${!s.merged}"`)}
					${hasParty ? btn(seg(s.merged), "all", "", "All team chats (" + same.length + ")", `aria-pressed="${s.merged}"`) : ""}
				</div>
				${btn("twi-ibtn twi-btn", "info", "", "Details")}`);

			let lane;
			if (s.merged) {
				lane = "Every chat our team has with " + (cur.party_name || cur.party) + ", on one timeline";
			} else if (isGroup) {
				lane = "Our members in this group: " + cur.owners.map((o) => this.member(o).short).join(", ");
			} else {
				const m = this.member(cur.owners[0]);
				lane = [m.name, m.role, m.num ? "number " + this.numText(m) : ""].filter(Boolean).join(" · ");
			}
			setHtml(this.el.lane, `${dot(s.merged ? NAVY : this.color(cur))}<span class="twi-one twi-grow">${esc(lane)}</span>
				<span class="twi-pill ${pillClass(cur)}">${pillText(cur)}</span>`);
		}

		renderInfo(cur) {
			const s = this.s;
			const hasParty = !!(cur.party_type && cur.party);
			const same = this.data.byParty.get(cur.pkey);
			let party = null;
			if (hasParty) {
				party = this.parties.get(cur.pkey);
				if (!party) this.loadParty(cur);
				party = this.parties.get(cur.pkey);
			}
			const info = party && party.data;
			const title = cur.party_name || (info && info.title) || chatName(cur);
			const route = info && info.route && info.route.charAt(0) === "/" && info.route.charAt(1) !== "/" ? info.route : null;
			let rows = "";
			if (info) {
				rows = (info.rows || []).map((r) => `<div class="twi-kv"><span>${esc(r[0])}</span><b>${esc(r[1])}</b></div>`).join("");
			} else if (!hasParty) {
				rows = '<div class="twi-muted">Not linked to a customer, lead or supplier.</div>';
			} else if (party && party.failed) {
				rows = '<div class="twi-muted">Could not load details.</div>';
			} else {
				rows = '<div class="twi-muted">Loading...</div>';
			}
			const who = same.map((c) => {
				const isGroup = c.kind === "group";
				const sub = isGroup ? "Group · " + c.owners.length + " of ours"
					: [this.numText(this.member(c.owners[0])), this.when(c.lastTs)].filter(Boolean).join(" · ");
				return btn("twi-who" + (c.id === cur.id && !s.merged ? " twi-on" : ""), "pick", c.id, `
					${dot(this.color(c))}
					<span class="twi-grow"><span class="twi-one twi-whoname">${esc(isGroup ? chatName(c) : this.member(c.owners[0]).name)}</span><span class="twi-one twi-whosub">${esc(sub)}</span></span>
					<span class="twi-pill ${pillClass(c)}">${shortPill(c)}</span>`);
			}).join("");
			setHtml(this.el.info, `
				${btn("twi-iclose twi-btn", "close", "", "Close")}
				<div>
					<div class="twi-ptitle">${esc(title)}</div>
					<div class="twi-sub">${esc([cur.contact_name, cur.party_type].filter(Boolean).join(" · "))}</div>
					${route ? `<div class="twi-erp"><a href="${esc(route)}">Open ${esc(cur.party_type)} in ERP</a></div>` : ""}
				</div>
				<div class="twi-kvs">${rows}</div>
				<div><div class="twi-cap">WHO TALKS TO THEM</div>${who}</div>`);
		}

		loadParty(cur) {
			const key = cur.pkey;
			const entry = {};
			this.parties.set(key, entry);
			const done = () => {
				if (this.parties.get(key) !== entry || !this.data) return;
				const now = this.data.byId.get(this.s.sel);
				if (now && now.pkey === key) this.renderInfo(now);
			};
			call("get_party", { party_type: cur.party_type, party: cur.party })
				.then((res) => { entry.data = res || { rows: [] }; done(); })
				.catch(() => { entry.failed = true; done(); });
		}

		// ---------- reply box ----------
		// Built once per chat, never on the 60 second refresh, so typing is not interrupted.

		renderReply(cur) {
			const key = this.s.merged ? "" : cur.id;
			if (this.reply && this.reply.key === key) {
				// same chat, but a new message came in or went out: the old suggestions no longer fit
				const r0 = this.reply;
				if (key && r0.stamp !== cur.last_at) {
					r0.stamp = cur.last_at;
					r0.auto = !!cur.needsRaw;
					if (r0.options && r0.options.length) this.initSuggest();
				}
				return;
			}
			this.drafts = this.drafts || new Map();
			const r = this.reply = { key: key, options: null, as: "", sending: false, error: "", stamp: cur.last_at, auto: !!cur.needsRaw, sg: null };
			if (!key) {
				setHtml(this.el.reply, `<div class="twi-reply-note">Pick “This chat” to reply. A reply always goes from one number, on one chat.</div>`);
				return;
			}
			setHtml(this.el.reply, `<div class="twi-reply-note">Checking who can reply here...</div>`);
			call("send_options", { chat_id: key }).then((res) => {
				if (this.reply !== r) return;
				r.options = res || [];
				r.as = r.options.length ? r.options[0].emp : "";
				this.drawReply();
			}).catch(() => {
				if (this.reply !== r) return;
				setHtml(this.el.reply, `<div class="twi-reply-note">Could not check who can reply here. Reload to try again.</div>`);
			});
		}

		drawReply() {
			const r = this.reply;
			if (this.rec) { try { this.rec.abort(); } catch (e) { /* already stopped */ } this.rec = null; }
			if (!r.options.length) {
				setHtml(this.el.reply, `<div class="twi-reply-note">You can read this chat, but a reply from this number is only for its owner.</div>`);
				return;
			}
			const from = r.options.length > 1
				? `<label>Send from <select class="twi-from" aria-label="Send from">${r.options.map((o) => `<option value="${esc(o.emp)}">${esc(o.me ? "My number" : o.name)} ··${esc(o.num)}${o.owner && !o.me ? " (this chat)" : ""}</option>`).join("")}</select></label>`
				: "";
			setHtml(this.el.reply, `
				<div class="twi-ask" data-r2a>
					<input type="text" class="twi-ask-in" maxlength="500" aria-label="Tell AI what to reply" placeholder="Tell AI what to reply, type or speak">
					${SPEECH ? `<button type="button" class="twi-ask-mic" data-act="mic" data-val="" title="Speak the instruction" aria-label="Speak the instruction">${ICON_MIC}</button>` : ""}
					<button type="button" class="twi-sg-more" data-act="asksugg" data-val="" data-r2b>Suggest</button>
					<button type="button" class="twi-sg-more" data-act="togglesugg" data-val="">Hide</button>
				</div>
				<div class="twi-sugg" data-r2s></div>
				<div class="twi-reply-from"><span class="twi-grow" data-r2="fromline"></span>${from}</div>
				<div class="twi-reply-row">
					<textarea class="twi-compose" rows="1" maxlength="4000" aria-label="Write a reply" placeholder="Write a reply"></textarea>
					<button type="button" class="twi-send" data-act="send" data-val=""></button>
				</div>
				<div class="twi-reply-err" role="alert"></div>`);
			this.el.reply.querySelector(".twi-compose").value = this.drafts.get(r.key) || "";
			this.syncReply();
			this.initSuggest();
		}

		// ---------- suggested replies (FinByz AI) ----------
		// Written only for a chat that waits for our reply; any other chat gets them on request, to save credits.

		initSuggest() {
			const r = this.reply;
			if (!r || !r.key || r.aiOff) return;
			r.sg = { state: "idle", items: [], error: "" };
			if (r.auto) this.startSuggest(false);
			else this.drawSuggest();
		}

		// Speak the instruction: the browser writes the words into the box, and the options come when the speaker stops.
		toggleMic() {
			const r = this.reply, inp = this.el.reply.querySelector(".twi-ask-in"), btn = this.el.reply.querySelector(".twi-ask-mic");
			const err = this.el.reply.querySelector(".twi-reply-err");
			if (!SPEECH || !r || !inp) return;
			if (this.rec) return this.rec.stop();
			const rec = this.rec = new SPEECH();
			rec.lang = "en-IN"; rec.interimResults = true; rec.continuous = false;
			const base = inp.value.trim() ? inp.value.trim() + " " : "";
			let failed = "";
			if (err) err.textContent = "";
			rec.onresult = (e) => {
				let t = "";
				for (let i = 0; i < e.results.length; i++) t += e.results[i][0].transcript;
				inp.value = (base + t).slice(0, 500);
				r.ask = inp.value; r.askTyping = true;
				this.drawSuggest();
			};
			rec.onerror = (e) => {
				failed = e.error === "not-allowed" || e.error === "service-not-allowed" ? "Allow the microphone for this site to speak the instruction."
					: e.error === "no-speech" || e.error === "aborted" ? " " : "Voice typing does not work in this browser. Type the instruction, or open this page in Chrome or Edge.";
			};
			rec.onend = () => {
				if (this.rec === rec) this.rec = null;
				if (btn) btn.classList.remove("twi-on");
				if (this.reply !== r) return;
				if (failed.trim() && err) err.textContent = failed;
				if (!failed && inp.value.trim()) this.startSuggest(true, inp.value);
			};
			try { rec.start(); if (btn) btn.classList.add("twi-on"); } catch (e) { this.rec = null; }
		}

		startSuggest(fresh, instruction) {
			const r = this.reply;
			if (!r || !r.key || !r.options || !r.options.length || (r.sg && r.sg.state === "loading")) return;
			const sg = r.sg = { state: "loading", items: [], error: "" };
			r.askTyping = false;
			this.drawSuggest();
			frappe.call({ method: AI, type: "POST", args: { chat_id: r.key, as_employee: r.as, refresh: fresh ? 1 : 0, instruction: String(instruction || "").trim() } }).then((res) => {
				if (this.reply !== r || r.sg !== sg) return;
				const m = (res && res.message) || {};
				if (m.available === false) { r.aiOff = true; r.sg = null; return this.drawSuggest(); }
				sg.items = m.replies || [];
				sg.error = m.error || "";
				sg.state = "ready";
				this.drawSuggest();
			}, () => {
				if (this.reply !== r || r.sg !== sg) return;
				sg.state = "ready";
				sg.error = "Could not get suggestions just now.";
				this.drawSuggest();
			});
		}

		drawSuggest() {
			if (this.sgHidden === undefined) {
				try { this.sgHidden = !!localStorage.getItem("twi_sg_hidden"); } catch (e) { this.sgHidden = false; }
			}
			const r = this.reply;
			const box = this.el.reply.querySelector("[data-r2s]");
			if (!r || !box) return;
			const sg = r.sg;
			// The instruction row stays; the options fold away while the user writes or speaks, and come back when the boxes are empty.
			const ask = this.el.reply.querySelector("[data-r2a]"), ta = this.el.reply.querySelector(".twi-compose");
			const inp = ask && ask.querySelector(".twi-ask-in");
			if (ask) ask.classList.toggle("twi-ask-on", !!sg && !this.sgHidden);
			if (inp && !inp.value.trim()) r.askTyping = false;
			const typing = !!(ta && ta.value.trim()) || !!r.askTyping;
			const go = ask && ask.querySelector("[data-r2b]");
			if (go) go.textContent = inp && inp.value.trim() ? "Suggest" : sg && sg.state === "ready" && sg.items.length ? "Other options" : "Suggest";
			let html = "";
			if (!sg) html = "";
			else if (this.sgHidden) html = `<div class="twi-sg-head"><span>AI suggestions are hidden</span><button type="button" class="twi-sg-more" data-act="togglesugg" data-val="">Show</button></div>`;
			else if (sg.state === "idle") html = "";
			else if (sg.state === "loading") html = `<span class="twi-sg-note">Writing reply options...</span>`;
			else if (!sg.items.length) html = `<span class="twi-sg-note">${esc(sg.error || "No suggestion for this chat.")}</span><button type="button" class="twi-sg-more" data-act="moresugg" data-val="">Try again</button>`;
			else if (typing) html = "";
			else {
				html = `<div class="twi-sg-list">${sg.items.map((t, i) => `<div class="twi-sg">
						<button type="button" class="twi-sg-text" data-act="usesugg" data-val="${i}" title="${esc(t)}"><span>${sgParts(t).map(esc).join('<i class="twi-sg-sep"></i>')}</span></button>
						<button type="button" class="twi-sg-send" data-act="sendsugg" data-val="${i}" title="${sgParts(t).length > 1 ? "Send these as " + sgParts(t).length + " messages" : "Send this reply now"}">Send${sgParts(t).length > 1 ? " " + sgParts(t).length : ""}</button>
					</div>`).join("")}</div>`;
			}
			box.innerHTML = html;
			box.classList.toggle("twi-sugg-on", !!html);
		}

		syncReply() {
			const r = this.reply, box = this.el.reply;
			const ta = box.querySelector(".twi-compose");
			if (!r || !ta) return;
			const o = r.options.find((x) => x.emp === r.as) || r.options[0];
			const first = String(o.name || "").split(" ")[0];
			const own = r.options.find((x) => x.owner);
			const other = own && !o.owner ? " This chat is on " + String(own.name || "").split(" ")[0] + "’s number, so the customer gets this in a separate chat." : "";
			const line = box.querySelector("[data-r2]");
			line.textContent = (o.me
				? "Goes from your number ··" + o.num + "."
				: "Goes from " + first + "’s number ··" + o.num + ". The customer sees " + first + "; ERP records that you sent it.") + other;
			line.title = line.textContent;
			line.classList.toggle("twi-wrap", !!other);  // the separate-chat warning is always shown in full
			const b = box.querySelector(".twi-send");
			b.textContent = r.sending ? "Sending..." : o.me ? "Send" : "Send as " + first;
			b.disabled = r.sending || !ta.value.trim();
			ta.disabled = r.sending;
			ta.style.height = "auto";
			ta.style.height = Math.min(ta.scrollHeight + 2, 140) + "px";
			box.querySelector(".twi-reply-err").textContent = r.error || "";
		}

		sendReply(ready) {
			const r = this.reply;
			const ta = this.el.reply.querySelector(".twi-compose");
			const text = typeof ready === "string" ? ready : ta ? ta.value : "";
			if (!r || !ta || r.sending || !text.trim()) return;
			r.sending = true;
			r.error = "";
			this.syncReply();
			this.el.reply.classList.add("twi-sending");
			const done = () => this.el.reply.classList.remove("twi-sending");
			// A blank line starts a new message: a suggestion of two or three short messages goes out as that many.
			const parts = text.split(/\n\s*\n/).map((x) => x.trim()).filter(Boolean);
			const one = (t) => frappe.call({ method: API + "send_reply", type: "POST", args: { chat_id: r.key, text: t, as_employee: r.as } });
			parts.slice(1).reduce((p, t) => p.then(() => one(t)), one(parts[0])).then(() => {
				done();
				if (typeof ready !== "string") this.drafts.delete(r.key);
				r.sg = null;
				this.drawSuggest();
				r.sending = false;
				if (this.reply === r) { if (typeof ready !== "string") ta.value = ""; this.syncReply(); ta.focus(); }
				const t = this.thread;
				const p = r.key.split("|");
				if (p[0] === "d" && r.as !== p[1]) {
					// sent from another number: that is its own chat with the same customer, so open it
					if (this.s.sel === r.key && !this.s.merged) this.s.sel = "d|" + r.as + "|" + p[2];
				} else if (t.key === "c:" + r.key) { t.needBottom = true; t.loading = true; this.fetchLatest(t); }
				this.load();
			}, (xhr) => {
				done();
				r.sending = false;
				let msg = "";
				try { msg = JSON.parse(JSON.parse(xhr.responseJSON._server_messages)[0]).message; } catch (e) { /* keep default */ }
				r.error = frappe.utils.html2text ? frappe.utils.html2text(msg || "") : "";
				r.error = (r.error || "").trim() || "The message was not sent. Please try again.";
				if (this.reply === r) this.syncReply();
			});
		}

		// ---------- thread ----------

		threadArgs(cur) {
			return this.s.merged ? { party_type: cur.party_type, party: cur.party } : { chat_id: cur.id };
		}

		ensureThread(cur) {
			const s = this.s;
			const key = s.merged ? "p:" + cur.pkey : "c:" + cur.id;
			const stamp = s.merged ? this.data.byParty.get(cur.pkey).map((c) => c.id + c.last_at).sort().join() : cur.last_at;
			let t = this.thread;
			if (t.key !== key) {
				t = this.thread = { key: key, stamp: stamp, args: this.threadArgs(cur), messages: [], hasMore: false, loading: true, needBottom: true };
				this.scroll.msgs = 0;
				this.atEnd = true;
				this.renderMessages();
				this.fetchLatest(t);
			} else if (!t.loading && (t.stamp !== stamp || (t.failed && t.failedAt !== this.data.at))) {
				t.stamp = stamp;
				t.loading = true;
				this.fetchLatest(t);
			}
		}

		fetchLatest(t) {
			call("get_thread", Object.assign({ limit: 60 }, t.args)).then((res) => {
				if (this.thread !== t) return;
				const fresh = (res && res.messages) || [];
				const names = new Set(fresh.map((m) => m.name));
				// Keep older pages already loaded, as long as the new batch joins up with them.
				const joins = t.messages.some((m) => names.has(m.name));
				const older = joins ? t.messages.filter((m) => !names.has(m.name) && m.at <= fresh[0].at) : [];
				const box = this.el.msgs;
				const atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 40;
				const top = box.scrollTop;
				if (!older.length) t.hasMore = !!(res && res.has_more);
				t.messages = older.concat(fresh);
				t.loading = false;
				t.failed = false;
				if (atBottom) t.needBottom = true;
				const stick = t.needBottom;
				this.renderMessages();
				if (!stick) box.scrollTop = top;
				// The chat may have moved on while this request was running.
				if (this.data && this.s.view === "inbox") this.render();
			}).catch(() => {
				if (this.thread !== t) return;
				t.loading = false;
				t.failed = true;
				t.failedAt = this.data && this.data.at;
				this.renderMessages();
			});
		}

		loadOlder() {
			const t = this.thread;
			if (t.loading || !t.messages.length) return;
			t.loading = true;
			this.renderMessages();
			call("get_thread", Object.assign({ limit: 60, before: t.messages[0].at }, t.args)).then((res) => {
				if (this.thread !== t) return;
				const have = new Set(t.messages.map((m) => m.name));
				const older = ((res && res.messages) || []).filter((m) => !have.has(m.name));
				const box = this.el.msgs;
				const height = box.scrollHeight;
				const top = box.scrollTop;
				t.messages = older.concat(t.messages);
				t.hasMore = !!(res && res.has_more) && older.length > 0;
				t.loading = false;
				this.renderMessages();
				box.scrollTop = box.scrollHeight - height + top;
			}).catch(() => {
				if (this.thread !== t) return;
				t.loading = false;
				this.renderMessages();
			});
		}

		renderMessages() {
			const t = this.thread;
			const d = this.data;
			const box = this.el.msgs;
			let html = "";
			if (t.hasMore) html += btn("twi-older twi-btn", "older", "", t.loading ? "Loading..." : "Load older messages");
			if (!t.messages.length) {
				html += `<div class="twi-empty">${t.loading ? "Loading messages..." : t.failed ? "Could not load messages." : "No messages."}</div>`;
			}
			let lastDay = "";
			t.messages.forEach((m) => {
				const at = parseTime(m.at);
				const day = this.day(at);
				if (day !== lastDay) {
					html += `<div class="twi-day">${esc(day)}</div>`;
					lastDay = day;
				}
				html += this.messageHtml(m, at, d);
			});
			if (!setHtml(box, html)) return;
			// Images change the height after they load.
			box.querySelectorAll("img").forEach((img) => {
				if (img.complete) return;
				img.addEventListener("load", () => {
					if (this.thread === t && this.atEnd && box.clientHeight) box.scrollTop = box.scrollHeight;
				}, { once: true });
			});
			this.scrollIfNeeded();
		}

		// A hidden list has no height, so wait until the messages are on screen.
		scrollIfNeeded() {
			const t = this.thread;
			const box = this.el.msgs;
			if (t.needBottom && t.messages.length && box.clientHeight) {
				box.scrollTop = box.scrollHeight;
				this.scroll.msgs = box.scrollTop;
				this.atEnd = true;
				t.needBottom = false;
			}
		}

		messageHtml(m, at, d) {
			const out = m.dir === "out";
			const member = m.emp ? this.member(m.emp) : null;
			const chat = d.byId.get(m.chat_id);
			const group = m.group || "";
			let who = "";
			if (this.s.merged) {
				if (out) {
					const short = group || !member ? String(m.sender || "").split(" ")[0] : member.short;
					who = short + (group ? " in " + group : member && member.num ? " from " + this.numText(member) : "");
				} else if (group) {
					who = m.sender + " in " + group;
				} else {
					who = (m.sender || (chat && chat.contact_name) || "Contact") + (member ? " to " + member.short : "");
				}
			} else if (group) {
				who = m.sender || (out && member ? member.name : "");
			}
			if (out && m.by) who = (who ? who + " \u00b7 " : "") + "sent by " + m.by;
			const kind = m.kind || "text";
			const body = linkify(m.html || "");
			let file = "";
			if (m.attach && /^(\/(?!\/)|https?:\/\/)/i.test(m.attach)) {
				const url = esc(m.attach);
				const label = m.file_name || kind;
				file = kind === "image"
					? `<a class="twi-img" href="${url}" target="_blank" rel="noopener noreferrer"><img src="${url}" alt="${esc(label)}"></a>`
					: `<a class="twi-file" href="${url}" target="_blank" rel="noopener noreferrer">${ICON_FILE}<span>${esc(label)}</span></a>`;
			}
			const missing = !file && !body && kind !== "text" ? `<div class="twi-muted">[${esc(kind)} not stored]</div>` : "";
			// Plain text keeps its line breaks, marked up text already has them.
			const plain = /<(br|p|div|ul|ol)[\s/>]/i.test(body) ? "" : " twi-plain";
			const color = out && member ? member.color : "#3B4556";
			return `<div class="twi-msg ${out ? "twi-out" : "twi-in"}"><div class="twi-bubble">
				${who ? `<div class="twi-sender" style="color:${color}">${esc(who)}</div>` : ""}
				${file}${missing}
				${body ? `<div class="twi-text${plain}">${body}</div>` : ""}
				<div class="twi-at">${clock(at)}</div>
			</div></div>`;
		}

		// ---------- team board and customer map ----------

		activeMembers() {
			const d = this.data;
			const used = new Set();
			d.chats.forEach((c) => c.owners.forEach((o) => used.add(o)));
			return d.order.filter((o) => used.has(o)).concat(Array.from(used).filter((o) => !d.members[o]));
		}

		renderBoard() {
			const cols = this.activeMembers().map((o) => {
				const chats = this.data.chats.filter((c) => c.owners.indexOf(o) >= 0).sort(byWaiting);
				const waiting = chats.filter((c) => c.needs);
				return { id: o, chats: chats, waiting: waiting.length, longest: waiting.length ? waiting[0].wait : 0 };
			}).sort((a, b) => b.waiting - a.waiting || b.longest - a.longest);

			setHtml(this.el.cols, cols.map((col) => {
				const m = this.member(col.id);
				const cards = col.chats.map((c) => btn("twi-card" + (c.needs ? " twi-needs" : ""), "open", c.id, `
					<span class="twi-cardtop"><span class="twi-one twi-cardname">${esc(chatName(c))}</span><span class="twi-type ${typeClass(c.party_type)}">${esc(chatType(c))}</span></span>
					<span class="twi-clamp">${esc(this.preview(c))}</span>
					<span class="twi-cardfoot"><span class="twi-pill ${pillClass(c)}">${pillText(c)}</span><span>${esc(this.when(c.lastTs))}</span></span>`)).join("");
				return `<div class="twi-col">
					${btn("twi-colhead", "column", col.id, `
						<span aria-hidden="true" class="twi-av twi-av-lg" style="background:${m.color}">${esc(m.ini)}</span>
						<span class="twi-grow"><span class="twi-one twi-colname">${esc(m.name)}</span><span class="twi-one twi-whosub">${esc([m.role, this.numText(m)].filter(Boolean).join(" · "))}</span></span>`)}
					<div class="twi-colstats">
						<span><b>${col.chats.length + (col.chats.length === 1 ? " chat" : " chats")}</b></span>
						<span class="${col.waiting ? "twi-red" : ""}"><b>${col.waiting}</b> waiting</span>
						<span class="twi-one">${col.waiting ? "longest " + fw(col.longest) : "all replied"}</span>
					</div>
					<div class="twi-cards">${cards}</div>
				</div>`;
			}).join(""));
		}

		renderMap() {
			const active = this.activeMembers();
			const rows = Array.from(this.data.byParty.values())
				.map((chats) => ({ chats: chats, wait: chats.reduce((a, c) => Math.max(a, c.wait), 0), last: chats.reduce((a, c) => Math.max(a, c.lastTs), 0) }))
				.sort((a, b) => b.wait - a.wait || b.last - a.last);
			const head = active.map((o) => {
				const m = this.member(o);
				return `<th scope="col" title="${esc(m.name)}"><span class="twi-mapcol">${dot(m.color)}${esc(m.short)}</span></th>`;
			}).join("");
			const body = rows.map((row) => {
				const first = row.chats.find((c) => c.kind === "direct") || row.chats[0];
				const name = first.party_name || chatName(first);
				const type = first.party_type || "Other";
				const cells = active.map((o) => {
					const mine = row.chats.filter((c) => c.owners.indexOf(o) >= 0)
						.sort((a, b) => b.wait - a.wait || (a.kind === "group") - (b.kind === "group") || b.lastTs - a.lastTs);
					if (!mine.length) return "<td></td>";
					const c = mine[0];
					const aria = this.member(o).short + " with " + name + ": " + pillText(c);
					return `<td>${btn("twi-cell " + pillClass(c), "open", c.id, shortPill(c) + (c.kind === "group" ? " · G" : ""), `aria-label="${esc(aria)}"`)}</td>`;
				}).join("");
				return `<tr><th scope="row" class="twi-stick">
					<div class="twi-headline"><span class="twi-one twi-mapname">${esc(name)}</span><span class="twi-type ${typeClass(first.party_type)}">${esc(type)}</span></div>
					<div class="twi-sub">${esc(first.contact_name)}</div></th>${cells}</tr>`;
			}).join("");
			setHtml(this.el.table, `<table class="twi-table" style="min-width:${220 + active.length * 90}px">
				<thead><tr><th scope="col" class="twi-stick twi-partyhead">Party</th>${head}</tr></thead>
				<tbody>${body}</tbody></table>`);
		}
	}

	frappe.pages[PAGE].on_page_load = function (wrapper) {
		wrapper.twi = new TeamInbox(wrapper);
	};
	frappe.pages[PAGE].on_page_show = function (wrapper) {
		if (wrapper.twi) wrapper.twi.start();
	};
	frappe.pages[PAGE].on_page_hide = function (wrapper) {
		if (wrapper && wrapper.twi) wrapper.twi.stop();
	};
})();
