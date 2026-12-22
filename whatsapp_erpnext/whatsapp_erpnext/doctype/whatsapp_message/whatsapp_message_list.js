// Team WhatsApp (22 Dec 2026): show what kind of message each row is, and which rows came from team numbers.
frappe.listview_settings["WhatsApp Message"] = {
	add_fields: ["source", "content_type", "attach", "type"],
	get_indicator(doc) {
		const media = {image: "Image", video: "Video", audio: "Audio", document: "Document"}[doc.content_type];
		const label = (doc.type === "Outgoing" ? "Sent" : "Received") + (media ? " · " + media : "");
		return [label, doc.source === "Team WhatsApp" ? "blue" : "gray", "type,=," + doc.type];
	},
};
