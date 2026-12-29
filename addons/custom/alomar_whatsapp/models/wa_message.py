# -*- coding: utf-8 -*-
from markupsafe import Markup, escape

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from .wa_conversation import TICKS

STATE_RANK = {"queued": 0, "sent": 1, "delivered": 2, "read": 3, "failed": 4}
GATEWAY_STATUS = {
    "sent": "sent",
    "server_ack": "sent",
    "delivered": "delivered",
    "delivery_ack": "delivered",
    "read": "read",
    "played": "read",
    "failed": "failed",
    "error": "failed",
}


class AlomarWaMessage(models.Model):
    _name = "alomar.wa.message"
    _description = "WhatsApp Message"
    _order = "date desc, id desc"
    _rec_name = "body"

    conversation_id = fields.Many2one("alomar.wa.conversation", required=True, ondelete="cascade", index=True)
    account_id = fields.Many2one(related="conversation_id.account_id", store=True, index=True)
    company_id = fields.Many2one(related="conversation_id.company_id", store=True)
    partner_id = fields.Many2one(related="conversation_id.partner_id", store=True)
    phone = fields.Char(related="conversation_id.phone")
    date = fields.Datetime(default=fields.Datetime.now, required=True, index=True)
    direction = fields.Selection([("in", "Received"), ("out", "Sent")], required=True)
    origin = fields.Selection(
        [("customer", "Customer"), ("odoo", "Odoo"), ("phone", "Phone App")],
        required=True,
        default="odoo",
    )
    msg_type = fields.Selection(
        [
            ("text", "Text"),
            ("image", "Image"),
            ("video", "Video"),
            ("audio", "Voice / Audio"),
            ("document", "Document"),
            ("location", "Location"),
            ("template", "Template"),
            ("other", "Other"),
        ],
        string="Type",
        default="text",
        required=True,
    )
    body = fields.Text()
    attachment_id = fields.Many2one("ir.attachment", string="File")
    template_id = fields.Many2one("alomar.wa.template", ondelete="set null")
    user_id = fields.Many2one("res.users", string="Sent By")
    res_model = fields.Char(string="Document Model")
    res_id = fields.Integer(string="Document ID")
    external_id = fields.Char(string="WhatsApp ID", index=True, copy=False)
    click_to_chat_url = fields.Char(string="WhatsApp Web URL", readonly=True, copy=False)
    state = fields.Selection(
        [
            ("queued", "Queued"),
            ("sent", "Sent"),
            ("delivered", "Delivered"),
            ("read", "Read"),
            ("failed", "Failed"),
            ("received", "Received"),
        ],
        default="queued",
        required=True,
        index=True,
    )
    error = fields.Char()

    _account_external_unique = models.Constraint(
        "unique(account_id, external_id)",
        "This WhatsApp message is already stored.",
    )

    @api.model_create_multi
    def create(self, vals_list):
        messages = super().create(vals_list)
        for msg in messages:
            preview = msg.body or (msg.attachment_id.name if msg.attachment_id else "") or msg.msg_type
            msg.conversation_id.sudo().write({
                "last_message_date": msg.date,
                "last_message_preview": ("↩ " if msg.direction == "out" else "") + preview[:120],
            })
        return messages

    @api.model
    def _wa_set_status(self, account, external_id, status, error=None):
        """Update delivery/read status from webhook without downgrading."""
        state = GATEWAY_STATUS.get((status or "").lower())
        if not external_id or not state:
            return
        msg = self.sudo().search([("account_id", "=", account.id), ("external_id", "=", external_id)], limit=1)
        if msg and msg.direction == "out" and STATE_RANK.get(state, 0) > STATE_RANK.get(msg.state, 0):
            msg.write({"state": state, "error": error or False})
            account._bus_notify_event("message_status", msg.conversation_id, msg)

    def action_retry(self):
        """Retry a failed outgoing message."""
        self.ensure_one()
        if self.direction != "out" or self.state != "failed":
            raise UserError(_("Only failed outgoing messages can be retried."))
        record = None
        if self.res_model and self.res_id and self.res_model in self.env:
            record = self.env[self.res_model].browse(self.res_id).exists()
        new_msg = self.account_id._wa_send(
            self.phone,
            body=self.body,
            attachment=self.attachment_id,
            template=self.template_id if self.template_id and self.template_id.source == "meta" else None,
            partner=self.partner_id,
            record=record,
            conversation=self.conversation_id,
        )
        if new_msg.click_to_chat_url:
            return {"type": "ir.actions.act_url", "url": new_msg.click_to_chat_url, "target": "new"}
        return True

    def _wa_copy_to_chatter(self):
        """Post a clean, escaped, RTL-aware Log Note in the chatter of the document and contact."""
        for msg in self.sudo():
            if not msg.account_id.post_to_chatter:
                continue
            arrow = "⬅" if msg.direction == "in" else "➡"
            label = _("WhatsApp Received") if msg.direction == "in" else _("WhatsApp Sent")
            body_lines = Markup("<br/>").join(escape(line) for line in (msg.body or "").split("\n")) if msg.body else Markup("")
            body_html = Markup(
                '<div dir="auto"><p style="margin-bottom:4px;"><b>%s %s</b> <span class="text-muted">(%s)</span></p>%s</div>'
            ) % (
                arrow,
                label,
                msg.phone or "",
                Markup("<p style='margin-bottom:0;'>%s</p>") % body_lines if body_lines else Markup(""),
            )
            attachments = msg.attachment_id.ids if msg.attachment_id else []
            targets = []
            if msg.res_model and msg.res_id and msg.res_model in self.env:
                rec = self.env[msg.res_model].browse(msg.res_id).exists()
                if rec and hasattr(rec, "message_post"):
                    targets.append(rec)
            if msg.partner_id and not (targets and targets[0] == msg.partner_id):
                targets.append(msg.partner_id)
            for rec in targets:
                kwargs = {"body": body_html, "message_type": "comment", "subtype_xmlid": "mail.mt_note"}
                if msg.direction == "in" and msg.partner_id:
                    kwargs["author_id"] = msg.partner_id.id
                if attachments:
                    kwargs["attachment_ids"] = attachments
                rec.with_context(mail_create_nosubscribe=True, mail_post_autofollow=False).message_post(**kwargs)

    def _serialize(self):
        self.ensure_one()
        att = self.attachment_id
        att_info = False
        if att:
            mt = att.mimetype or "application/octet-stream"
            att_info = {
                "id": att.id,
                "name": att.name,
                "mimetype": mt,
                "is_image": mt.startswith("image/"),
                "is_audio": mt.startswith("audio/"),
                "is_video": mt.startswith("video/"),
                "url": "/web/content/%s?download=true" % att.id,
                "preview_url": "/web/image/%s/320x320" % att.id if mt.startswith("image/") else "/web/content/%s" % att.id,
            }
        local_dt = fields.Datetime.context_timestamp(self, self.date)
        return {
            "id": self.id,
            "conversation_id": self.conversation_id.id,
            "direction": self.direction,
            "origin": self.origin,
            "msg_type": self.msg_type,
            "body": self.body or "",
            "state": self.state,
            "tick": TICKS.get(self.state, ""),
            "error": self.error or "",
            "user_name": self.user_id.name if self.user_id else "",
            "date": fields.Datetime.to_string(self.date),
            "time_display": local_dt.strftime("%d/%m %H:%M"),
            "attachment": att_info,
            "click_to_chat_url": self.click_to_chat_url or False,
        }

    def _wa_bubble(self):
        self.ensure_one()
        side = "in" if self.direction == "in" else "out"
        meta = [fields.Datetime.context_timestamp(self, self.date).strftime("%d/%m %H:%M")]
        if self.origin == "phone":
            meta.append(_("from phone"))
        elif self.user_id and self.direction == "out":
            meta.append(self.user_id.name)
        tick = TICKS.get(self.state, "")
        file_html = Markup("")
        if self.attachment_id:
            att = self.attachment_id
            if (att.mimetype or "").startswith("image/"):
                file_html = Markup(
                    '<a href="/web/content/%s" target="_blank"><img src="/web/image/%s/240x240" class="o_alomar_wa_img"/></a>'
                ) % (att.id, att.id)
            else:
                file_html = Markup(
                    '<a href="/web/content/%s?download=true" class="o_alomar_wa_file">📎 %s</a>'
                ) % (att.id, att.name)
        body = Markup("<br/>").join(escape(line) for line in (self.body or "").split("\n")) if self.body else Markup("")
        error = Markup('<div class="o_alomar_wa_err">%s</div>') % self.error if self.state == "failed" and self.error else Markup("")
        return Markup(
            '<div class="o_alomar_wa_row %s"><div class="o_alomar_wa_bubble %s" dir="auto">%s<div>%s</div>%s'
            '<div class="o_alomar_wa_meta">%s <span class="o_alomar_wa_tick %s">%s</span></div></div></div>'
        ) % (side, side, file_html, body, error, " · ".join(meta), self.state, tick)
