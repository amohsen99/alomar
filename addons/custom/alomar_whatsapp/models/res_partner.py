# -*- coding: utf-8 -*-
from odoo import _, fields, models


class ResPartner(models.Model):
    _inherit = "res.partner"

    alomar_wa_conversation_count = fields.Integer(
        compute="_compute_alomar_wa_conversation_count",
        string="WhatsApp Chats",
    )

    def _compute_alomar_wa_conversation_count(self):
        if not self.env.user.has_group("alomar_whatsapp.group_wa_user"):
            for partner in self:
                partner.alomar_wa_conversation_count = 0
            return
        groups = self.env["alomar.wa.conversation"]._read_group(
            [("partner_id", "in", self.ids)], ["partner_id"], ["__count"]
        )
        counts = {partner.id: count for partner, count in groups}
        for partner in self:
            partner.alomar_wa_conversation_count = counts.get(partner.id, 0)

    def action_alomar_wa_send(self):
        """Open the WhatsApp Composer directly from a Contact."""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Send WhatsApp Message"),
            "res_model": "alomar.wa.composer",
            "view_mode": "form",
            "target": "new",
            "context": {
                "active_model": "res.partner",
                "active_id": self.id,
                "active_ids": [self.id],
            },
        }

    def action_alomar_wa_conversations(self):
        """Open all WhatsApp conversations for this Contact."""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("WhatsApp — %s", self.name),
            "res_model": "alomar.wa.conversation",
            "view_mode": "kanban,list,form",
            "domain": [("partner_id", "=", self.id)],
            "context": {"default_partner_id": self.id},
        }
