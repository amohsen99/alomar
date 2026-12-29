# -*- coding: utf-8 -*-
from .models.wa_account import icp_get, icp_set

DEFAULT_BINDING_MODELS = (
    "res.partner",
    "crm.lead",
    "account.move",
    "sale.order",
    "purchase.order",
    "stock.picking",
)
PARAM_MODELS = "alomar_whatsapp.binding_models"


def post_init_hook(env):
    """Bind the 'Send WhatsApp' action menu to common models and create a ready Click-to-Chat account."""
    existing_param = icp_get(env, PARAM_MODELS)
    if not existing_param:
        present = [m for m in DEFAULT_BINDING_MODELS if m in env]
        icp_set(env, PARAM_MODELS, ",".join(present))
    else:
        present = [m.strip() for m in existing_param.split(",") if m.strip() and m.strip() in env]
    env["alomar.wa.composer"]._wa_sync_bindings(present)

    # Create a ready-to-use Click-to-Chat account per company if no WhatsApp account exists yet
    Account = env["alomar.wa.account"].sudo()
    for company in env["res.company"].sudo().search([]):
        if not Account.search_count([("company_id", "=", company.id)]):
            Account.create({
                "name": f"{company.name} - WhatsApp Web (Quick)",
                "company_id": company.id,
                "provider": "click_to_chat",
                "state": "connected",
                "default_country_id": company.country_id.id or False,
            })


def uninstall_hook(env):
    """Clean up dynamically created contextual actions."""
    env["ir.actions.act_window"].sudo().search([
        ("res_model", "=", "alomar.wa.composer"),
        ("binding_model_id", "!=", False),
    ]).unlink()
