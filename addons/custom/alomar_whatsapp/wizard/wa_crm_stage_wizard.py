# -*- coding: utf-8 -*-
import logging

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from ..models.wa_account import build_click_to_chat_url, normalize_phone

_logger = logging.getLogger(__name__)


class AlomarWaCrmStageWizard(models.TransientModel):
    _name = "alomar.wa.crm.stage.wizard"
    _description = "Send WhatsApp to CRM Leads by Stage"

    state = fields.Selection([("draft", "Prepare"), ("done", "Results")], default="draft", readonly=True)
    stage_ids = fields.Many2many("crm.stage", string="CRM Stages", required=True)
    team_id = fields.Many2one("crm.team", string="Sales Team")
    user_id = fields.Many2one("res.users", string="Salesperson")
    lead_type = fields.Selection(
        [("all", "Leads & Opportunities"), ("lead", "Leads Only"), ("opportunity", "Opportunities Only")],
        string="Record Type",
        default="all",
        required=True,
    )
    tag_ids = fields.Many2many("crm.tag", string="Tags")
    only_with_phone = fields.Boolean(string="Only Leads with Phone Number", default=True)
    skip_opted_out = fields.Boolean(string="Skip Opted-Out Customers (STOP)", default=True)

    lead_ids = fields.Many2many(
        "crm.lead",
        string="Matching Leads",
        compute="_compute_matching_leads",
        store=True,
        readonly=False,
    )
    lead_count = fields.Integer(compute="_compute_lead_count", string="Selected Leads")

    account_id = fields.Many2one(
        "alomar.wa.account",
        string="Send From",
        required=True,
        domain="[('company_id', 'in', allowed_company_ids)]",
        default=lambda self: self.env["alomar.wa.account"]._wa_default(),
    )
    provider = fields.Selection(related="account_id.provider")
    can_send_files = fields.Boolean(related="account_id.can_send_files")

    template_id = fields.Many2one(
        "alomar.wa.template",
        string="WhatsApp Template",
        domain="[('active', '=', True), '|', ('account_id', '=', False), ('account_id', '=', account_id), '|', ('model', '=', False), ('model', '=', 'crm.lead')]",
    )
    template_source = fields.Selection(related="template_id.source")
    template_params = fields.Char(
        string="Meta Template Values",
        help="Values for {{1}}, {{2}}... separated by |",
    )
    body = fields.Text(
        string="Message Body",
        help="Supports dynamic lead expressions like {{ object.contact_name or object.name }} and {{ object.stage_id.name }}.",
    )
    attachment_ids = fields.Many2many(
        "ir.attachment",
        "alomar_wa_crm_stage_attachment_rel",
        "wizard_id",
        "attachment_id",
        string="Attachments (Brochures / PDFs)",
        help="Attach one or more files to send to every matching lead (max 16 MB each).",
    )

    # Campaign summary & queue lines
    result_line_ids = fields.One2many("alomar.wa.crm.stage.line", "wizard_id", string="Delivery Results")
    sent_count = fields.Integer(readonly=True)
    queued_count = fields.Integer(readonly=True)
    skipped_count = fields.Integer(readonly=True)
    failed_count = fields.Integer(readonly=True)

    @api.depends("stage_ids", "team_id", "user_id", "lead_type", "tag_ids", "only_with_phone")
    def _compute_matching_leads(self):
        Lead = self.env["crm.lead"]
        for wiz in self:
            if not wiz.stage_ids:
                wiz.lead_ids = [(5, 0, 0)]
                continue
            domain = [("stage_id", "in", wiz.stage_ids.ids), ("active", "=", True)]
            if wiz.team_id:
                domain.append(("team_id", "=", wiz.team_id.id))
            if wiz.user_id:
                domain.append(("user_id", "=", wiz.user_id.id))
            if wiz.lead_type in ("lead", "opportunity"):
                domain.append(("type", "=", wiz.lead_type))
            if wiz.tag_ids:
                domain.append(("tag_ids", "in", wiz.tag_ids.ids))
            leads = Lead.search(domain, limit=500)
            if wiz.only_with_phone:
                leads = leads.filtered(lambda l: bool(l._wa_get_phone()))
            wiz.lead_ids = [(6, 0, leads.ids)]

    @api.depends("lead_ids")
    def _compute_lead_count(self):
        for wiz in self:
            wiz.lead_count = len(wiz.lead_ids)

    @api.onchange("template_id")
    def _onchange_template_id(self):
        if self.template_id:
            self.body = self.template_id.body_text

    def _render_body_for_lead(self, lead):
        self.ensure_one()
        raw = self.body or (self.template_id.body_text if self.template_id else "") or ""
        if self.template_id and self.template_id.source == "meta":
            params = [p.strip() for p in (self.template_params or "").split("|")] if self.template_params else []
            return self.template_id._wa_render_meta(params)
        if "{{" in raw and "}}" in raw:
            fallback = lead.contact_name or (lead.partner_id.name if lead.partner_id else "") or lead.name or ""
            return self.env["alomar.wa.template"]._wa_render_text(raw, record=lead, fallback_name=fallback)
        return raw

    def action_send_campaign(self):
        self.ensure_one()
        if not self.lead_ids:
            raise UserError(_("No CRM leads match the selected stages and filters."))
        if not self.body and not self.template_id and not self.attachment_ids:
            raise UserError(_("Write a message, choose a template, or attach at least one file."))

        acc = self.account_id
        params = [p.strip() for p in (self.template_params or "").split("|")] if self.template_params else []
        source_atts = list(self.attachment_ids) if self.can_send_files else []
        is_ctc = acc.provider == "click_to_chat"

        lines_vals = []
        sent = queued = skipped = failed = 0
        seen_phones = set()

        for lead in self.lead_ids:
            raw_phone = lead._wa_get_phone()
            country = (
                lead.country_id
                or (lead.partner_id.country_id if lead.partner_id else None)
                or acc.default_country_id
                or acc.company_id.country_id
            )
            clean_phone = normalize_phone(raw_phone, country=country)
            if not clean_phone:
                skipped += 1
                lines_vals.append({
                    "wizard_id": self.id,
                    "lead_id": lead.id,
                    "stage_id": lead.stage_id.id,
                    "phone": raw_phone or "",
                    "status": "skipped",
                    "note": _("Invalid or missing phone number"),
                })
                continue

            if clean_phone in seen_phones:
                skipped += 1
                lines_vals.append({
                    "wizard_id": self.id,
                    "lead_id": lead.id,
                    "stage_id": lead.stage_id.id,
                    "phone": clean_phone,
                    "status": "skipped",
                    "note": _("Duplicate phone number in this batch"),
                })
                continue
            seen_phones.add(clean_phone)

            # Check opt-out before sending
            if self.skip_opted_out:
                conv = self.env["alomar.wa.conversation"].sudo().search(
                    [("account_id", "=", acc.id), ("phone", "=", clean_phone), ("opted_out", "=", True)], limit=1
                )
                if conv:
                    skipped += 1
                    lines_vals.append({
                        "wizard_id": self.id,
                        "lead_id": lead.id,
                        "stage_id": lead.stage_id.id,
                        "phone": clean_phone,
                        "status": "skipped",
                        "note": _("Customer opted out (STOP)"),
                    })
                    continue

            body_text = self._render_body_for_lead(lead)

            if is_ctc:
                # Build clickable queue so user can send each lead smoothly via WhatsApp Web
                queued += 1
                lines_vals.append({
                    "wizard_id": self.id,
                    "lead_id": lead.id,
                    "stage_id": lead.stage_id.id,
                    "phone": clean_phone,
                    "rendered_body": body_text,
                    "click_to_chat_url": build_click_to_chat_url(clean_phone, body_text),
                    "status": "queued",
                    "note": _("Ready — click Open WhatsApp"),
                })
                continue

            lead_attachments = []
            if self.template_id and self.template_id.report_id:
                rendered_pdf = self.template_id._wa_render_report(lead)
                if rendered_pdf:
                    fname, pdf_bytes = rendered_pdf
                    lead_attachments.append(self.env["ir.attachment"].create({
                        "name": fname,
                        "raw": pdf_bytes,
                        "mimetype": "application/pdf",
                        "res_model": "crm.lead",
                        "res_id": lead.id,
                    }))
            for src_att in source_atts:
                lead_attachments.append(self.env["ir.attachment"].create({
                    "name": src_att.name or "attachment",
                    "raw": src_att.raw or b"",
                    "mimetype": src_att.mimetype or "application/octet-stream",
                    "res_model": "crm.lead",
                    "res_id": lead.id,
                }))

            try:
                meta_tmpl = self.template_id if self.template_id and self.template_id.source == "meta" else None
                if not lead_attachments:
                    msg = acc._wa_send(
                        clean_phone,
                        body=body_text,
                        attachment=None,
                        template=meta_tmpl,
                        template_params=params,
                        partner=lead.partner_id,
                        record=lead,
                    )
                    all_ok = msg.state == "sent"
                    err_msg = msg.error
                else:
                    all_ok = True
                    err_msg = ""
                    for idx, att in enumerate(lead_attachments):
                        msg = acc._wa_send(
                            clean_phone,
                            body=body_text if idx == 0 else "",
                            attachment=att,
                            template=meta_tmpl if idx == 0 else None,
                            template_params=params if idx == 0 else None,
                            partner=lead.partner_id,
                            record=lead,
                        )
                        if msg.state != "sent":
                            all_ok = False
                            err_msg = msg.error or _("Failed")
                            break

                if all_ok:
                    sent += 1
                    lines_vals.append({
                        "wizard_id": self.id,
                        "lead_id": lead.id,
                        "stage_id": lead.stage_id.id,
                        "phone": clean_phone,
                        "rendered_body": body_text,
                        "status": "sent",
                        "note": _("Sent (%s files)", len(lead_attachments)) if len(lead_attachments) > 1 else _("Sent"),
                    })
                else:
                    failed += 1
                    lines_vals.append({
                        "wizard_id": self.id,
                        "lead_id": lead.id,
                        "stage_id": lead.stage_id.id,
                        "phone": clean_phone,
                        "rendered_body": body_text,
                        "status": "failed",
                        "note": err_msg or _("Failed"),
                    })
            except Exception as exc:
                failed += 1
                lines_vals.append({
                    "wizard_id": self.id,
                    "lead_id": lead.id,
                    "stage_id": lead.stage_id.id,
                    "phone": clean_phone,
                    "rendered_body": body_text,
                    "status": "failed",
                    "note": str(exc),
                })

        self.result_line_ids.unlink()
        if lines_vals:
            self.env["alomar.wa.crm.stage.line"].create(lines_vals)

        self.write({
            "state": "done",
            "sent_count": sent,
            "queued_count": queued,
            "skipped_count": skipped,
            "failed_count": failed,
        })
        return {
            "type": "ir.actions.act_window",
            "name": _("CRM Stage WhatsApp Results"),
            "res_model": self._name,
            "res_id": self.id,
            "view_mode": "form",
            "target": "new",
        }


class AlomarWaCrmStageLine(models.TransientModel):
    _name = "alomar.wa.crm.stage.line"
    _description = "CRM Stage WhatsApp Campaign Result Line"

    wizard_id = fields.Many2one("alomar.wa.crm.stage.wizard", required=True, ondelete="cascade")
    lead_id = fields.Many2one("crm.lead", string="Lead / Opportunity", readonly=True)
    stage_id = fields.Many2one("crm.stage", string="Stage", readonly=True)
    phone = fields.Char(readonly=True)
    rendered_body = fields.Text(string="Message", readonly=True)
    click_to_chat_url = fields.Char(readonly=True)
    status = fields.Selection(
        [("queued", "Ready"), ("sent", "Sent"), ("skipped", "Skipped"), ("failed", "Failed")],
        readonly=True,
    )
    note = fields.Char(string="Details", readonly=True)

    def action_open_click_to_chat(self):
        """Log the Click-to-Chat message in Chatter/Inbox and open WhatsApp Web for this lead."""
        self.ensure_one()
        wiz = self.wizard_id
        msg = wiz.account_id._wa_send(
            self.phone,
            body=self.rendered_body or "",
            partner=self.lead_id.partner_id,
            record=self.lead_id,
        )
        self.write({"status": "sent", "note": _("Opened in WhatsApp Web & logged")})
        return {
            "type": "ir.actions.act_url",
            "url": msg.click_to_chat_url or self.click_to_chat_url,
            "target": "new",
        }
