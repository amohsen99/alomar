# -*- coding: utf-8 -*-
import logging

from odoo import _, api, fields, models

_logger = logging.getLogger(__name__)


class IrActionsServer(models.Model):
    """Adds a 'Send WhatsApp' Server Action for Odoo Automation Rules and Scheduled Actions."""
    _inherit = "ir.actions.server"

    state = fields.Selection(
        selection_add=[("alomar_whatsapp", "Send WhatsApp")],
        ondelete={"alomar_whatsapp": "cascade"},
    )
    alomar_wa_template_id = fields.Many2one(
        "alomar.wa.template",
        string="WhatsApp Template",
        compute="_compute_alomar_wa_template_id",
        store=True,
        readonly=False,
        ondelete="set null",
        domain="[('active', '=', True), '|', ('model_id', '=', False), ('model_id', '=', model_id)]",
    )
    alomar_wa_account_id = fields.Many2one(
        "alomar.wa.account",
        string="WhatsApp Account",
        ondelete="set null",
        domain="[('provider', '!=', 'click_to_chat')]",
        help="Server-side WhatsApp account (QR Gateway or Meta Cloud API). Leave empty to use the company's default connected account.",
    )

    def _name_depends(self):
        return [*super()._name_depends(), "alomar_wa_template_id"]

    def _generate_action_name(self):
        self.ensure_one()
        if self.state == "alomar_whatsapp" and self.alomar_wa_template_id:
            return _("Send WhatsApp: %s", self.alomar_wa_template_id.name)
        return super()._generate_action_name()

    @api.depends("state")
    def _compute_available_model_ids(self):
        wa_actions = self.filtered(lambda a: a.state == "alomar_whatsapp")
        if wa_actions:
            mail_models = self.env["ir.model"].search([("is_mail_thread", "=", True), ("transient", "=", False)])
            for action in wa_actions:
                action.available_model_ids = mail_models.ids
        super(IrActionsServer, self - wa_actions)._compute_available_model_ids()

    @api.depends("model_id", "state")
    def _compute_alomar_wa_template_id(self):
        self.filtered(
            lambda a: a.state != "alomar_whatsapp"
            or (a.alomar_wa_template_id.model_id and a.alomar_wa_template_id.model_id != a.model_id)
        ).alomar_wa_template_id = False

    def _run_action_alomar_whatsapp_multi(self, eval_context=None):
        if not self.alomar_wa_template_id or self._is_recompute():
            return False
        records = eval_context.get("records") or eval_context.get("record")
        if not records:
            return False
        tmpl = self.alomar_wa_template_id
        Composer = self.env["alomar.wa.composer"]
        for record in records:
            try:
                company = record.company_id if "company_id" in record._fields and record.company_id else self.env.company
                account = self.alomar_wa_account_id or tmpl.account_id or self.env["alomar.wa.account"]._wa_default(company)
                if not account or account.provider == "click_to_chat":
                    _logger.warning("Alomar WA automation skipped for %s (%s): no server-side account.", record._name, record.id)
                    continue
                partner = record if record._name == "res.partner" else Composer._wa_record_partner(record)
                phone = Composer._wa_partner_phone(partner) if partner else ""
                if not phone:
                    continue
                body = tmpl._wa_render_odoo(record) if tmpl.source == "odoo" else tmpl.body_text
                if tmpl.include_portal_link:
                    link = Composer._wa_portal_url(record)
                    if link:
                        body = "%s\n%s" % (body, link) if body else link
                attachment = None
                if tmpl.report_id:
                    rendered = tmpl._wa_render_report(record)
                    if rendered:
                        fname, pdf_bytes = rendered
                        attachment = self.env["ir.attachment"].sudo().create({
                            "name": fname,
                            "raw": pdf_bytes,
                            "mimetype": "application/pdf",
                            "res_model": record._name,
                            "res_id": record.id,
                        })
                account.sudo()._wa_send(
                    phone,
                    body=body,
                    attachment=attachment,
                    template=tmpl if tmpl.source == "meta" else None,
                    partner=partner,
                    record=record,
                )
            except Exception:
                _logger.exception("Alomar WA automation failed for %s (%s)", record._name, record.id)
        return False
