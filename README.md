# WhatsApp ERPNext

Send ERPNext notifications and documents on WhatsApp through the Meta WhatsApp Cloud API, and keep every message,
its delivery status and the customer's replies inside ERPNext.

Built and maintained by [FinByz Tech Pvt Ltd](https://finbyz.tech). Licence: GNU GPL v3 (see `license.txt`).

## What it does

- **WhatsApp as a Notification channel.** Adds "WhatsApp" to the Channel list of the standard Notification doctype.
  Any Notification event Frappe supports (New, Save, Submit, Cancel, Value Change, Days Before / After, Method)
  can send an approved WhatsApp template to a mobile number taken from a field on the document.
- **WhatsApp Templates.** Create a template in ERPNext and it is submitted to Meta for approval; edits and
  deletes are sent to Meta too. "Fetch" pulls the templates that already exist in your WhatsApp Business account.
  Template status (for example approved or rejected) is updated from Meta's webhook.
- **Documents as attachments.** With "Attach Print" on the Notification and a DOCUMENT header on the template, the
  PDF of the document is sent with the message.
- **Send from the form.** Sales Invoice, Sales Order, Quotation, Delivery Note, Purchase Order, Payment Entry and
  Issue get a "Send WhatsApp Message" menu item: pick a WhatsApp Notification, confirm the mobile number, send.
- **WhatsApp Message log.** Every outgoing and incoming message is saved as a WhatsApp Message with direction,
  status (sent, delivered, read, failed), the linked document, contact and party, and the reason when Meta
  reports a failure.
- **Incoming messages.** The webhook stores text, image, audio, video and document messages, downloads media into
  ERPNext and links the message to the Contact (and its Customer or Supplier) by phone number.
- **Retries.** Failed messages are retried by the scheduler up to 5 times; you can also retry one by hand.
- **WhatsApp Chat page.** `/app/whatsapp-chat` lists conversations by contact, shows the thread and lets a user
  reply as free text. Meta accepts free-text replies only within 24 hours of the customer's last message.
- **Comments on the linked document (optional).** When turned on, each message is also added as a comment on the
  document it belongs to, so the timeline shows the WhatsApp conversation. Choose Incoming, Outgoing or Both.
- **Live chats from Team WhatsApp (optional).** With "Show chats from Team WhatsApp" on in WhatsApp Settings, Customer,
  Lead, Supplier and Job Applicant show the party's chats live from your Team WhatsApp, above the stored messages. Nothing of it is stored in ERPNext.
- **Claude through Team WhatsApp (optional).** With "Claude uses Team WhatsApp" on as well, Claude reads and sends WhatsApp
  through your Team WhatsApp, with the rights the signed-in user has there.
- **WhatsApp Manager role** for the people who manage settings and templates.

## Requirements

- Frappe Framework and ERPNext version 16 (branch `version-16` of this repo).
- A Meta WhatsApp Business account with the WhatsApp Cloud API: a phone number ID, the business account ID and a
  permanent access token.

## Install

```bash
bench get-app https://github.com/finbyz/whatsapp_erpnext --branch version-16
bench --site your-site install-app whatsapp_erpnext
```

On Frappe Cloud, add the app from the Marketplace to your bench and install it on the site.

## Set up

1. **WhatsApp Settings**: enter the access token, API URL (`https://graph.facebook.com`), API version, phone number
   ID, business account ID and a webhook verify token of your choice.
2. **Webhook in Meta**: in your Meta app, set the callback URL to
   `https://your-site/api/method/whatsapp_erpnext.utils.webhook.webhook`, the verify token to the one you entered,
   and subscribe to `messages` and `message_template_status_update`.
3. **Signature check (recommended)**: put your Meta app secret in the site config as `whatsapp_app_secret`. The
   webhook then rejects any POST that Meta did not sign.
4. **Templates**: create WhatsApp Templates (or click Fetch) and wait for Meta's approval.
5. **Notifications**: create a Notification, set Channel to WhatsApp, pick the template, set the event and the
   recipient field that holds the mobile number.
6. **Comments (optional)**: tick "Create Comment on Linked Document" in WhatsApp Settings, or set
   `whatsapp_create_comment_on_linked_doc: 1` in the site config.

## Notes

- `override/notification.py` adapts code from Frappe Framework's Notification doctype (MIT licence); its notice is
  kept in that file.
- Meta charges for WhatsApp conversations under its own pricing; this app does not add any charge.

## Support

[finbyz.tech/contact](https://finbyz.tech/contact)
