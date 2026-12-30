# -*- coding: utf-8 -*-
import re

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from ..models.wa_account import icp_get, normalize_phone


class AlomarWaComposer(models.TransientModel):
    _name = "alomar.wa.composer"
    _description = "Send WhatsApp Message"

    res_model = fields.Char(readonly=True)
    res_id = fields.Integer(readonly=True)
    res_ids_csv = fields.Char(readonly=True)
    record_name = fields.Char(string="Document", readonly=True)
    account_id = fields.Many2one(
        "alomar.wa.account",
        string="Send From",
        required=True,
        domain="[('company_id', 'in', allowed_company_ids)]",
        default=lambda self: self.env["alomar.wa.account"]._wa_default(),
    )
    provider = fields.Selection(related="account_id.provider")
    can_send_files = fields.Boolean(related="account_id.can_send_files")
    partner_id = fields.Many2one("res.partner", string="Recipient")
    phone = fields.Char(string="Phone Number", required=True)
    template_id = fields.Many2one(
        "alomar.wa.template",
        string="Template",
        domain="[('active', '=', True), '|', ('account_id', '=', False), ('account_id', '=', account_id), '|', ('model', '=', False), ('model', '=', res_model)]",
    )
    template_source = fields.Selection(related="template_id.source")
    template_params = fields.Char(
        string="Meta Template Values",
        help="Values for {{1}}, {{2}}... separated by |",
    )
    body = fields.Text(string="Message")
    report_id = fields.Many2one(
        "ir.actions.report",
        string="Attach Document PDF",
        domain="[('model', '=', res_model), ('report_type', '=', 'qweb-pdf')]",
    )
    attachment_ids = fields.Many2many(
        "ir.attachment",
        "alomar_wa_composer_attachment_rel",
        "composer_id",
        "attachment_id",
        string="Extra Attachments",
        help="Attach one or more files (PDFs, images, videos, documents — max 16 MB each).",
    )
    include_portal_link = fields.Boolean(
        string="Include Portal Link",
        help="Append the secure Odoo portal link of this document to the message.",
    )
    has_portal_link = fields.Boolean(compute="_compute_has_portal_link")
    window_info = fields.Char(compute="_compute_window_info", string="Messaging Window")

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        model = self.env.context.get("active_model")
        active_ids = self.env.context.get("active_ids") or (
            [self.env.context.get("active_id")] if self.env.context.get("active_id") else []
        )
        if model and active_ids and model in self.env and model != self._name:
            records = self.env[model].browse(active_ids).exists()
            if records:
                partners = records if model == "res.partner" else self._wa_records_partners(records)
                if len(records) > 1 and len(partners) > 1:
                    raise UserError(_("Selected documents belong to different customers. Please select documents of a single customer."))
                primary = records[0]
                partner = partners[:1]
                res.update(
                    res_model=model,
                    res_id=primary.id,
                    res_ids_csv=",".join(str(i) for i in records.ids),
                    record_name=", ".join(records.mapped("display_name")),
                )
                if partner:
                    res.update(partner_id=partner.id, phone=self._wa_record_phone(primary, partner))
                else:
                    direct_phone = self._wa_record_phone(primary, partner)
                    if direct_phone:
                        res["phone"] = direct_phone

                recipient_name = (
                    (partner.name if partner else "")
                    or (primary.contact_name if "contact_name" in primary._fields and primary.contact_name else "")
                    or primary.display_name
                )

                # Auto-apply template if passed in context
                tmpl_id = res.get("template_id") or self.env.context.get("default_template_id")
                tmpl = self.env["alomar.wa.template"].browse(tmpl_id).exists() if tmpl_id else None
                if tmpl:
                    res["body"] = tmpl._wa_render_odoo(primary) if tmpl.source == "odoo" else tmpl.body_text
                    if tmpl.report_id:
                        res["report_id"] = tmpl.report_id.id
                    if tmpl.include_portal_link:
                        res["include_portal_link"] = True
                elif model != "res.partner":
                    if len(records) == 1:
                        report = self.env["ir.actions.report"].sudo().search(
                            [("model", "=", model), ("report_type", "=", "qweb-pdf")], limit=1
                        )
                        res["report_id"] = report.id or False
                        res["body"] = _(
                            "Hello %(name)s,\n\nRegarding %(doc)s.",
                            name=recipient_name,
                            doc=primary.display_name,
                        )
                    else:
                        doc_list = "\n".join("• %s" % r.display_name for r in records)
                        res["body"] = _(
                            "Hello %(name)s,\n\nRegarding the following documents:\n%(docs)s",
                            name=recipient_name,
                            docs=doc_list,
                        )
                elif partner:
                    res["body"] = _("Hello %s,", partner.name)
        return res

    @api.model
    def _wa_record_phone(self, record, partner=None):
        if record and "phone" in record._fields and record.phone:
            return record.phone
        return self._wa_partner_phone(partner)

    @api.model
    def _wa_record_partner(self, record):
        for fname in ("partner_id", "commercial_partner_id"):
            field = record._fields.get(fname)
            if field and field.type == "many2one" and field.comodel_name == "res.partner" and record[fname]:
                return record[fname]
        return self.env["res.partner"]

    @api.model
    def _wa_records_partners(self, records):
        partners = self.env["res.partner"]
        for rec in records:
            partners |= self._wa_record_partner(rec)
        return partners

    @api.model
    def _wa_partner_phone(self, partner):
        if not partner:
            return ""
        return ("mobile" in partner._fields and partner.mobile) or partner.phone or ""

    @api.model
    def _wa_portal_url(self, record):
        if not record or not hasattr(record, "get_portal_url"):
            return ""
        base = icp_get(self.env, "web.base.url", "").rstrip("/")
        if not base:
            return ""
        try:
            url = record.sudo().get_portal_url()
            return "%s%s" % (base, url) if url and url.startswith("/") else (url or "")
        except Exception:
            return ""

    @api.depends("res_model", "res_id")
    def _compute_has_portal_link(self):
        for w in self:
            has_link = False
            if w.res_model and w.res_id and w.res_model in self.env:
                rec = self.env[w.res_model].browse(w.res_id).exists()
                has_link = bool(rec and hasattr(rec, "get_portal_url"))
            w.has_portal_link = has_link

    @api.depends("account_id", "phone", "partner_id")
    def _compute_window_info(self):
        for w in self:
            if not w.account_id:
                w.window_info = False
            elif w.account_id.provider in ("baileys", "click_to_chat"):
                w.window_info = _("Always open")
            else:
                country = w.partner_id.country_id or w.account_id.default_country_id or w.account_id.company_id.country_id
                clean = normalize_phone(w.phone, country=country)
                conv = clean and self.env["alomar.wa.conversation"].sudo().search(
                    [("account_id", "=", w.account_id.id), ("phone", "=", clean)], limit=1
                )
                w.window_info = conv.window_info if conv else _("Closed — Meta approved templates only")

    @api.onchange("partner_id")
    def _onchange_partner_id(self):
        if self.partner_id:
            self.phone = self._wa_partner_phone(self.partner_id)

    @api.onchange("template_id")
    def _onchange_template_id(self):
        if not self.template_id:
            return
        record = None
        if self.res_model and self.res_id and self.res_model in self.env:
            record = self.env[self.res_model].browse(self.res_id).exists()
        target = record or self.partner_id or None
        fallback = self.partner_id.name if self.partner_id else ""
        if self.template_id.source == "odoo":
            self.body = self.template_id._wa_render_odoo(target, fallback_name=fallback)
            if self.template_id.report_id:
                self.report_id = self.template_id.report_id
            if self.template_id.include_portal_link:
                self.include_portal_link = True
        else:
            self.body = self.template_id.body_text

    def action_send(self):
        self.ensure_one()
        record = self.env[self.res_model].browse(self.res_id).exists() if self.res_model and self.res_id else None
        body = self.body or ""
        if "{{" in body and "}}" in body and (not self.template_id or self.template_id.source != "meta"):
            body = self.env["alomar.wa.template"]._wa_render_text(
                body,
                record=record or self.partner_id or None,
                fallback_name=self.partner_id.name if self.partner_id else "",
            )
        if self.include_portal_link and record:
            link = self._wa_portal_url(record)
            if link and link not in body:
                body = "%s\n%s" % (body, link) if body else link

        attachments = []
        if self.can_send_files:
            if self.report_id and record:
                pdf, _fmt = self.env["ir.actions.report"].sudo()._render_qweb_pdf(self.report_id, [record.id])
                safe_name = re.sub(r'[\\/:*?"<>|]+', "-", record.display_name or "document")
                attachments.append(self.env["ir.attachment"].create({
                    "name": "%s.pdf" % safe_name,
                    "raw": pdf,
                    "mimetype": "application/pdf",
                    "res_model": record._name,
                    "res_id": record.id,
                }))
            for att in self.attachment_ids:
                attachments.append(self.env["ir.attachment"].create({
                    "name": att.name or "attachment",
                    "raw": att.raw or b"",
                    "mimetype": att.mimetype or "application/octet-stream",
                    "res_model": record._name if record else "res.partner",
                    "res_id": record.id if record else (self.partner_id.id or 0),
                }))

        params = [p.strip() for p in (self.template_params or "").split("|")] if self.template_params else []
        meta_tmpl = self.template_id if self.template_id and self.template_id.source == "meta" else None

        if not attachments:
            message = self.account_id._wa_send(
                self.phone,
                body=body,
                attachment=None,
                template=meta_tmpl,
                template_params=params,
                partner=self.partner_id,
                record=record,
            )
            if message.state == "failed":
                raise UserError(_("Message was not sent: %s", message.error))
        else:
            # First attachment carries the message text as its caption; extra attachments follow in order
            first_msg = None
            for idx, att in enumerate(attachments):
                msg = self.account_id._wa_send(
                    self.phone,
                    body=body if idx == 0 else "",
                    attachment=att,
                    template=meta_tmpl if idx == 0 else None,
                    template_params=params if idx == 0 else None,
                    partner=self.partner_id,
                    record=record,
                )
                if msg.state == "failed":
                    raise UserError(_("Attachment '%(name)s' was not sent: %(err)s", name=att.name, err=msg.error))
                if idx == 0:
                    first_msg = msg
            message = first_msg

        if message.click_to_chat_url:
            return {"type": "ir.actions.act_url", "url": message.click_to_chat_url, "target": "new"}
        if len(attachments) > 1:
            toast = _("WhatsApp message and %(count)s files sent to %(phone)s.", count=len(attachments), phone=message.phone)
        else:
            toast = _("WhatsApp message sent to %s.", message.phone)
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "type": "success",
                "message": toast,
                "next": {"type": "ir.actions.act_window_close"},
            },
        }

    @api.model
    def _wa_sync_bindings(self, model_names):
        """Sync contextual 'Send WhatsApp' Action items across configured models."""
        Action = self.env["ir.actions.act_window"].sudo()
        existing = Action.search([("res_model", "=", self._name), ("binding_model_id", "!=", False)])
        models_ = self.env["ir.model"].sudo().search([("model", "in", list(model_names))])
        obsolete = existing.filtered(lambda a: a.binding_model_id not in models_)
        existing -= obsolete
        obsolete.unlink()
        group = self.env.ref("alomar_whatsapp.group_wa_user")
        group_field = "group_ids" if "group_ids" in Action._fields else "groups_id"
        for model in models_ - existing.mapped("binding_model_id"):
            Action.create({
                "name": _("Send WhatsApp"),
                "res_model": self._name,
                "view_mode": "form",
                "target": "new",
                "binding_model_id": model.id,
                "binding_view_types": "form,list",
                group_field: [(6, 0, group.ids)],
            })
