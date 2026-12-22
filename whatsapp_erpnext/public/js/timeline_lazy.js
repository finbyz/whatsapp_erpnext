// Customer, Lead, Supplier and Project: draw the timeline 30 entries at a time while scrolling, instead of all of it on opening.
// Long-running customers have 1,500+ entries (mostly call logs), about 59,000 page elements (22 Dec 2026).
(function () {
	const DOCTYPES = ["Customer", "Lead", "Supplier", "Project"];
	const PAGE = 30;
	const Base = window.frappe && frappe.ui && frappe.ui.BaseTimeline;
	if (!Base || Base.prototype.lazy_show) return;
	const proto = Base.prototype;
	const render_all = proto.render_timeline_items;
	const insert_by_date = proto.add_timeline_items_based_on_creation;
	const newest_first = (a, b) => new Date(b.creation) - new Date(a.creation);

	proto.render_timeline_items = function () {
		if (!this.frm || !DOCTYPES.includes(this.frm.doctype)) return render_all.call(this);
		this.timeline_items_wrapper.empty();
		this.timeline_items = [];
		this.doc_info = this.frm.get_docinfo() || {};
		const start = () => {
			this.timeline_items.sort(newest_first);
			// a refresh of the same record keeps what was already on screen
			const keep = this.lazy_doc === this.frm.docname ? this.lazy_shown || 0 : 0;
			this.lazy_doc = this.frm.docname;
			this.lazy_shown = 0;
			// a link to one comment or email must find it on the page
			const id = decodeURIComponent((window.location.hash || "").slice(1));
			const linked = id ? this.timeline_items.findIndex((i) => i.id === id || i.name === id) + 1 : 0;
			this.lazy_show(Math.max(PAGE, keep, linked));
		};
		this.lazy_comments();
		const response = this.prepare_timeline_contents();
		if (response instanceof Promise) response.then(start);
		else start();
	};

	// comments are the slowest part to build (383 took 245 ms): build each one only when it is shown
	proto.lazy_comments = function () {
		const make = Object.getPrototypeOf(this).get_comment_timeline_item;
		if (!make) return;
		this.get_comment_timeline_item = (comment) => {
			const item = make.call(Object.create(this, { get_comment_timeline_content: { value: () => "" } }), comment);
			let content;
			Object.defineProperty(item, "content", {
				get: () => (content = content || this.get_comment_timeline_content(comment)),
			});
			return item;
		};
	};

	proto.lazy_show = function (count) {
		const next = this.timeline_items.slice(this.lazy_shown, this.lazy_shown + count);
		next.forEach((item) => this.add_timeline_item(item, true));
		this.lazy_shown += next.length;
		this.lazy_footer();
	};

	proto.lazy_footer = function () {
		this.lazy_observer && this.lazy_observer.disconnect();
		this.lazy_more && this.lazy_more.remove();
		const left = this.timeline_items.length - this.lazy_shown;
		if (left <= 0) return;
		this.lazy_more = $(`<div class="timeline-item timeline-lazy-more"><div class="timeline-content">
			<button class="btn btn-default btn-xs lazy-next">${__("Load older activity")}</button>
			<button class="btn btn-default btn-xs lazy-all">${__("Show all")} (${left})</button>
		</div></div>`);
		this.lazy_more.find(".lazy-next").on("click", () => this.lazy_show(PAGE));
		this.lazy_more.find(".lazy-all").on("click", () => this.lazy_show(left));
		this.timeline_items_wrapper.after(this.lazy_more);
		if (!window.IntersectionObserver) return;
		let root = this.lazy_more[0].parentElement;
		while (root && !/(auto|scroll)/.test(getComputedStyle(root).overflowY)) root = root.parentElement;
		if (root === document.body || root === document.documentElement) root = null;
		this.lazy_observer = new IntersectionObserver(
			(entries) => entries.some((e) => e.isIntersecting) && this.lazy_show(PAGE),
			{ root, rootMargin: "600px 0px" }
		);
		this.lazy_observer.observe(this.lazy_more[0]);
	};

	// "Load More Communications": entries older than what is on screen wait for their turn
	proto.add_timeline_items_based_on_creation = function (items) {
		if (!this.frm || !DOCTYPES.includes(this.frm.doctype)) return insert_by_date.call(this, items);
		const shown = this.timeline_items.slice(0, this.lazy_shown).filter((i) => i.name !== "load-more");
		const waiting = this.timeline_items.slice(this.lazy_shown);
		const last = shown.length ? new Date(shown[shown.length - 1].creation) : new Date(0);
		const now = waiting.length ? items.filter((i) => new Date(i.creation) > last) : items;
		insert_by_date.call(this, now);
		const later = items.filter((i) => !now.includes(i));
		this.timeline_items = shown.concat(now).sort(newest_first).concat(waiting.concat(later).sort(newest_first));
		this.lazy_shown = shown.length + now.length;
		this.lazy_footer();
	};
})();
