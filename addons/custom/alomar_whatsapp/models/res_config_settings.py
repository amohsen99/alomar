# -*- coding: utf-8 -*-
from odoo import api, fields, models

from ..hooks import PARAM_MODELS
from .wa_account import PARAM_GATEWAY_KEY, PARAM_GATEWAY_URL, icp_get, icp_set


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    alomar_wa_gateway_url = fields.Char(
        string="Default Gateway URL",
        config_parameter=PARAM_GATEWAY_URL,
        help="Internal URL of the Alomar WhatsApp Baileys Gateway (e.g. http://alomar-wa-gateway:3000).",
    )
    alomar_wa_gateway_key = fields.Char(
        string="Default Gateway API Key",
        config_parameter=PARAM_GATEWAY_KEY,
    )
    alomar_wa_binding_model_ids = fields.Many2many(
        "ir.model",
        string="Documents with WhatsApp Action",
        domain=[("is_mail_thread", "=", True), ("transient", "=", False)],
        help="Add the 'Send WhatsApp' item to the Action gear menu of these models.",
    )

    @api.model
    def get_values(self):
        res = super().get_values()
        raw = icp_get(self.env, PARAM_MODELS, "")
        names = [m.strip() for m in raw.split(",") if m.strip()]
        models_ = self.env["ir.model"].sudo().search([("model", "in", names)]) if names else self.env["ir.model"]
        res["alomar_wa_binding_model_ids"] = [(6, 0, models_.ids)]
        return res

    def set_values(self):
        super().set_values()
        names = self.alomar_wa_binding_model_ids.mapped("model")
        icp_set(self.env, PARAM_MODELS, ",".join(names))
        self.env["alomar.wa.composer"]._wa_sync_bindings(names)
