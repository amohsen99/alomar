# -*- coding: utf-8 -*-
import json
import re

from markupsafe import Markup, escape

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools.safe_eval import safe_eval, time

EXPRESSION_RE = re.compile(r"\{\{\s*(.+?)\s*\}\}")
WA_FORMATS = [
    (re.compile(r"\*([^*\n]+)\*"), "b"),
    (re.compile(r"(?<!\w)_([^_\n]+)_(?!\w)"), "i"),
    (re.compile(r"~([^~\n]+)~"), "s"),
]


class _SafeRecordProxy:
    """Attribute-tolerant read-only view over an Odoo record (or fallback dict).

    Allows expressions like ``object.contact_name or object.partner_id.name or object.name``
    to work cleanly across ``crm.lead``, ``res.partner``, ``account.move``, and unknown
    WhatsApp conversations without raising ``AttributeError`` on missing fields.
    """

    def __init__(self, record=None, fallback_name=""):
        self._record = record
        self._fallback_name = fallback_name or ""

    def __bool__(self):
        return bool(self._record or self._fallback_name)

    def __str__(self):
        if self._record:
            return self._record.display_name or ""
        return self._fallback_name

    def __getattr__(self, attr):
        if attr.startswith("_"):
            raise AttributeError(attr)
        rec = self._record
        if rec and attr in rec._fields:
            val = rec[attr]
            field = rec._fields[attr]
            if field.type == "many2one":
                return _SafeRecordProxy(val) if val else _SafeRecordProxy()
            if field.type in ("one2many", "many2many"):
                return ", ".join(val.mapped("display_name")) if val else ""
            return val if val not in (False, None) else ""
        if attr in ("name", "display_name", "contact_name") and self._fallback_name:
            return self._fallback_name
        return _SafeRecordProxy()


class AlomarWaTemplate(models.Model):
    """Unified WhatsApp Templates:
    - ``odoo``: Dynamic Odoo inline templates ({{ object.partner_id.name }}) with QWeb PDF attachment & live preview.
    - ``meta``: Approved Meta Cloud API templates ({{1}}, {{2}}) synced from Meta Business Manager.
    """
    _name = "alomar.wa.template"
    _inherit = ["mail.render.mixin"]
    _description = "WhatsApp Template"
    _order = "source, name, language"

    _unrestricted_rendering = True

    name = fields.Char(required=True, translate=True)
    active = fields.Boolean(default=True)
    source = fields.Selection(
        [
            ("odoo", "Odoo Dynamic Template ({{ object... }} + PDF)"),
            ("meta", "Meta Cloud API Approved Template ({{1}})"),
        ],
        required=True,
        default="odoo",
    )
    account_id = fields.Many2one(
        "alomar.wa.account",
        string="WhatsApp Account",
        ondelete="cascade",
        index=True,
        help="Leave empty for Odoo templates to allow use with any account.",
    )
    company_id = fields.Many2one(
        "res.company",
        string="Company",
        default=lambda self: self.env.company,
    )
    language = fields.Char(string="Template Language", required=True, default="ar", help="Language code, e.g. ar, en, en_US.")
    category = fields.Selection(
        [("utility", "Utility"), ("marketing", "Marketing"), ("authentication", "Authentication")],
        default="utility",
    )
    status = fields.Selection(
        [
            ("approved", "Approved"),
            ("pending", "Pending"),
            ("rejected", "Rejected"),
            ("paused", "Paused"),
            ("disabled", "Disabled"),
            ("other", "Other"),
        ],
        default="approved",
    )
    header_type = fields.Selection(
        [("none", "None"), ("text", "Text"), ("image", "Image"), ("document", "Document"), ("video", "Video")],
        default="none",
    )

    # Odoo dynamic template options
    model_id = fields.Many2one(
        "ir.model",
        string="Applies To",
        ondelete="cascade",
        domain=[("is_mail_thread", "=", True), ("transient", "=", False)],
        help="Target Odoo document (e.g. Contact, Invoice, Sales Order) for {{ object... }} expressions and PDF reports.",
    )
    model = fields.Char(related="model_id.model", store=True, index=True)
    report_id = fields.Many2one(
        "ir.actions.report",
        string="Attach PDF Report",
        domain="[('model', '=', model), ('report_type', '=', 'qweb-pdf')]",
        help="Automatically generated as PDF and attached when sending with this template.",
    )
    include_portal_link = fields.Boolean(
        string="Append Portal Link",
        help="When available on the document, automatically append the secure Odoo portal share link.",
    )
    sidebar_action_id = fields.Many2one("ir.actions.act_window", readonly=True, copy=False)

    body_text = fields.Text(
        string="Message Body",
        required=True,
        translate=True,
        help="For Odoo templates use {{ object.partner_id.name }}. For Meta templates use {{1}}, {{2}}... "
             "WhatsApp formatting: *bold*, _italic_, ~strikethrough~.",
    )
    variable_count = fields.Integer(compute="_compute_variable_count", string="Meta Variables")
    components_json = fields.Text(string="Meta Components JSON")
    preview_html = fields.Html(compute="_compute_preview_html", sanitize=False, string="WhatsApp Preview")

    @api.depends("model")
    def _compute_render_model(self):
        for tmpl in self:
            tmpl.render_model = tmpl.model or False

    @api.depends("body_text", "source")
    def _compute_variable_count(self):
        for tmpl in self:
            if tmpl.source == "meta":
                nums = {int(n) for n in re.findall(r"\{\{\s*(\d+)\s*\}\}", tmpl.body_text or "")}
                tmpl.variable_count = max(nums) if nums else 0
            else:
                tmpl.variable_count = 0

    @api.depends("name", "language", "source")
    def _compute_display_name(self):
        for tmpl in self:
            suffix = " [%s]" % tmpl.language if tmpl.language else ""
            prefix = "[Meta] " if tmpl.source == "meta" else ""
            tmpl.display_name = "%s%s%s" % (prefix, tmpl.name or "", suffix)

    @api.depends("body_text", "report_id", "model", "source")
    def _compute_preview_html(self):
        for tmpl in self:
            tmpl.preview_html = tmpl._build_preview_html() if tmpl.body_text else False

    def unlink(self):
        self.sudo().sidebar_action_id.unlink()
        return super().unlink()

    def action_create_sidebar_action(self):
        view = self.env.ref("alomar_whatsapp.wa_composer_view_form")
        for tmpl in self.filtered(lambda t: t.model_id and not t.sidebar_action_id):
            tmpl.sidebar_action_id = self.env["ir.actions.act_window"].sudo().create({
                "name": _("WhatsApp: %s", tmpl.name),
                "res_model": "alomar.wa.composer",
                "context": "{'default_template_id': %d}" % tmpl.id,
                "view_mode": "form",
                "view_id": view.id,
                "target": "new",
                "binding_model_id": tmpl.model_id.id,
            })

    def action_unlink_sidebar_action(self):
        self.sudo().sidebar_action_id.unlink()

    # ------------------------------------------------------------------ Rendering

    def _wa_render_meta(self, params):
        self.ensure_one()
        if len(params) < self.variable_count:
            raise UserError(_("Template '%(name)s' requires %(count)s values.", name=self.name, count=self.variable_count))
        return re.sub(
            r"\{\{\s*(\d+)\s*\}\}",
            lambda m: params[int(m.group(1)) - 1] if int(m.group(1)) <= len(params) else m.group(0),
            self.body_text or "",
        )

    def _wa_render_odoo(self, record, fallback_name=""):
        self.ensure_one()
        return self._wa_render_text(self.body_text or "", record=record, fallback_name=fallback_name)

    @api.model
    def _wa_render_text(self, raw_text, record=None, fallback_name=""):
        """Render ``{{ object... }}`` inline expressions safely for any record or conversation."""
        raw = raw_text or ""
        if "{{" not in raw or "}}" not in raw:
            return raw

        # 1) Try native Odoo inline_template engine on the target record first
        if record:
            try:
                rendered = self._render_template(raw, record._name, [record.id], engine="inline_template")
                result = (rendered.get(record.id) or "").strip()
                if result and "{{" not in result:
                    return result
            except Exception:
                pass

        # 2) Attribute-tolerant fallback (handles cross-model expressions like contact_name on res.partner
        #    or Live Inbox conversations without a linked res.partner yet)
        proxy_obj = _SafeRecordProxy(record=record, fallback_name=fallback_name)

        def _eval_expr(match):
            expr = match.group(1).strip()
            try:
                val = safe_eval(expr, {"object": proxy_obj})
                if isinstance(val, _SafeRecordProxy):
                    return str(val)
                return "" if val in (False, None) else str(val)
            except Exception:
                return match.group(0)

        return EXPRESSION_RE.sub(_eval_expr, raw).strip()

    def _wa_render_report(self, record):
        """Render QWeb PDF for ``record`` if report_id is set. Returns (filename, bytes) or None."""
        self.ensure_one()
        if not self.report_id or not record:
            return None
        pdf_bytes, report_format = self.env["ir.actions.report"].sudo()._render_qweb_pdf(self.report_id, [record.id])
        name = record.display_name or _("Document")
        if self.report_id.print_report_name:
            try:
                name = safe_eval(self.report_id.print_report_name, {"object": record, "time": time})
            except Exception:
                pass
        name = re.sub(r'[\\/:*?"<>|]+', "-", str(name))
        ext = ".%s" % (report_format or "pdf")
        if not name.endswith(ext):
            name += ext
        return name, pdf_bytes

    def _build_preview_html(self):
        self.ensure_one()
        raw = self.body_text or ""
        exprs = list(dict.fromkeys(EXPRESSION_RE.findall(raw)))
        sample_values = {}
        if self.source == "odoo" and exprs:
            target_model = self.model if (self.model and self.model in self.env) else "res.partner"
            sample = self.env[target_model].search([], limit=1)
            if sample:
                for expr in exprs:
                    rendered_val = self._wa_render_text("{{ %s }}" % expr, record=sample, fallback_name=sample.display_name)
                    sample_values[expr] = rendered_val if rendered_val and "{{" not in rendered_val else False

        placeholder_str = str(escape(EXPRESSION_RE.sub(lambda m: "\x00%d\x00" % exprs.index(m.group(1)), raw)))
        for pattern, tag in WA_FORMATS:
            placeholder_str = pattern.sub(r"<%s>\1</%s>" % (tag, tag), placeholder_str)

        def _replace(match):
            expr = exprs[int(match.group(1))]
            val = sample_values.get(expr) or "{{ %s }}" % expr
            return str(Markup('<span class="o_alomar_wa_preview_var" title="%s">%s</span>') % (expr, val))

        body = Markup(re.sub(r"\x00(\d+)\x00", _replace, placeholder_str.replace("\n", "<br/>")))
        pdf_header = Markup("")
        if self.report_id:
            pdf_header = Markup(
                '<div class="o_alomar_wa_preview_doc"><span class="badge text-bg-danger me-2">PDF</span><span>%s.pdf</span></div>'
            ) % (self.report_id.name or _("Document"))
        return Markup(
            '<div class="o_alomar_wa_preview"><div class="o_alomar_wa_preview_bubble" dir="auto">%s'
            '<div class="o_alomar_wa_preview_text">%s</div>'
            '<div class="o_alomar_wa_preview_time">12:00 ✓✓</div></div></div>'
        ) % (pdf_header, body)

    @api.model
    def _wa_upsert_meta(self, account, item):
        components = item.get("components") or []
        body = next((c.get("text") for c in components if c.get("type") == "BODY"), "")
        header = next((c for c in components if c.get("type") == "HEADER"), None)
        header_type = (header.get("format") or "text").lower() if header else "none"
        status = (item.get("status") or "").lower()
        cat = (item.get("category") or "utility").lower()
        vals = {
            "source": "meta",
            "account_id": account.id,
            "company_id": account.company_id.id,
            "name": item.get("name"),
            "language": item.get("language") or "en",
            "category": cat if cat in ("marketing", "utility", "authentication") else "utility",
            "status": status if status in ("approved", "pending", "rejected", "paused", "disabled") else "other",
            "header_type": header_type if header_type in ("text", "image", "document", "video") else "none",
            "body_text": body or "-",
            "components_json": json.dumps(components, ensure_ascii=False),
            "active": True,
        }
        tmpl = self.with_context(active_test=False).search([
            ("source", "=", "meta"),
            ("account_id", "=", account.id),
            ("name", "=", vals["name"]),
            ("language", "=", vals["language"]),
        ], limit=1)
        if tmpl:
            tmpl.write(vals)
            return tmpl
        return self.create(vals)
