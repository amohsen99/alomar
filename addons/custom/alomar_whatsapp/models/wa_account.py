# -*- coding: utf-8 -*-
"""Alomar WhatsApp Accounts — Hybrid provider hub.

Supports four connection modes per number:
- ``click_to_chat``: instant WhatsApp Web URL (zero server setup, logs to Inbox & Chatter).
- ``baileys``: 24/7 QR-code linked session through the bundled Node.js Docker gateway.
- ``cloud``: Official Meta WhatsApp Cloud API (Graph API).
- ``coexistence``: Official Meta Cloud API + WhatsApp Business phone app (smb_message_echoes).
"""
import base64
import hashlib
import hmac
import logging
import re
import secrets
from urllib.parse import quote

import requests

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

_logger = logging.getLogger(__name__)

PARAM_GATEWAY_URL = "alomar_whatsapp.gateway_url"
PARAM_GATEWAY_KEY = "alomar_whatsapp.gateway_key"
PARAM_DEFAULT_COUNTRY = "alomar_whatsapp.default_country_id"
GRAPH_URL = "https://graph.facebook.com"
NATIVE_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
MAX_MEDIA = 16 * 1024 * 1024
MSG_TYPES = ("text", "image", "video", "audio", "document", "location", "template", "other")


def normalize_phone(raw, country=None):
    """Normalize any phone string (including Arabic/Persian digits) to E.164 (+2010...) or None."""
    number = (raw or "").translate(NATIVE_DIGITS)
    number = re.sub(r"[\s().\-/]", "", number)
    if not number:
        return None
    if number.startswith("00"):
        number = "+" + number[2:]
    if not number.startswith("+"):
        if country and country.phone_code:
            code = str(country.phone_code)
            if number.startswith(code) and len(number) >= len(code) + 7:
                number = "+" + number
            elif number.startswith("0") or len(number) <= 10:
                number = "+%s%s" % (code, number.lstrip("0"))
            else:
                number = "+" + number
        elif re.fullmatch(r"[1-9]\d{9,14}", number):
            number = "+" + number
    return number if re.fullmatch(r"\+[1-9]\d{7,14}", number) else None


def build_click_to_chat_url(phone, text=""):
    """Build a properly UTF-8 encoded WhatsApp Click-to-Chat URL."""
    digits = re.sub(r"\D", "", (phone or "").translate(NATIVE_DIGITS))
    encoded = quote(text or "", safe="")
    return "https://api.whatsapp.com/send?phone=%s&text=%s" % (digits, encoded)


def binary_bytes(value):
    """Decode an Odoo binary field value to raw bytes (handles str/bytes/memoryview)."""
    if not value:
        return b""
    if isinstance(value, memoryview):
        value = bytes(value)
    if isinstance(value, str):
        value = value.encode("ascii")
    if isinstance(value, bytes):
        try:
            return base64.b64decode(value)
        except Exception:
            return value
    return bytes(value)


def attachment_bytes(attachment):
    """Return raw bytes of an ir.attachment."""
    raw = attachment.raw
    return bytes(raw) if raw else b""


def icp_get(env, key, default=False):
    """Read ir.config_parameter safely in Odoo 20."""
    icp = env["ir.config_parameter"].sudo()
    getter = getattr(icp, "get_str", None)
    value = getter(key) if getter else icp.get_param(key)
    return value or default


def icp_set(env, key, value):
    """Write ir.config_parameter safely in Odoo 20."""
    icp = env["ir.config_parameter"].sudo()
    setter = getattr(icp, "set_str", None) or icp.set_param
    setter(key, value or "")


def _http(method, url, **kwargs):
    """Single HTTP entrypoint (easy to mock in tests)."""
    return requests.request(method, url, **kwargs)


def _media_kind(mimetype):
    mimetype = mimetype or ""
    for kind in ("image", "video", "audio"):
        if mimetype.startswith(kind + "/"):
            return kind
    return "document"


def _extension(mimetype):
    return {
        "image/jpeg": ".jpg",
        "image/png": ".png",
        "image/webp": ".webp",
        "video/mp4": ".mp4",
        "audio/ogg": ".ogg",
        "audio/mpeg": ".mp3",
        "audio/mp4": ".m4a",
        "application/pdf": ".pdf",
    }.get((mimetype or "").split(";")[0], "")


class AlomarWaAccount(models.Model):
    _name = "alomar.wa.account"
    _description = "WhatsApp Account"
    _order = "sequence, id"

    name = fields.Char(required=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company)
    default_country_id = fields.Many2one(
        "res.country",
        string="Default Country Code",
        default=lambda self: self.env.company.country_id,
        help="Used when a contact phone number has no international country prefix (e.g. +20, +966).",
    )
    provider = fields.Selection(
        [
            ("click_to_chat", "Click-to-Chat (WhatsApp Web URL — Instant)"),
            ("baileys", "QR Code Gateway (Docker 24/7 — No Meta Account)"),
            ("cloud", "Official Meta Cloud API"),
            ("coexistence", "Official Meta API + WhatsApp Business App (Coexistence)"),
        ],
        string="Connection Mode",
        required=True,
        default="click_to_chat",
    )
    state = fields.Selection(
        [("draft", "Not Connected"), ("connected", "Connected"), ("error", "Error")],
        default="draft",
        readonly=True,
        copy=False,
    )
    state_message = fields.Char(string="Status Details", readonly=True, copy=False)
    phone = fields.Char(string="WhatsApp Number", copy=False)
    profile_name = fields.Char(copy=False)
    user_id = fields.Many2one(
        "res.users",
        string="Assign New Conversations To",
        help="Leave empty so all WhatsApp users can see and claim new incoming conversations.",
    )
    post_to_chatter = fields.Boolean(
        string="Log Messages in Chatter",
        default=True,
        help="Automatically copy sent and received WhatsApp messages as Log Notes in the contact and document chatter.",
    )

    # Webhook (for Baileys gateway and Meta Cloud API)
    webhook_token = fields.Char(
        default=lambda self: secrets.token_urlsafe(24),
        copy=False,
        readonly=True,
        groups="alomar_whatsapp.group_wa_manager",
    )
    callback_base_url = fields.Char(
        string="Odoo Callback URL",
        help="Address of Odoo as seen by Meta (public HTTPS) or by the Docker gateway (e.g. http://web:8069). "
             "Leave empty to use web.base.url.",
    )
    webhook_url = fields.Char(compute="_compute_webhook_url", string="Webhook URL")

    # Baileys QR Gateway fields
    gateway_url = fields.Char(
        string="Gateway URL",
        default=lambda self: icp_get(self.env, PARAM_GATEWAY_URL, "http://alomar-wa-gateway:3000"),
        help="Internal Docker URL of the Alomar WhatsApp Gateway, e.g. http://alomar-wa-gateway:3000",
    )
    gateway_key = fields.Char(
        string="Gateway API Key",
        default=lambda self: icp_get(self.env, PARAM_GATEWAY_KEY, ""),
        groups="alomar_whatsapp.group_wa_manager",
        help="Must match WA_API_KEY in the gateway container environment (min 16 characters).",
    )
    session_key = fields.Char(copy=False, readonly=True, groups="alomar_whatsapp.group_wa_manager")

    # Meta Official Cloud API fields
    wa_phone_number_id = fields.Char(string="Phone Number ID")
    wa_business_account_id = fields.Char(string="WhatsApp Business Account ID")
    wa_access_token = fields.Char(
        string="Permanent Access Token",
        groups="alomar_whatsapp.group_wa_manager",
        help="System user token with whatsapp_business_messaging and whatsapp_business_management permissions.",
    )
    wa_app_secret = fields.Char(
        string="App Secret",
        groups="alomar_whatsapp.group_wa_manager",
        help="Meta App Secret used to verify X-Hub-Signature-256 on incoming webhooks.",
    )
    wa_verify_token = fields.Char(
        string="Verify Token",
        default=lambda self: secrets.token_urlsafe(16),
        copy=False,
        groups="alomar_whatsapp.group_wa_manager",
    )
    graph_version = fields.Char(string="Graph API Version", default="v22.0", required=True)

    conversation_ids = fields.One2many("alomar.wa.conversation", "account_id")
    conversation_count = fields.Integer(compute="_compute_counts")
    template_count = fields.Integer(compute="_compute_counts")
    can_send_files = fields.Boolean(compute="_compute_capabilities")
    can_receive = fields.Boolean(compute="_compute_capabilities")

    @api.depends("provider")
    def _compute_capabilities(self):
        for acc in self:
            acc.can_send_files = acc.provider in ("baileys", "cloud", "coexistence")
            acc.can_receive = acc.provider in ("baileys", "cloud", "coexistence")

    @api.depends("callback_base_url")
    def _compute_webhook_url(self):
        base = icp_get(self.env, "web.base.url", "")
        for acc in self:
            root = (acc.callback_base_url or base or "").rstrip("/")
            token = acc.sudo().webhook_token
            acc.webhook_url = "%s/alomar/whatsapp/webhook/%s" % (root, token) if token else False

    def _compute_counts(self):
        Conversation = self.env["alomar.wa.conversation"]
        Template = self.env["alomar.wa.template"]
        for acc in self:
            acc.conversation_count = Conversation.search_count([("account_id", "=", acc.id)]) if acc.id else 0
            acc.template_count = Template.search_count([("account_id", "=", acc.id)]) if acc.id else 0

    @api.constrains("graph_version")
    def _check_graph_version(self):
        for acc in self:
            if acc.provider in ("cloud", "coexistence") and not re.fullmatch(r"v\d{1,2}\.\d", acc.graph_version or ""):
                raise ValidationError(_("Graph API version must look like v22.0."))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("provider") == "click_to_chat" and not vals.get("state"):
                vals["state"] = "connected"
        accounts = super().create(vals_list)
        accounts._wa_after_save()
        return accounts

    def write(self, vals):
        res = super().write(vals)
        if {"provider", "gateway_url", "gateway_key"} & set(vals):
            self._wa_after_save()
        return res

    def _wa_after_save(self):
        for acc in self.sudo():
            if acc.provider == "click_to_chat":
                if acc.state != "connected":
                    acc.write({"state": "connected", "state_message": False})
            elif acc.provider == "baileys":
                if not acc.session_key:
                    acc.session_key = secrets.token_hex(16)
                if acc.gateway_url and not icp_get(self.env, PARAM_GATEWAY_URL):
                    icp_set(self.env, PARAM_GATEWAY_URL, acc.gateway_url.strip())
                if acc.gateway_key and not icp_get(self.env, PARAM_GATEWAY_KEY):
                    icp_set(self.env, PARAM_GATEWAY_KEY, acc.gateway_key)

    def _wa_check_user(self):
        if not self.env.su and not self.env.user.has_group("alomar_whatsapp.group_wa_user"):
            raise AccessError(_("Only WhatsApp users can send WhatsApp messages."))

    def _wa_check_manager(self):
        if not self.env.su and not self.env.user.has_group("alomar_whatsapp.group_wa_manager"):
            raise AccessError(_("Only WhatsApp managers can configure WhatsApp accounts."))

    def _wa_official(self):
        self.ensure_one()
        return self.provider in ("cloud", "coexistence")

    @api.model
    def _wa_default(self, company=None):
        """Prefer a connected server-side account (baileys/cloud), then connected click_to_chat, then any."""
        company = company or self.env.company
        accounts = self.sudo().search([("company_id", "=", company.id)])
        server_connected = accounts.filtered(lambda a: a.state == "connected" and a.provider != "click_to_chat")
        if server_connected:
            return server_connected[:1]
        connected = accounts.filtered(lambda a: a.state == "connected")
        return connected[:1] or accounts[:1]

    # ------------------------------------------------------------------ Network Helpers

    def _wa_gateway(self, method, path, payload=None, timeout=30):
        self.ensure_one()
        acc = self.sudo()
        url = (acc.gateway_url or "").strip().rstrip("/")
        if not url or not acc.gateway_key:
            raise UserError(_("Enter the Gateway URL and Gateway API Key first."))
        if not acc.session_key:
            acc.session_key = secrets.token_hex(16)
        headers = {"x-api-key": acc.gateway_key, "x-session": acc.session_key}
        try:
            resp = _http(method, "%s%s" % (url, path), json=payload, headers=headers, timeout=timeout)
        except requests.RequestException as exc:
            raise UserError(_("Cannot reach the WhatsApp gateway (%s): %s", url, exc)) from exc
        data = {}
        try:
            data = resp.json() if resp.content else {}
        except ValueError:
            pass
        if resp.status_code >= 400:
            raise UserError(data.get("error") or _("Gateway error (HTTP %s).", resp.status_code))
        return data

    def _wa_graph(self, method, endpoint, timeout=30, **kwargs):
        self.ensure_one()
        acc = self.sudo()
        if not acc.wa_access_token:
            raise UserError(_("Enter the Meta Access Token first."))
        headers = dict(kwargs.pop("headers", {}) or {})
        headers["Authorization"] = "Bearer %s" % acc.wa_access_token
        url = "%s/%s/%s" % (GRAPH_URL, acc.graph_version or "v22.0", endpoint.lstrip("/"))
        try:
            resp = _http(method, url, headers=headers, timeout=timeout, **kwargs)
        except requests.RequestException as exc:
            raise UserError(_("Cannot reach Meta Cloud API: %s", exc)) from exc
        data = {}
        try:
            data = resp.json() if resp.content else {}
        except ValueError:
            pass
        if resp.status_code >= 400:
            err = (data.get("error") or {}).get("message") or _("Meta API error (HTTP %s).", resp.status_code)
            raise UserError(err)
        return data

    def _wa_graph_media(self, media_id):
        self.ensure_one()
        acc = self.sudo()
        meta = acc._wa_graph("GET", media_id)
        media_url = meta.get("url")
        if not media_url:
            raise UserError(_("Meta did not return a download URL for media %s.", media_id))
        resp = _http("GET", media_url, headers={"Authorization": "Bearer %s" % acc.wa_access_token}, timeout=60)
        if resp.status_code >= 400:
            raise UserError(_("Could not download media from Meta (HTTP %s).", resp.status_code))
        return resp.content, meta.get("mime_type") or resp.headers.get("Content-Type") or "application/octet-stream"

    # ------------------------------------------------------------------ Connection & QR Actions

    def action_connect_qr(self):
        self.ensure_one()
        self._wa_check_manager()
        if self.provider != "baileys":
            raise UserError(_("QR code linking is only used for the QR Code Gateway mode."))
        return {
            "type": "ir.actions.client",
            "tag": "alomar_whatsapp.connect",
            "name": _("Link WhatsApp: %s", self.name),
            "params": {"account_id": self.id},
        }

    def action_check_connection(self):
        self.ensure_one()
        self._wa_check_manager()
        if self.provider == "click_to_chat":
            self.sudo().write({"state": "connected", "state_message": _("Ready (Click-to-Chat URL mode)")})
            return self._notify_toast(_("Click-to-Chat account is ready to use."), "success")
        if self.provider == "baileys":
            status = self.wa_status()
            if status.get("state") == "connected":
                return self._notify_toast(_("Connected to WhatsApp (%s).", status.get("phone") or ""), "success")
            return self._notify_toast(_("Gateway status: %s", status.get("error") or status.get("state")), "warning")
        # Meta Cloud API / Coexistence
        try:
            info = self._wa_graph("GET", "%s?fields=display_phone_number,verified_name" % self.wa_phone_number_id)
            self.sudo().write({
                "state": "connected",
                "state_message": False,
                "phone": normalize_phone(info.get("display_phone_number") or "") or info.get("display_phone_number"),
                "profile_name": info.get("verified_name") or False,
            })
            return self._notify_toast(_("Connected to Meta Cloud API (%s).", self.phone or ""), "success")
        except UserError as exc:
            self.sudo().write({"state": "error", "state_message": str(exc)})
            raise

    def wa_status(self):
        """Called by the QR Connect OWL screen every 2.5 seconds."""
        self.ensure_one()
        self._wa_check_manager()
        acc = self.sudo()
        if acc.provider != "baileys":
            return {"state": acc.state, "phone": acc.phone, "name": acc.profile_name, "account": acc.name}
        try:
            data = acc._wa_gateway("GET", "/status", timeout=10)
        except UserError as exc:
            acc.write({"state": "error", "state_message": str(exc)})
            return {"state": "unreachable", "error": str(exc), "account": acc.name}
        gw_state = data.get("state") or "starting"
        if gw_state == "connected":
            phone = normalize_phone(data.get("phone") or "") or data.get("phone")
            acc.write({"state": "connected", "state_message": False, "phone": phone, "profile_name": data.get("name") or False})
            # Register our webhook URL (+ database name for multi-DB servers) with the gateway
            if acc.webhook_url:
                try:
                    acc._wa_gateway("POST", "/webhook", {"url": acc.webhook_url, "db": self.env.cr.dbname}, timeout=10)
                except UserError as exc:
                    _logger.warning("Could not register Alomar WA webhook: %s", exc)
        elif gw_state in ("qr", "connecting", "starting", "logged_out"):
            acc.write({"state": "draft", "state_message": False})
        data["account"] = acc.name
        return data

    def wa_logout(self):
        self.ensure_one()
        self._wa_check_manager()
        if self.provider == "baileys":
            self._wa_gateway("POST", "/logout", timeout=15)
            self.sudo().write({"state": "draft", "phone": False, "profile_name": False, "state_message": False})
        return True

    def action_sync_templates(self):
        self.ensure_one()
        self._wa_check_manager()
        if not self._wa_official():
            raise UserError(_("Template sync from Meta is only for Official Cloud API / Coexistence accounts."))
        count = self._sync_meta_templates()
        return self._notify_toast(_("Synced %s templates from Meta.", count), "success")

    def _sync_meta_templates(self):
        self.ensure_one()
        acc = self.sudo()
        if not acc._wa_official() or not acc.wa_business_account_id:
            return 0
        Template = self.env["alomar.wa.template"].sudo()
        count = 0
        endpoint = "%s/message_templates?limit=100" % acc.wa_business_account_id
        while endpoint:
            data = acc._wa_graph("GET", endpoint)
            for item in data.get("data") or []:
                Template._wa_upsert_meta(acc, item)
                count += 1
            next_url = (data.get("paging") or {}).get("next")
            if next_url and GRAPH_URL in next_url:
                # Extract path after version prefix
                parts = next_url.split("/%s/" % (acc.graph_version or "v22.0"), 1)
                endpoint = parts[1] if len(parts) == 2 else None
            else:
                endpoint = None
        return count

    @api.model
    def _cron_sync_templates(self):
        for acc in self.sudo().search([("provider", "in", ("cloud", "coexistence")), ("state", "=", "connected")]):
            try:
                acc._sync_meta_templates()
            except Exception:
                _logger.exception("Failed to sync Meta templates for account %s", acc.id)

    def action_view_conversations(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Conversations — %s", self.name),
            "res_model": "alomar.wa.conversation",
            "view_mode": "kanban,list,form",
            "domain": [("account_id", "=", self.id)],
            "context": {"default_account_id": self.id},
        }

    def action_view_templates(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Templates — %s", self.name),
            "res_model": "alomar.wa.template",
            "view_mode": "list,form",
            "domain": ["|", ("account_id", "=", self.id), ("account_id", "=", False)],
            "context": {"default_account_id": self.id},
        }

    def _notify_toast(self, message, kind="info"):
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {"type": kind, "message": message, "sticky": False},
        }

    # ------------------------------------------------------------------ Unified Sending API

    def _wa_send(self, phone, body="", attachment=None, template=None, template_params=None,
                 partner=None, record=None, conversation=None):
        """Send a WhatsApp message using this account's configured provider.

        Works from UI, Automation Rules, Cron jobs, and external RPC (e.g. n8n).
        Returns the created ``alomar.wa.message`` record (with ``click_to_chat_url`` set if provider is click_to_chat).
        """
        self.ensure_one()
        self._wa_check_user()
        acc = self.sudo()
        country = (partner.country_id if partner else None) or acc.default_country_id or acc.company_id.country_id
        clean_phone = normalize_phone(phone, country=country)
        if not clean_phone:
            raise UserError(_("Invalid phone number: %s. Include the country code (e.g. +2010...).", phone or ""))

        conversation = conversation or acc._wa_conversation(clean_phone, partner=partner)
        if conversation.opted_out:
            raise UserError(_("%s asked not to receive WhatsApp messages (sent STOP). Untick 'Asked to Stop' first.",
                              conversation.name))

        # Render template text if provided
        params = [str(p) for p in (template_params or [])]
        is_meta_template = bool(template and template.source == "meta")
        if is_meta_template:
            text = template._wa_render_meta(params)
        elif template and template.source == "odoo" and not body:
            text = template._wa_render_odoo(record or partner, fallback_name=conversation.name or "")
        else:
            text = body or ""
            if "{{" in text and "}}" in text and not is_meta_template:
                text = self.env["alomar.wa.template"]._wa_render_text(
                    text, record=record or partner, fallback_name=conversation.name or ""
                )

        if acc._wa_official() and not is_meta_template and not conversation.window_open:
            raise UserError(_("The 24-hour customer service window is closed. Meta requires an approved template."))

        if not text and not attachment:
            raise UserError(_("Write a message or attach a file."))

        if attachment and attachment.file_size and attachment.file_size > MAX_MEDIA:
            raise UserError(_("The file exceeds WhatsApp's 16 MB limit."))

        # Track last linked document on conversation
        if record and record._name != "res.partner":
            conversation.sudo().write({
                "last_res_model": record._name,
                "last_res_id": record.id,
                "last_res_name": record.display_name,
            })

        message = self.env["alomar.wa.message"].sudo().create({
            "conversation_id": conversation.id,
            "direction": "out",
            "origin": "odoo",
            "msg_type": "template" if is_meta_template else ("text" if not attachment else _media_kind(attachment.mimetype)),
            "body": text,
            "attachment_id": attachment.id if attachment else False,
            "template_id": template.id if template else False,
            "user_id": self.env.uid,
            "res_model": record._name if record else False,
            "res_id": record.id if record else False,
            "state": "queued",
        })
        if attachment:
            attachment.sudo().write({"res_model": "alomar.wa.message", "res_id": message.id})

        try:
            if acc.provider == "click_to_chat":
                url = build_click_to_chat_url(clean_phone, text)
                message.write({"state": "sent", "click_to_chat_url": url})
            elif acc.provider == "baileys":
                external_id = acc._wa_send_gateway(clean_phone, text, attachment)
                message.write({"state": "sent", "external_id": external_id})
            else:
                external_id = acc._wa_send_graph(
                    clean_phone, text, attachment, template if is_meta_template else None, params
                )
                message.write({"state": "sent", "external_id": external_id})
        except UserError as exc:
            message.write({"state": "failed", "error": str(exc)})
        except Exception as exc:
            _logger.exception("Unexpected error sending WhatsApp message")
            message.write({"state": "failed", "error": str(exc)})

        if message.state == "sent":
            conversation.sudo().write({"state": "waiting", "unread_count": 0})
            message._wa_copy_to_chatter()

        acc._bus_notify_event("message_new", conversation, message)
        return message

    def _wa_send_gateway(self, phone, text, attachment):
        payload = {"to": phone, "text": text or ""}
        if attachment:
            raw = attachment_bytes(attachment)
            if attachment.mimetype == "application/pdf":
                payload.update(filename=attachment.name, pdf_base64=base64.b64encode(raw).decode("ascii"))
            else:
                payload.update(
                    filename=attachment.name,
                    mimetype=attachment.mimetype,
                    media_base64=base64.b64encode(raw).decode("ascii"),
                )
        return self._wa_gateway("POST", "/send", payload, timeout=60).get("id")

    def _wa_send_graph(self, phone, text, attachment, template, params):
        to = phone.lstrip("+")
        payload = {"messaging_product": "whatsapp", "recipient_type": "individual", "to": to}
        if template:
            components = []
            if attachment and template.header_type in ("image", "document", "video"):
                media_id = self._wa_upload_media(attachment)
                media = {"id": media_id}
                if template.header_type == "document":
                    media["filename"] = attachment.name
                components.append({
                    "type": "header",
                    "parameters": [{"type": template.header_type, template.header_type: media}],
                })
            if params:
                components.append({
                    "type": "body",
                    "parameters": [{"type": "text", "text": p} for p in params],
                })
            payload.update(type="template", template={"name": template.name, "language": {"code": template.language}})
            if components:
                payload["template"]["components"] = components
        elif attachment:
            kind = _media_kind(attachment.mimetype)
            media = {"id": self._wa_upload_media(attachment)}
            if kind == "document":
                media["filename"] = attachment.name
            if text and kind != "audio":
                media["caption"] = text
            payload.update(type=kind, **{kind: media})
        else:
            payload.update(type="text", text={"body": text, "preview_url": False})
        data = self._wa_graph("POST", "%s/messages" % self.wa_phone_number_id, json=payload)
        return ((data.get("messages") or [{}])[0]).get("id")

    def _wa_upload_media(self, attachment):
        raw = attachment_bytes(attachment)
        data = self._wa_graph(
            "POST",
            "%s/media" % self.wa_phone_number_id,
            timeout=120,
            files={"file": (attachment.name, raw, attachment.mimetype)},
            data={"messaging_product": "whatsapp", "type": attachment.mimetype},
        )
        return data["id"]

    # ------------------------------------------------------------------ Incoming Webhooks

    def _wa_conversation(self, phone, partner=None, profile_name=None):
        self.ensure_one()
        Conversation = self.env["alomar.wa.conversation"].sudo()
        conv = Conversation.search([("account_id", "=", self.id), ("phone", "=", phone)], limit=1)
        if conv:
            vals = {}
            if partner and not conv.partner_id:
                vals["partner_id"] = partner.id
            if profile_name and conv.profile_name != profile_name:
                vals["profile_name"] = profile_name
            if vals:
                conv.write(vals)
            return conv
        partner = partner or Conversation._wa_find_partner(phone)
        return Conversation.create({
            "account_id": self.id,
            "phone": phone,
            "partner_id": partner.id if partner else False,
            "profile_name": profile_name,
            "user_id": self.user_id.id or False,
        })

    def _wa_check_signature(self, raw, headers):
        self.ensure_one()
        acc = self.sudo()
        if acc._wa_official():
            secret = acc.wa_app_secret
            given = headers.get("X-Hub-Signature-256") or ""
            given = given[7:] if given.startswith("sha256=") else ""
        else:
            secret = acc.gateway_key
            given = headers.get("X-Alomar-WA-Signature") or ""
        if not secret or not given:
            return False
        expected = hmac.new(secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, given)

    def _wa_verify_challenge(self, mode, token, challenge):
        self.ensure_one()
        expected = self.sudo().wa_verify_token or ""
        if mode == "subscribe" and expected and hmac.compare_digest(expected, token or ""):
            return challenge or ""
        return None

    def _wa_process(self, payload):
        self.ensure_one()
        acc = self.sudo().with_company(self.company_id)
        if acc._wa_official():
            acc._wa_process_meta(payload)
        else:
            acc._wa_process_gateway(payload)

    def _wa_process_meta(self, payload):
        for entry in payload.get("entry") or []:
            for change in entry.get("changes") or []:
                field_name = change.get("field")
                value = change.get("value") or {}
                if field_name == "messages":
                    names = {c.get("wa_id"): (c.get("profile") or {}).get("name") for c in value.get("contacts") or []}
                    for item in value.get("messages") or []:
                        content = self._wa_meta_content(item)
                        self._wa_receive(
                            item.get("from"),
                            item.get("id"),
                            profile_name=names.get(item.get("from")),
                            **content,
                        )
                    for status in value.get("statuses") or []:
                        errors = status.get("errors") or []
                        error = errors and (errors[0].get("title") or errors[0].get("message"))
                        self.env["alomar.wa.message"]._wa_set_status(self, status.get("id"), status.get("status"), error)
                elif field_name == "smb_message_echoes":
                    for item in value.get("message_echoes") or []:
                        content = self._wa_meta_content(item)
                        self._wa_receive(item.get("to"), item.get("id"), direction="out", **content)

    def _wa_meta_content(self, item):
        kind = item.get("type")
        body, attachment = "", None
        if kind == "text":
            body = (item.get("text") or {}).get("body", "")
        elif kind in ("image", "video", "audio", "document", "sticker"):
            media = item.get(kind) or {}
            body = media.get("caption") or ""
            try:
                raw, mimetype = self._wa_graph_media(media.get("id"))
                attachment = (media.get("filename") or "%s%s" % (kind, _extension(mimetype)), raw, mimetype)
            except (UserError, KeyError) as exc:
                body = body or "[%s]" % kind
                _logger.info("WhatsApp media not downloaded: %s", exc)
            kind = "image" if kind == "sticker" else kind
        elif kind == "location":
            loc = item.get("location") or {}
            body = "%s https://maps.google.com/?q=%s,%s" % (
                loc.get("name") or "📍", loc.get("latitude"), loc.get("longitude")
            )
        elif kind == "button":
            body, kind = (item.get("button") or {}).get("text", ""), "text"
        elif kind == "interactive":
            inter = item.get("interactive") or {}
            body = (inter.get("button_reply") or inter.get("list_reply") or {}).get("title", "")
            kind = "text"
        elif kind == "reaction":
            body, kind = (item.get("reaction") or {}).get("emoji", ""), "text"
        else:
            body, kind = "[%s]" % (kind or "?"), "other"
        return {"body": body, "msg_type": kind if kind in MSG_TYPES else "other", "attachment": attachment}

    def _wa_process_gateway(self, payload):
        for item in payload.get("messages") or []:
            attachment = None
            if item.get("media_base64"):
                mimetype = item.get("mimetype") or "application/octet-stream"
                attachment = (
                    item.get("filename") or "%s%s" % (item.get("type") or "file", _extension(mimetype)),
                    base64.b64decode(item["media_base64"]),
                    mimetype,
                )
            kind = item.get("type") or "text"
            outgoing = bool(item.get("from_me"))
            self._wa_receive(
                item.get("to") if outgoing else item.get("from"),
                item.get("id"),
                body=item.get("text") or item.get("caption") or "",
                msg_type=kind if kind in MSG_TYPES else "other",
                attachment=attachment,
                profile_name=None if outgoing else item.get("name"),
                direction="out" if outgoing else "in",
            )
        for status in payload.get("statuses") or []:
            self.env["alomar.wa.message"]._wa_set_status(self, status.get("id"), status.get("status"), status.get("error"))

    def _wa_receive(self, phone, external_id, body="", msg_type="text", attachment=None, profile_name=None, direction="in"):
        self.ensure_one()
        Message = self.env["alomar.wa.message"].sudo()
        if external_id and Message.search_count([("account_id", "=", self.id), ("external_id", "=", external_id)]):
            return Message
        # Incoming numbers from WhatsApp (Meta & Baileys) are always already international digits
        clean_phone = normalize_phone(str(phone or ""))
        if not clean_phone:
            return Message
        conv = self._wa_conversation(clean_phone, profile_name=profile_name)
        message = Message.create({
            "conversation_id": conv.id,
            "direction": direction,
            "origin": "customer" if direction == "in" else "phone",
            "msg_type": msg_type,
            "body": body,
            "external_id": external_id,
            "res_model": conv.last_res_model or False,
            "res_id": conv.last_res_id or False,
            "state": "received" if direction == "in" else "sent",
        })
        if attachment:
            name, raw, mimetype = attachment
            att = self.env["ir.attachment"].sudo().create({
                "name": name,
                "raw": raw,
                "mimetype": mimetype,
                "res_model": "alomar.wa.message",
                "res_id": message.id,
            })
            message.attachment_id = att
        if direction == "in":
            conv._wa_on_incoming(message)
        else:
            conv.write({"state": "waiting", "unread_count": 0})
        message._wa_copy_to_chatter()
        self._bus_notify_event("message_new", conv, message)
        return message

    # ------------------------------------------------------------------ Real-Time Bus Broadcast

    def _bus_notify_event(self, event_type, conversation, message=None):
        """Push real-time updates to all authorized WhatsApp users via Odoo bus.bus."""
        self.ensure_one()
        try:
            group_user = self.env.ref("alomar_whatsapp.group_wa_user", raise_if_not_found=False)
            group_manager = self.env.ref("alomar_whatsapp.group_wa_manager", raise_if_not_found=False)
            if not group_user:
                return
            managers = group_manager.sudo().user_ids if group_manager else self.env["res.users"]
            if conversation.user_id:
                users = (conversation.user_id | managers).filtered(lambda u: u.active and self.company_id in u.company_ids)
            else:
                users = group_user.sudo().user_ids.filtered(lambda u: u.active and self.company_id in u.company_ids)
            payload = {
                "event": event_type,
                "conversation_id": conversation.id,
                "conversation": conversation.sudo()._serialize_summary(),
                "message": message.sudo()._serialize() if message else False,
            }
            for partner in users.mapped("partner_id"):
                partner._bus_send("alomar_whatsapp/event", payload)
        except Exception:
            _logger.debug("Bus notification skipped", exc_info=True)
