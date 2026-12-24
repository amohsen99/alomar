# -*- coding: utf-8 -*-
import json
from odoo import api, fields, models


class ResUsers(models.Model):
    _inherit = "res.users"

    apps_menu_theme = fields.Selection(
        [
            ("enterprise_dark", "Enterprise Dark"),
            ("enterprise", "Enterprise Light"),
            ("milk", "Milk"),
            ("community", "Community"),
        ],
        string="Apps Menu Theme",
        default="enterprise_dark",
        required=True,
    )
    is_redirect_home = fields.Boolean(
        string="Open Apps by Default",
        help="Open the Apps Menu (Home Menu) by default upon signing in.",
        default=True,
    )
    responsive_app_order = fields.Char(
        string="Home Screen App Order",
        help="JSON list of ir.ui.menu ids, in the order the apps are shown.",
        copy=False,
    )

    @property
    def SELF_READABLE_FIELDS(self):
        return super().SELF_READABLE_FIELDS + [
            "apps_menu_theme",
            "responsive_app_order",
            "is_redirect_home",
        ]

    @property
    def SELF_WRITEABLE_FIELDS(self):
        return super().SELF_WRITEABLE_FIELDS + [
            "apps_menu_theme",
            "responsive_app_order",
            "is_redirect_home",
        ]

    @api.model
    def set_am_apps_menu_theme(self, theme):
        allowed = {"enterprise_dark", "enterprise", "milk", "community"}
        if theme not in allowed:
            return False
        self.env.user.sudo().apps_menu_theme = theme
        return theme

    @api.model
    def get_responsive_app_order(self):
        raw = self.env.user.sudo().responsive_app_order
        if not raw:
            return []
        try:
            order = json.loads(raw)
        except (TypeError, ValueError):
            return []
        return [int(menu_id) for menu_id in order if str(menu_id).isdigit()]

    @api.model
    def set_responsive_app_order(self, order):
        menu_ids = [int(menu_id) for menu_id in (order or []) if str(menu_id).isdigit()]
        allowed = self.env["ir.ui.menu"].search([("id", "in", menu_ids)]).ids
        menu_ids = [menu_id for menu_id in menu_ids if menu_id in allowed]
        self.env.user.sudo().responsive_app_order = json.dumps(menu_ids)
        return menu_ids
