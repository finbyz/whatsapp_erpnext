
import ast
import json
import frappe ,re
import requests
from frappe.model.document import Document
from frappe.utils.safe_exec import get_safe_globals
from frappe.integrations.utils import make_post_request
from datetime import datetime

def send_template_message(self, doc: Document, contact_no=None):
    """Specific to Document Event triggered Server Scripts."""
    if not self.enabled:
        return

    doc_data = doc.as_dict()
    if self.condition:
        # check if condition satisfies
        if not frappe.safe_eval(self.condition, get_safe_globals(), dict(doc=doc_data)):
            return

    template = frappe.db.get_value(
        "WhatsApp Templates", self.custom_whatsapp_template, fieldname="*"
    )

    if template:
        document = None  # the uploaded print, shared by all recipients
        for row in self.recipients:
            # Use provided contact_no first, otherwise get from document field
            mobile_number = contact_no
            
            if not mobile_number and row.receiver_by_document_field != "owner":
                mobile_number = doc.get(row.receiver_by_document_field)
            
            if mobile_number:
                    # Get contact details from phone number
                    contact_query = f"""
					SELECT 
                        c.name, 
                        dl.link_doctype, 
                        dl.link_name 
                        FROM 
                            `tabContact` AS c 
                        JOIN 
                            `tabContact Phone` AS cp 
                            ON cp.parent = c.name 
                        JOIN 
                            `tabDynamic Link` AS dl 
                            ON dl.parent = c.name 
                        WHERE 
                            LENGTH(cp.phone) >= 10
                            AND cp.phone = %(phone)s
                        ORDER BY 
						CASE dl.link_doctype
							WHEN 'Customer' THEN 1
							WHEN 'Lead' THEN 2
							ELSE 3
						END,
						c.modified DESC
					LIMIT 1;
				"""

                    contact_details = frappe.db.sql(contact_query, {"phone": mobile_number}, as_dict=True)
                    error_field = ""

                    link_to = ""
                    link_name = ""
                    contact_name = ""
                    if contact_details:
                        contact = contact_details[0]
                        link_to = contact.get("link_doctype", "")
                        link_name = contact.get("link_name", "")
                        contact_name = contact.get("name", "")

                    data = {
                        "messaging_product": "whatsapp",
                        "to": mobile_number,
                        "link_to": link_to,
                        "link_name": link_name,
                        "contact": contact_name,
                        "document_name": doc_data["doctype"],
                        "doctype_link_name": doc_data["name"],
                        "message_datetime": frappe.utils.now(),
                        "date": frappe.utils.today(),
                        "error_field": error_field,
                        "type": "template",
                        "template": {
                            "name": self.custom_whatsapp_template,
                            "language": {"code": template.language_code},
                            "components": [],
                        },
                    }

                    # Pass parameter values
                    if self.fields:
                        parameters = []
                        template_text = template.get("template") or ""
                        uses_named_parameters = bool(
                            re.search(r"\{\{\s*[A-Za-z_][A-Za-z0-9_]*\s*\}\}", template_text)
                        )
                        for field in self.fields:
                            # Get the raw value first, then format if needed
                            field_value = doc.get(field.field_name)
                            
                            # If value exists, convert to string and strip whitespace
                            if field_value is not None:
                                field_value = str(field_value).strip()
                            else:
                                field_value = ""
                            
                            parameter = {
                                "type": "text",
                                "text": field_value
                            }
                            if uses_named_parameters:
                                parameter["parameter_name"] = (
                                    getattr(field, "parameter_name", None) or field.field_name
                                )
                            parameters.append(parameter)

                        data['template']["components"] = [{
                            "type": "body",
                            "parameters": parameters
                        }]

                        if template.buttons:
                            buttons = frappe.parse_json(template.buttons)

                            for idx, btn in enumerate(buttons):
                                button_component = {
                                    "type": "button",
                                    "index": str(idx),
                                }
                                if btn['type'] == 'URL':
                                    button_component["sub_type"] = "url"
                                    button_component["parameters"] = [
                                        {
                                            "type": "text",
                                            "text": doc.get(self.fields[idx].field_name)  # actual value from doc
                                        }
                                    ]

                                elif btn['type'] == 'QUICK_REPLY':
                                    button_component["sub_type"] = "quick_reply"
                                    # Quick reply buttons generally don’t need dynamic parameters,
                                    # they just use the template text itself.
                                    # But if you want dynamic, you can still inject:
                                    if self.fields and idx < len(self.fields):
                                        button_component["parameters"] = [
                                            {
                                                "type": "payload",
                                                "payload": doc.get(self.fields[idx].field_name)
                                            }
                                        ]

                                else:
                                    button_component["sub_type"] = btn['type'].lower()
                                data['template']["components"].append(button_component)



                    label = None
                    
                    if self.attach_print:
                        if template.get("header_type") == "DOCUMENT":
                            if not document:
                                try:
                                    document = upload_print(self, doc_data)
                                except Exception as e:
                                    # the template needs its document, so without it nothing can be sent
                                    frappe.log_error(
                                        title="WhatsApp Media Upload Failed",
                                        message=f"{doc_data['doctype']} {doc_data['name']}: {e}\n\n{frappe.get_traceback()}",
                                    )
                                    frappe.msgprint(
                                        frappe._("WhatsApp message not sent: the PDF could not be made or uploaded. The reason is in the Error Log."),
                                        indicator="red",
                                        alert=True,
                                    )
                                    return

                            data["template"]["components"].append(
                                {
                                    "type": "header",
                                    "parameters": [{"type": "document", "document": document}],
                                }
                            )

                        label = f"{doc_data['doctype']} - {doc_data['name']}"

                    notify(self, data, label)


def upload_print(self, doc_data):
    """Make the PDF, upload it to Meta and return the document parameter of the template header.

    Sent by media ID, not by link: Meta fetches a link some seconds after it accepts the message, so the
    file had to stay on a public address until then. An uploaded file stays with Meta for 30 days, which
    also lets the scheduled retry send the same message again.
    """
    pdf_file = frappe.get_print(
        doc_data["doctype"],
        doc_data["name"],
        print_format=self.print_format or "Standard",
        as_pdf=True,
    )
    party = doc_data.get("customer_name") or doc_data.get("supplier_name") or doc_data.get("party_name") or ""
    filename = f'{doc_data["name"]}-{datetime.now().strftime("%Y-%m-%d_%H-%M-%S")}-{party}.pdf'
    return {"id": upload_media(pdf_file), "filename": filename}


def upload_media(content, mime_type="application/pdf"):
    """Upload a file to the WhatsApp Cloud API and return its media ID."""
    settings = frappe.get_doc("WhatsApp Settings", "WhatsApp Settings")
    response = requests.post(
        f"{settings.url}/{settings.version}/{settings.phone_id}/media",
        headers={"authorization": f"Bearer {settings.get_password('token')}"},
        data={"messaging_product": "whatsapp", "type": mime_type},
        # a plain name: the one the customer sees goes with the message
        files={"file": ("document.pdf", content, mime_type)},
        timeout=(5, 20),  # runs while the user submits, so a hanging Meta must not hold that up for long
    )
    try:
        result = response.json()
    except ValueError:
        result = {}
    if not response.ok or not result.get("id"):
        error = (result.get("error") or {}).get("message") or "no media ID in the answer"
        raise requests.HTTPError(f"Meta media upload failed ({response.status_code}): {error}")
    return result["id"]


# No longer called. Kept for jobs queued by the version before, so that their public PDFs are still deleted.
def delete_file(file_name):
    try:
        frappe.delete_doc("File", file_name, ignore_permissions=True)
    except Exception as e:
        frappe.log_error(f"File Delete Error: {e}", "Delete File Job")

def notify(self, data, label=None):
    """Notify."""
    settings = frappe.get_doc(
        "WhatsApp Settings",
        "WhatsApp Settings",
    )
    token = settings.get_password("token")

    headers = {"authorization": f"Bearer {token}", "content-type": "application/json"}

    # `data` also carries internal tracking fields (link_to, link_name, contact,
    # document_name, doctype_link_name, message_datetime, date, error_field) that
    # are used later by save_whatsapp_log() to create the WhatsApp Message record.
    # Meta's Graph API only accepts the fields below - sending the extra keys
    # causes a 400 Bad Request. Build a clean payload for the actual API call.
    api_payload = {
        "messaging_product": data.get("messaging_product", "whatsapp"),
        "to": data.get("to"),
        "type": data.get("type", "template"),
        "template": data.get("template"),
    }

    try:
        frappe.log_error(f"WhatsApp Request Data: {json.dumps(api_payload, indent=2)}", "WhatsApp Message Request")
        
        # Make the request but catch HTTPError to get response body
        try:
            response = make_post_request(
                f"{settings.url}/{settings.version}/{settings.phone_id}/messages",
                headers=headers,
                data=json.dumps(api_payload),
            )
        except Exception as req_error:
            # Try to get the response body from the integration request
            if hasattr(frappe.flags, 'integration_request') and frappe.flags.integration_request:
                try:
                    error_response = frappe.flags.integration_request.json()
                    frappe.log_error(
                        f"WhatsApp Error Response: {json.dumps(error_response, indent=2)}", 
                        "WhatsApp API Error"
                    )
                    
                    if "error" in error_response:
                        error_data = error_response["error"]
                        error_msg = error_data.get("message", "")
                        error_code = error_data.get("code", "")
                        error_type = error_data.get("type", "")
                        error_details = error_data.get("error_data", {})
                        
                        detailed_msg = f"WhatsApp API Error:\n"
                        detailed_msg += f"Code: {error_code}\n"
                        detailed_msg += f"Type: {error_type}\n"
                        detailed_msg += f"Message: {error_msg}\n"
                        if error_details:
                            detailed_msg += f"Details: {json.dumps(error_details, indent=2)}"
                        
                        frappe.msgprint(detailed_msg, indicator="red", alert=True, title="WhatsApp Error")
                        return
                except:
                    pass
            
            # Re-raise if we couldn't extract error details
            raise req_error
        
        frappe.log_error(f"WhatsApp Response: {json.dumps(response, indent=2)}", "WhatsApp Message Response")
        
        # Check if response has messages (success case)
        if response and "messages" in response and response["messages"]:
            message_id = response["messages"][0]["id"]
            data["error_field"] = str(response)  # Save the response
            
            # Store the message before returning from the send operation. Status
            # webhooks can arrive almost immediately and previously raced the
            # background job that created this record.
            save_whatsapp_log(self, data, message_id, label=label)
            frappe.msgprint("WhatsApp Message Triggered", indicator="green", alert=False)
        else:
            # Handle error response
            error_msg = "Unknown error"
            if response:
                data["error_field"] = str(response)
                if "error" in response:
                    error_data = response["error"]
                    error_msg = error_data.get("message", error_data.get("error_user_msg", str(error_data)))
                    error_code = error_data.get("code", "")
                    error_details = f"Code: {error_code}, Message: {error_msg}"
                else:
                    error_details = str(response)
            
            frappe.log_error(
                message=f"Request: {json.dumps(data, indent=2)}\n\nResponse: {str(response)}", 
                title="WhatsApp Message Failed"
            )
            frappe.msgprint(
                f"Failed to send WhatsApp message: {error_details}",
                indicator="red",
                alert=True,
            )
            
    except Exception as e:
        error_msg = str(e)
        frappe.log_error(
            message=f"Request: {json.dumps(data, indent=2)}\n\nException: {error_msg}\n\n{frappe.get_traceback()}", 
            title="WhatsApp Message Exception"
        )
        
        frappe.msgprint(
            f"Failed to trigger WhatsApp message: {error_msg}",
            indicator="red",
            alert=True,
        )


@frappe.whitelist(methods=["POST"])
def send_notification(notification, ref_doctype, ref_docname, mobile_no=None):
    noti_doc = frappe.get_doc("Notification", notification)
    ref_doc = frappe.get_doc(ref_doctype, ref_docname)
    # The sender must be able to see the document, and only its own notifications may be sent
    ref_doc.check_permission("read")
    if noti_doc.document_type != ref_doctype:
        frappe.throw(f"Notification {notification} is not set up for {ref_doctype}", frappe.PermissionError)

    send_template_message(noti_doc, ref_doc, mobile_no)

# format_message function start
def format_message(data):
    template = data.get("template", {})
    components = template.get("components", [])
    
    message_parts = []
    
    # Process body parameters
    body_components = next((comp for comp in components if comp.get("type") == "body"), None)
    if body_components:
        body_parameters = body_components.get("parameters", [])
        for param in body_parameters:
            if param.get("type") == "text":
                message_parts.append(param.get("text", ""))
    
    return " , ".join(message_parts)
# format_message function end 

def save_whatsapp_log(self, data, message_id, label=None,retry=False):
    # format_message function start
    formatted_message = format_message(data)
    
    # Get template components and extract body parameters
    template = data.get("template", {})
    components = template.get("components", [])
    body_components = next((comp for comp in components if comp.get("type") == "body"), None)
    message_parts = []
    if body_components:
        body_parameters = body_components.get("parameters", [])
        for param in body_parameters:
            if param.get("type") == "text":
                message_parts.append(param.get("text", ""))
    
    # Function to replace placeholders with values
    def replace_placeholders(template, values):
        # replace {} to parameter index in message
        for index, value in enumerate(values):
            template = re.sub(r'\{\{' + str(index) + r'\}\}', lambda _match: value, template, count=1)
        
        return template
    
    # Combine formatted_message and message_parts
    all_message_parts = [formatted_message] + message_parts
    complete_message = replace_placeholders(self.message, all_message_parts)
    # format_message function end 

    notification = None
    try:
        if self.doctype == "Notification":
            notification = self.name
        elif self.doctype == "WhatsApp Message":
            notification = frappe.get_value("WhatsApp Message", self.name, 'notification')
    except Exception:
        pass

    # Save the WhatsApp message document
    whatsapp_message = frappe.get_doc({
        "doctype": "WhatsApp Message",
        "type": "Outgoing",
        "mesaage_data": to_stored(data.get("template") or {}),
        "message": complete_message,
        "to": data.get("to"),
        "link_to": data.get("link_to"),
        "link_name": data.get("link_name"),
        "contact": data.get("contact"),
        "message_datetime": data.get("message_datetime"),
        "date": data.get("date"),
        "message_type": "Template",
        "message_id": message_id,
        "content_type": "document",
        "label": label,
        "document_name": data.get("document_name"),
        "doctype_link_name": data.get("doctype_link_name"),
        "error_field": data.get("error_field"),
        "status": "Sent",
        "notification": notification,
        "retry_count": 5 if retry else 1,
    })
    whatsapp_message.save(ignore_permissions=True)

@frappe.whitelist(methods=["POST"])
def retry_message(whatsapp_msg_id):
    """Retry sending a WhatsApp message based on message ID."""
    frappe.has_permission("WhatsApp Message", "write", whatsapp_msg_id, throw=True)
    settings = frappe.get_doc("WhatsApp Settings", "WhatsApp Settings")
    
    whatsapp_msg = frappe.get_doc("WhatsApp Message", whatsapp_msg_id)
    notification = frappe.get_doc("Notification", whatsapp_msg.notification)
    data = prepare_retry_data(whatsapp_msg)
    if not data:
        return
    token = settings.get_password("token")

    headers = {
        "authorization": f"Bearer {token}",
        "content-type": "application/json"
    }

    response = make_post_request(
        f"{settings.url}/{settings.version}/{settings.phone_id}/messages",
        headers=headers,
        data=json.dumps(data),
    )
    whatsapp_msg.retry_count += 1
    if "messages" in response and response["messages"]:
        message_id = response["messages"][0]["id"]
        whatsapp_msg.message_id = message_id
        whatsapp_msg.status = "Sent"  # else the scheduled retry sends it once more
        whatsapp_msg.error_field = str(response)  
        whatsapp_msg.rejection_remakrs = ""  # Clear rejection remarks
        whatsapp_msg.save(ignore_permissions=True)  # Save changes
        frappe.msgprint("WhatsApp message retried successfully", indicator="green", alert=False)
    else:
        frappe.msgprint("Failed to retry WhatsApp message", indicator="red", alert=True)

def to_stored(data):
    """JSON for a text field. <, > and & are written as \\u codes, else Frappe cleans the text as HTML on save."""
    text = json.dumps(data)
    for char in "<>&":
        text = text.replace(char, f"\\u{ord(char):04x}")
    return text


def read_stored(text):
    """Read back a dict stored on a WhatsApp Message: JSON, or the str(dict) of rows saved before."""
    try:
        return json.loads(text)
    except ValueError:
        return ast.literal_eval(text)


def prepare_retry_data(whatsapp_msg):
    if not whatsapp_msg.mesaage_data:
        frappe.throw("Message data not found in WhatsApp message")
    error_field = read_stored(whatsapp_msg.error_field) # error
    statuses = error_field.get("statuses", [])
    for status in statuses:
        if status.get("status") == "failed":
            errors = status.get("errors", [])
            for error in errors:
                if error.get("code") == 131026:
                    return

    mesaage_data = read_stored(whatsapp_msg.mesaage_data)
    return {
        "messaging_product": "whatsapp",
        "to": whatsapp_msg.to,
        "type": "template",
        "template": {
            "name": mesaage_data['name'],
            "language": mesaage_data['language'],
            "components": mesaage_data['components'],
        },
    }
