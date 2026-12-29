# -*- coding: utf-8 -*-
import logging

from odoo import _, api, fields, models

_logger = logging.getLogger(__name__)


class CrmLead(models.Model):
    _inherit = "crm.lead"

    alomar_wa_message_count = fields.Integer(
        compute="_compute_alomar_wa_message_count",
        string="WhatsApp Messages",
    )

    def _compute_alomar_wa_message_count(self):
        if not self.env.user.has_group("alomar_whatsapp.group_wa_user"):
            for lead in self:
                lead.alomar_wa_message_count = 0
            return
        groups = self.env["alomar.wa.message"]._read_group(
            [("res_model", "=", "crm.lead"), ("res_id", "in", self.ids)],
            ["res_id"],
            ["__count"],
        )
        counts = {res_id: count for res_id, count in groups}
        for lead in self:
            lead.alomar_wa_message_count = counts.get(lead.id, 0)

    def _wa_get_phone(self):
        self.ensure_one()
        return self.phone or (self.partner_id.phone if self.partner_id else "") or ""

    def action_alomar_wa_send(self):
        """Open the WhatsApp Composer directly from a CRM Lead / Opportunity."""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Send WhatsApp Message"),
            "res_model": "alomar.wa.composer",
            "view_mode": "form",
            "target": "new",
            "context": {
                "active_model": "crm.lead",
                "active_id": self.id,
                "active_ids": [self.id],
            },
        }

    def action_alomar_wa_messages(self):
        """Open WhatsApp message log linked to this Lead."""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("WhatsApp — %s", self.name),
            "res_model": "alomar.wa.message",
            "view_mode": "list",
            "domain": [("res_model", "=", "crm.lead"), ("res_id", "=", self.id)],
        }

    @api.model_create_multi
    def create(self, vals_list):
        leads = super().create(vals_list)
        if not self.env.context.get("skip_alomar_wa_stage_auto"):
            leads._alomar_wa_trigger_stage_auto()
        return leads

    def write(self, vals):
        old_stages = {lead.id: lead.stage_id.id for lead in self} if "stage_id" in vals else {}
        res = super().write(vals)
        if "stage_id" in vals and not self.env.context.get("skip_alomar_wa_stage_auto"):
            changed = self.filtered(lambda l: l.stage_id and l.stage_id.id != old_stages.get(l.id))
            if changed:
                changed._alomar_wa_trigger_stage_auto()
        return res

    def _alomar_wa_trigger_stage_auto(self):
        """Send automatic WhatsApp template when a lead enters a stage with wa_auto_send enabled."""
        Composer = self.env["alomar.wa.composer"]
        Message = self.env["alomar.wa.message"].sudo()
        Account = self.env["alomar.wa.account"].sudo()

        for lead in self:
            stage = lead.stage_id.sudo()
            if not (stage and stage.wa_auto_send and stage.wa_template_id):
                continue
            phone = lead._wa_get_phone()
            if not phone:
                continue
            tmpl = stage.wa_template_id
            company = lead.company_id or self.env.company
            account = stage.wa_account_id or tmpl.account_id or Account._wa_default(company)
            if not account or account.provider == "click_to_chat":
                _logger.info("Alomar WA stage auto-send skipped for lead %s: no server-side account.", lead.id)
                continue

            if stage.wa_send_once:
                already = Message.search_count([
                    ("res_model", "=", "crm.lead"),
                    ("res_id", "=", lead.id),
                    ("template_id", "=", tmpl.id),
                    ("direction", "=", "out"),
                    ("state", "!=", "failed"),
                ])
                if already:
                    continue

            try:
                body = tmpl._wa_render_odoo(lead) if tmpl.source == "odoo" else tmpl.body_text
                if tmpl.include_portal_link:
                    link = Composer._wa_portal_url(lead)
                    if link and link not in (body or ""):
                        body = "%s\n%s" % (body, link) if body else link
                attachment = None
                if tmpl.report_id:
                    rendered = tmpl._wa_render_report(lead)
                    if rendered:
                        fname, pdf_bytes = rendered
                        attachment = self.env["ir.attachment"].sudo().create({
                            "name": fname,
                            "raw": pdf_bytes,
                            "mimetype": "application/pdf",
                            "res_model": "crm.lead",
                            "res_id": lead.id,
                        })
                account._wa_send(
                    phone,
                    body=body,
                    attachment=attachment,
                    template=tmpl,
                    partner=lead.partner_id,
                    record=lead,
                )
            except Exception:
                # Never block CRM stage drag-and-drop if WhatsApp fails or customer opted out
                _logger.warning("Alomar WA stage auto-send failed for lead %s (stage %s)", lead.id, stage.name, exc_info=True)
