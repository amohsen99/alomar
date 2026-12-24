# -*- coding: utf-8 -*-
from odoo import models


class IrHttp(models.AbstractModel):
    _inherit = "ir.http"

    def session_info(self):
        result = super().session_info()
        icp = self.env["ir.config_parameter"].sudo()
        enabled = bool(
            icp.get_bool("am_web_responsive.am_enable_theme")
            or icp.get_bool("mkt_web_responsive.mkt_enable_theme")
        )
        user = self.env.user
        theme = getattr(user, "apps_menu_theme", False) or "enterprise_dark"
        result["am_enable_theme"] = enabled
        result["mkt_enable_theme"] = enabled
        result["am_apps_menu"] = {
            "theme": theme,
            "is_redirect_home": bool(getattr(user, "is_redirect_home", True)),
        }
        return result
