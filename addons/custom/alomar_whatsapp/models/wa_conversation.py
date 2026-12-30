# -*- coding: utf-8 -*-
import re
from datetime import timedelta

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .wa_account import binary_bytes

STOP_WORDS = {"STOP", "ARRET", "ARRÊT", "STOPP", "UNSUBSCRIBE", "توقف", "الغاء", "إلغاء", "ايقاف", "إيقاف"}
START_WORDS = {"START", "DEMARRER", "DÉMARRER", "SUBSCRIBE", "ابدأ", "ابدا", "تشغيل"}
TICKS = {
    "queued": "🕓",
    "sent": "✓",
    "delivered": "✓✓",
    "read": "✓✓",
    "failed": "⚠",
    "received": "",
}


class AlomarWaConversation(models.Model):
    _name = "alomar.wa.conversation"
    _description = "WhatsApp Conversation"
    _order = "last_message_date desc, id desc"
    _rec_name = "name"

    account_id = fields.Many2one("alomar.wa.account", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="account_id.company_id", store=True)
    provider = fields.Selection(related="account_id.provider")
    phone = fields.Char(required=True, index=True)
    partner_id = fields.Many2one("res.partner", string="Contact", index=True)
    profile_name = fields.Char(help="Name displayed by the customer on WhatsApp.")
    name = fields.Char(compute="_compute_name", store=True)
    state = fields.Selection(
        [("open", "To Answer"), ("waiting", "Answered"), ("closed", "Closed")],
        default="open",
        required=True,
        index=True,
    )
    user_id = fields.Many2one("res.users", string="Assigned To", index=True)
    message_ids = fields.One2many("alomar.wa.message", "conversation_id")
    last_message_date = fields.Datetime(readonly=True)
    last_message_preview = fields.Char(readonly=True)
    last_inbound_date = fields.Datetime(string="Last Customer Message", readonly=True)
    unread_count = fields.Integer(readonly=True)
    opted_out = fields.Boolean(
        string="Asked to Stop",
        help="The customer sent STOP / توقف: outgoing messages are blocked until START / ابدأ.",
    )
    last_res_model = fields.Char(string="Last Document Model", readonly=True)
    last_res_id = fields.Integer(string="Last Document ID", readonly=True)
    last_res_name = fields.Char(string="Last Document", readonly=True)

    window_open = fields.Boolean(compute="_compute_window", string="24-Hour Window Open")
    window_info = fields.Char(compute="_compute_window", string="Messaging Window")
    thread_html = fields.Html(compute="_compute_thread_html", sanitize=False, string="Messages")

    # Quick reply fields for Form view
    reply_body = fields.Text(string="Reply")
    reply_template_id = fields.Many2one(
        "alomar.wa.template",
        string="Template",
        domain="[('active', '=', True), '|', ('account_id', '=', False), ('account_id', '=', account_id)]",
    )
    reply_template_params = fields.Char(
        string="Template Values",
        help="Values for {{1}}, {{2}}... separated by |",
    )
    reply_file = fields.Binary(string="Attachment", attachment=False)
    reply_filename = fields.Char()

    _account_phone_unique = models.Constraint(
        "unique(account_id, phone)",
        "A conversation already exists for this WhatsApp account and phone number.",
    )

    @api.depends("partner_id.name", "profile_name", "phone")
    def _compute_name(self):
        for conv in self:
            conv.name = conv.partner_id.name or conv.profile_name or conv.phone

    @api.depends("last_inbound_date", "account_id.provider")
    def _compute_window(self):
        now = fields.Datetime.now()
        for conv in self:
            if conv.account_id.provider in ("baileys", "click_to_chat"):
                conv.window_open = True
                conv.window_info = _("Always open")
                continue
            end = conv.last_inbound_date and conv.last_inbound_date + timedelta(hours=24)
            conv.window_open = bool(end and end > now)
            if conv.window_open:
                hours = int((end - now).total_seconds() // 3600)
                conv.window_info = _("Open for %s more hours", hours) if hours else _("Closes within 1 hour")
            else:
                conv.window_info = _("Closed — Meta approved templates only")

    @api.depends("message_ids.state", "message_ids.body")
    def _compute_thread_html(self):
        for conv in self:
            parts = [msg._wa_bubble() for msg in conv.message_ids.sorted(lambda m: (m.date, m.id))[-200:]]
            if parts:
                conv.thread_html = Markup('<div class="o_alomar_wa_thread">%s</div>') % Markup("").join(parts)
            else:
                conv.thread_html = Markup('<div class="o_alomar_wa_thread text-muted">%s</div>') % _("No messages yet.")

    @api.model
    def _wa_find_partner(self, phone):
        digits = re.sub(r"\D", "", phone or "")
        if len(digits) < 8:
            return self.env["res.partner"]
        Partner = self.env["res.partner"].sudo()
        fields_ = [f for f in ("phone", "mobile") if f in Partner._fields]
        if not fields_:
            return self.env["res.partner"]
        pattern = "%".join(digits[-8:])
        domain = ["|"] * (len(fields_) - 1) + [(f, "ilike", pattern) for f in fields_]
        for partner in Partner.search(domain, limit=25):
            for f in fields_:
                val = re.sub(r"\D", "", partner[f] or "")
                if val and val.endswith(digits[-9:]):
                    return partner
        return self.env["res.partner"]

    def _wa_on_incoming(self, message):
        self.ensure_one()
        word = (message.body or "").strip().upper().rstrip(".!؟?")
        vals = {
            "last_inbound_date": message.date,
            "state": "open",
            "unread_count": self.unread_count + 1,
        }
        if word in STOP_WORDS:
            vals["opted_out"] = True
        elif word in START_WORDS:
            vals["opted_out"] = False
        self.write(vals)

    # ------------------------------------------------------------------ Form Actions

    def action_send_reply(self):
        self.ensure_one()
        attachment = None
        if self.reply_file:
            attachment = self.env["ir.attachment"].create({
                "name": self.reply_filename or "file",
                "raw": binary_bytes(self.reply_file),
                "res_model": self._name,
                "res_id": self.id,
            })
        params = [p.strip() for p in (self.reply_template_params or "").split("|")] if self.reply_template_params else []
        message = self.account_id._wa_send(
            self.phone,
            body=self.reply_body,
            attachment=attachment,
            template=self.reply_template_id,
            template_params=params,
            partner=self.partner_id,
            conversation=self,
        )
        if message.state == "failed":
            raise UserError(_("Message failed: %s", message.error))
        self.write({
            "reply_body": False,
            "reply_file": False,
            "reply_filename": False,
            "reply_template_id": False,
            "reply_template_params": False,
        })
        if message.click_to_chat_url:
            return {"type": "ir.actions.act_url", "url": message.click_to_chat_url, "target": "new"}
        return True

    def action_mark_read(self):
        self.sudo().write({"unread_count": 0})
        for conv in self:
            conv.account_id._bus_notify_event("conversation_update", conv)
        return True

    def action_close(self):
        self.write({"state": "closed", "unread_count": 0})
        for conv in self:
            conv.account_id._bus_notify_event("conversation_update", conv)
        return True

    def action_reopen(self):
        self.write({"state": "open"})
        for conv in self:
            conv.account_id._bus_notify_event("conversation_update", conv)
        return True

    def action_assign_me(self):
        self.write({"user_id": self.env.uid})
        for conv in self:
            conv.account_id._bus_notify_event("conversation_update", conv)
        return True

    def action_create_partner(self):
        self.ensure_one()
        if not self.partner_id:
            self.partner_id = self.env["res.partner"].create({
                "name": self.profile_name or self.phone,
                "phone": self.phone,
            })
            self.account_id._bus_notify_event("conversation_update", self)
        return {
            "type": "ir.actions.act_window",
            "res_model": "res.partner",
            "res_id": self.partner_id.id,
            "view_mode": "form",
            "target": "current",
        }

    def action_open_last_document(self):
        self.ensure_one()
        if not (self.last_res_model and self.last_res_id and self.last_res_model in self.env):
            return False
        return {
            "type": "ir.actions.act_window",
            "res_model": self.last_res_model,
            "res_id": self.last_res_id,
            "view_mode": "form",
            "target": "current",
        }

    def _wa_context_record(self):
        """Return the best Odoo record for rendering templates in this conversation (last linked doc or partner)."""
        self.ensure_one()
        if self.last_res_model and self.last_res_id and self.last_res_model in self.env:
            rec = self.env[self.last_res_model].browse(self.last_res_id).exists()
            if rec:
                return rec
        return self.partner_id or None

    @api.onchange("reply_template_id")
    def _onchange_reply_template(self):
        if self.reply_template_id:
            if self.reply_template_id.source == "odoo":
                rec = self._wa_context_record()
                self.reply_body = self.reply_template_id._wa_render_odoo(rec, fallback_name=self.name or self.profile_name or "")
            else:
                self.reply_body = self.reply_template_id.body_text

    @api.model
    def rpc_render_template(self, conversation_id, template_id):
        """Render a selected template for the active Live Inbox conversation."""
        conv = self.browse(int(conversation_id)).exists()
        tmpl = self.env["alomar.wa.template"].browse(int(template_id)).exists()
        if not conv or not tmpl:
            return ""
        conv.check_access("read")
        if tmpl.source == "odoo":
            rec = conv._wa_context_record()
            return tmpl._wa_render_odoo(rec, fallback_name=conv.name or conv.profile_name or "")
        return tmpl.body_text or ""

    # ------------------------------------------------------------------ Real-Time OWL Inbox RPCs

    def _serialize_summary(self):
        self.ensure_one()
        dt = self.last_message_date
        return {
            "id": self.id,
            "name": self.name or self.phone,
            "phone": self.phone,
            "profile_name": self.profile_name or "",
            "partner_id": self.partner_id.id or False,
            "partner_name": self.partner_id.name or "",
            "account_id": self.account_id.id,
            "account_name": self.account_id.name,
            "provider": self.account_id.provider,
            "can_send_files": self.account_id.can_send_files,
            "state": self.state,
            "user_id": self.user_id.id or False,
            "user_name": self.user_id.name or "",
            "unread_count": self.unread_count,
            "opted_out": self.opted_out,
            "window_open": self.window_open,
            "window_info": self.window_info or "",
            "last_message_preview": self.last_message_preview or "",
            "last_message_date": fields.Datetime.to_string(dt) if dt else False,
            "last_message_display": fields.Datetime.context_timestamp(self, dt).strftime("%d/%m %H:%M") if dt else "",
            "last_res_model": self.last_res_model or False,
            "last_res_id": self.last_res_id or False,
            "last_res_name": self.last_res_name or "",
        }

    @api.model
    def rpc_systray_summary(self):
        """Lightweight summary for the top-bar Systray widget."""
        if not self.env.user.has_group("alomar_whatsapp.group_wa_user"):
            return {"enabled": False}
        accounts = self.env["alomar.wa.account"].search([("company_id", "in", self.env.companies.ids)])
        convs = self.search([("unread_count", ">", 0)])
        total_unread = sum(convs.mapped("unread_count"))
        return {
            "enabled": True,
            "unread_count": total_unread,
            "accounts": [
                {
                    "id": a.id,
                    "name": a.name,
                    "provider": a.provider,
                    "state": a.state,
                    "phone": a.phone or "",
                }
                for a in accounts
            ],
        }

    @api.model
    def rpc_get_inbox_bootstrap(self):
        """Initial payload for the 2-pane OWL WhatsApp Inbox."""
        accounts = self.env["alomar.wa.account"].search([("company_id", "in", self.env.companies.ids)])
        group_user = self.env.ref("alomar_whatsapp.group_wa_user", raise_if_not_found=False)
        users = group_user.sudo().user_ids.filtered(lambda u: u.active and self.env.company in u.company_ids) if group_user else self.env.user
        templates = self.env["alomar.wa.template"].search([
            ("active", "=", True),
            "|", ("source", "=", "odoo"), ("status", "=", "approved"),
        ])
        conversations = self.rpc_get_conversations(filter_key="active", search="", account_id=False, limit=80)
        return {
            "current_uid": self.env.uid,
            "is_manager": self.env.user.has_group("alomar_whatsapp.group_wa_manager"),
            "accounts": [
                {
                    "id": a.id,
                    "name": a.name,
                    "provider": a.provider,
                    "state": a.state,
                    "phone": a.phone or "",
                    "can_send_files": a.can_send_files,
                }
                for a in accounts
            ],
            "users": [{"id": u.id, "name": u.name} for u in users],
            "templates": [
                {
                    "id": t.id,
                    "name": t.display_name,
                    "source": t.source,
                    "account_id": t.account_id.id or False,
                    "body_text": t.body_text or "",
                    "variable_count": t.variable_count,
                }
                for t in templates
            ],
            "conversations": conversations,
        }

    @api.model
    def rpc_get_conversations(self, filter_key="active", search="", account_id=False, limit=80):
        domain = []
        if filter_key == "active":
            domain.append(("state", "!=", "closed"))
        elif filter_key == "unread":
            domain.append(("unread_count", ">", 0))
        elif filter_key == "mine":
            domain.extend([("user_id", "=", self.env.uid), ("state", "!=", "closed")])
        elif filter_key == "unassigned":
            domain.extend([("user_id", "=", False), ("state", "!=", "closed")])
        elif filter_key == "closed":
            domain.append(("state", "=", "closed"))
        if account_id:
            domain.append(("account_id", "=", int(account_id)))
        if search:
            term = search.strip()
            domain.extend(["|", "|", ("name", "ilike", term), ("phone", "ilike", term), ("last_message_preview", "ilike", term)])
        convs = self.search(domain, limit=limit)
        return [c._serialize_summary() for c in convs]

    @api.model
    def rpc_get_messages(self, conversation_id, limit=150):
        conv = self.browse(int(conversation_id)).exists()
        if not conv:
            return {"conversation": False, "messages": []}
        conv.check_access("read")
        msgs = self.env["alomar.wa.message"].search(
            [("conversation_id", "=", conv.id)], order="date desc, id desc", limit=limit
        )
        ordered = msgs.sorted(lambda m: (m.date, m.id))
        return {
            "conversation": conv._serialize_summary(),
            "messages": [m._serialize() for m in ordered],
        }

    @api.model
    def rpc_mark_read(self, conversation_id):
        conv = self.browse(int(conversation_id)).exists()
        if conv and conv.unread_count:
            conv.action_mark_read()
        return True

    @api.model
    def rpc_send_reply(self, conversation_id, body="", attachment_name=False, attachment_base64=False,
                       attachment_mimetype=False, template_id=False, template_params=None):
        conv = self.browse(int(conversation_id)).exists()
        if not conv:
            raise UserError(_("Conversation not found."))
        conv.check_access("write")
        attachment = None
        if attachment_base64:
            attachment = self.env["ir.attachment"].create({
                "name": attachment_name or "file",
                "raw": binary_bytes(attachment_base64),
                "mimetype": attachment_mimetype or "application/octet-stream",
                "res_model": conv._name,
                "res_id": conv.id,
            })
        template = self.env["alomar.wa.template"].browse(int(template_id)).exists() if template_id else None
        params = [p.strip() for p in (template_params or "").split("|")] if isinstance(template_params, str) and template_params else (template_params or [])
        message = conv.account_id._wa_send(
            conv.phone,
            body=body or "",
            attachment=attachment,
            template=template,
            template_params=params,
            partner=conv.partner_id,
            conversation=conv,
        )
        return {
            "message": message.sudo()._serialize(),
            "conversation": conv.sudo()._serialize_summary(),
            "click_to_chat_url": message.click_to_chat_url or False,
        }

    @api.model
    def rpc_update_conversation(self, conversation_id, action, value=False):
        conv = self.browse(int(conversation_id)).exists()
        if not conv:
            return False
        conv.check_access("write")
        if action == "assign":
            conv.write({"user_id": int(value) if value else False})
            conv.account_id._bus_notify_event("conversation_update", conv)
        elif action == "close":
            conv.action_close()
        elif action == "reopen":
            conv.action_reopen()
        elif action == "toggle_opt_out":
            conv.write({"opted_out": not conv.opted_out})
            conv.account_id._bus_notify_event("conversation_update", conv)
        elif action == "create_partner":
            if not conv.partner_id:
                conv.partner_id = self.env["res.partner"].create({
                    "name": conv.profile_name or conv.phone,
                    "phone": conv.phone,
                })
                conv.account_id._bus_notify_event("conversation_update", conv)
        return conv._serialize_summary()
