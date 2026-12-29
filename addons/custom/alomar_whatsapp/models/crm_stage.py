# -*- coding: utf-8 -*-
from odoo import _, fields, models


class CrmStage(models.Model):
    _inherit = "crm.stage"

    wa_auto_send = fields.Boolean(
        string="Auto-Send WhatsApp on Stage Entry",
        help="Automatically send a WhatsApp message when a CRM Lead/Opportunity enters this stage "
             "(requires a server-side QR Gateway or Meta Cloud API account).",
    )
    wa_template_id = fields.Many2one(
        "alomar.wa.template",
        string="WhatsApp Stage Template",
        domain="[('active', '=', True), '|', ('model', '=', False), ('model', '=', 'crm.lead')]",
        help="Template rendered dynamically for the Lead when it enters this stage.",
    )
    wa_account_id = fields.Many2one(
        "alomar.wa.account",
        string="WhatsApp Account",
        domain="[('provider', '!=', 'click_to_chat')]",
        help="Server-side WhatsApp account to send from. Leave empty to use the company's default connected server account.",
    )
    wa_send_once = fields.Boolean(
        string="Send Only Once per Lead",
        default=True,
        help="Avoid re-sending this stage's WhatsApp template if the lead was moved out and back into this stage.",
    )

    def action_open_wa_stage_campaign(self):
        """Launch the CRM Stage WhatsApp Campaign wizard pre-filtered to this stage."""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Send WhatsApp — %s", self.name),
            "res_model": "alomar.wa.crm.stage.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {
                "default_stage_ids": [(6, 0, self.ids)],
                "default_template_id": self.wa_template_id.id or False,
            },
        }
