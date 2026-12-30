# -*- coding: utf-8 -*-
import hashlib
import hmac
import json

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

from ..models.wa_account import build_click_to_chat_url, normalize_phone


@tagged("post_install", "-at_install")
class TestAlomarWhatsapp(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.egypt = cls.env.ref("base.eg")
        cls.account_ctc = cls.env["alomar.wa.account"].create({
            "name": "Test Click-to-Chat",
            "provider": "click_to_chat",
            "default_country_id": cls.egypt.id,
        })
        cls.account_gw = cls.env["alomar.wa.account"].create({
            "name": "Test Baileys Gateway",
            "provider": "baileys",
            "gateway_url": "http://alomar-wa-gateway:3000",
            "gateway_key": "0123456789abcdef0123456789abcdef",
            "default_country_id": cls.egypt.id,
        })
        cls.partner = cls.env["res.partner"].create({
            "name": "أحمد محمد",
            "phone": "٠١٠٠١٢٣٤٥٦٧",
            "country_id": cls.egypt.id,
        })

    def test_phone_normalization_arabic_digits(self):
        self.assertEqual(normalize_phone("٠١٠٠١٢٣٤٥٦٧", self.egypt), "+201001234567")
        self.assertEqual(normalize_phone("0020 100-123-4567", self.egypt), "+201001234567")
        self.assertEqual(normalize_phone("+966 50 123 4567"), "+966501234567")
        self.assertIsNone(normalize_phone("123"))

    def test_click_to_chat_url_and_chatter(self):
        url = build_click_to_chat_url("+201001234567", "مرحباً أحمد\nفاتورة #10")
        self.assertIn("phone=201001234567", url)
        self.assertNotIn(" ", url)
        self.assertIn("%0A", url)

        msg = self.account_ctc._wa_send(self.partner.phone, body="مرحباً أحمد", partner=self.partner)
        self.assertEqual(msg.state, "sent")
        self.assertTrue(msg.click_to_chat_url.startswith("https://api.whatsapp.com/send?"))
        self.assertEqual(msg.conversation_id.partner_id, self.partner)
        # Ensure clean body (not %20 junk) is posted to chatter
        last_note = self.partner.message_ids.filtered(lambda m: "مرحباً أحمد" in (m.body or ""))
        self.assertTrue(last_note)
        self.assertNotIn("%20", last_note[0].body)

    def test_incoming_stop_and_start_arabic(self):
        payload = {
            "messages": [
                {"id": "WAMID-1", "from": "201001234567", "type": "text", "text": "توقف", "name": "Ahmed"}
            ]
        }
        raw = json.dumps(payload).encode("utf-8")
        sig = hmac.new(self.account_gw.gateway_key.encode("utf-8"), raw, hashlib.sha256).hexdigest()
        self.assertTrue(self.account_gw._wa_check_signature(raw, {"X-Alomar-WA-Signature": sig}))
        self.assertFalse(self.account_gw._wa_check_signature(raw, {"X-Alomar-WA-Signature": "wrong"}))

        self.account_gw._wa_process(payload)
        conv = self.env["alomar.wa.conversation"].search([
            ("account_id", "=", self.account_gw.id),
            ("phone", "=", "+201001234567"),
        ])
        self.assertTrue(conv)
        self.assertTrue(conv.opted_out)
        self.assertEqual(conv.unread_count, 1)

        with self.assertRaises(UserError):
            self.account_gw._wa_send("+201001234567", body="Test blocked")

        # Customer sends START in Arabic
        self.account_gw._wa_process({
            "messages": [{"id": "WAMID-2", "from": "201001234567", "type": "text", "text": "ابدأ"}]
        })
        self.assertFalse(conv.opted_out)

    def test_dynamic_odoo_template_and_composer(self):
        tmpl = self.env["alomar.wa.template"].create({
            "name": "Partner Greeting Test",
            "source": "odoo",
            "language": "ar",
            "model_id": self.env.ref("base.model_res_partner").id,
            "body_text": "أهلاً *{{ object.name }}*",
        })
        rendered = tmpl._wa_render_odoo(self.partner)
        self.assertEqual(rendered, "أهلاً *أحمد محمد*")
        self.assertIn("<b>", str(tmpl.preview_html))

        composer = self.env["alomar.wa.composer"].with_context(
            active_model="res.partner", active_id=self.partner.id, default_template_id=tmpl.id
        ).create({"account_id": self.account_ctc.id})
        self.assertEqual(composer.partner_id, self.partner)
        self.assertEqual(composer.body, "أهلاً *أحمد محمد*")
        action = composer.action_send()
        self.assertEqual(action["type"], "ir.actions.act_url")

    def test_crm_stage_auto_send_and_send_once(self):
        from unittest.mock import patch

        stage_new = self.env["crm.stage"].create({"name": "WA Test New", "sequence": 1})
        stage_prop = self.env["crm.stage"].create({"name": "WA Test Proposal", "sequence": 2})
        tmpl = self.env["alomar.wa.template"].create({
            "name": "CRM Stage Auto Test",
            "source": "odoo",
            "language": "ar",
            "model_id": self.env.ref("crm.model_crm_lead").id,
            "body_text": "أهلاً {{ object.contact_name }} - مرحلة {{ object.stage_id.name }}",
        })
        stage_prop.write({
            "wa_auto_send": True,
            "wa_template_id": tmpl.id,
            "wa_account_id": self.account_gw.id,
            "wa_send_once": True,
        })

        lead = self.env["crm.lead"].create({
            "name": "فرصة شراء عقار",
            "contact_name": "محمود علي",
            "phone": "٠١١١٢٣٤٥٦٧٨",
            "country_id": self.egypt.id,
            "stage_id": stage_new.id,
        })

        with patch.object(type(self.account_gw), "_wa_send_gateway", return_value="GW-CRM-1") as mock_send:
            lead.write({"stage_id": stage_prop.id})
            self.assertEqual(mock_send.call_count, 1)
            sent_phone, sent_body, _att = mock_send.call_args[0]
            self.assertEqual(sent_phone, "+201112345678")
            self.assertEqual(sent_body, "أهلاً محمود علي - مرحلة WA Test Proposal")

            # Moving out and back in should NOT re-send when wa_send_once=True
            lead.write({"stage_id": stage_new.id})
            lead.write({"stage_id": stage_prop.id})
            self.assertEqual(mock_send.call_count, 1)

    def test_crm_stage_campaign_wizard_server_and_click_to_chat(self):
        from unittest.mock import patch

        stage_a = self.env["crm.stage"].create({"name": "Campaign Stage A", "sequence": 10})
        stage_b = self.env["crm.stage"].create({"name": "Campaign Stage B", "sequence": 11})

        lead1 = self.env["crm.lead"].create({
            "name": "Lead One",
            "contact_name": "سارة",
            "phone": "01099887766",
            "country_id": self.egypt.id,
            "stage_id": stage_a.id,
        })
        lead2 = self.env["crm.lead"].create({
            "name": "Lead Two (No Phone)",
            "contact_name": "بدون رقم",
            "stage_id": stage_a.id,
        })
        lead3 = self.env["crm.lead"].create({
            "name": "Lead Three (Other Stage)",
            "contact_name": "مرحلة أخرى",
            "phone": "01055443322",
            "country_id": self.egypt.id,
            "stage_id": stage_b.id,
        })

        # 1) Click-to-Chat campaign builds clickable queue for stage_a only
        wiz_ctc = self.env["alomar.wa.crm.stage.wizard"].create({
            "stage_ids": [(6, 0, [stage_a.id])],
            "account_id": self.account_ctc.id,
            "body": "مرحباً {{ object.contact_name }} بخصوص {{ object.name }}",
        })
        self.assertEqual(wiz_ctc.lead_ids, lead1)
        wiz_ctc.action_send_campaign()
        self.assertEqual(wiz_ctc.state, "done")
        self.assertEqual(wiz_ctc.queued_count, 1)
        line = wiz_ctc.result_line_ids[0]
        self.assertEqual(line.rendered_body, "مرحباً سارة بخصوص Lead One")
        url_action = line.action_open_click_to_chat()
        self.assertEqual(url_action["type"], "ir.actions.act_url")
        self.assertEqual(line.status, "sent")

        # 2) Server-side gateway campaign across multiple stages (stage_a + stage_b)
        wiz_gw = self.env["alomar.wa.crm.stage.wizard"].create({
            "stage_ids": [(6, 0, [stage_a.id, stage_b.id])],
            "account_id": self.account_gw.id,
            "only_with_phone": False,
            "body": "متابعة {{ object.name }}",
        })
        self.assertEqual(set(wiz_gw.lead_ids.ids), {lead1.id, lead2.id, lead3.id})
        with patch.object(type(self.account_gw), "_wa_send_gateway", side_effect=["GW-1", "GW-2"]):
            wiz_gw.action_send_campaign()
        self.assertEqual(wiz_gw.sent_count, 2)
        self.assertEqual(wiz_gw.skipped_count, 1)  # lead2 has no phone
        self.assertEqual(wiz_gw.failed_count, 0)

    def test_template_without_model_and_cross_model_rendering(self):
        # User creates a new template without setting model_id and uses CRM expression
        tmpl_no_model = self.env["alomar.wa.template"].create({
            "name": "New User Template No Model",
            "source": "odoo",
            "language": "ar",
            "body_text": "السلام عليكم أستاذ *{{ object.contact_name or object.partner_id.name or object.name }}*،",
        })
        # Works on res.partner (even though res.partner has no contact_name or partner_id)
        self.assertEqual(tmpl_no_model._wa_render_odoo(self.partner), "السلام عليكم أستاذ *أحمد محمد*،")

        # Works on crm.lead
        lead = self.env["crm.lead"].create({
            "name": "طلب طباعة",
            "contact_name": "خالد حسن",
            "phone": "01022334455",
            "country_id": self.egypt.id,
        })
        self.assertEqual(tmpl_no_model._wa_render_odoo(lead), "السلام عليكم أستاذ *خالد حسن*،")

        # Works in Live Inbox via rpc_render_template even for an unknown contact
        conv = self.env["alomar.wa.conversation"].create({
            "account_id": self.account_gw.id,
            "phone": "+201055667788",
            "profile_name": "عميل جديد",
        })
        rendered_inbox = self.env["alomar.wa.conversation"].rpc_render_template(conv.id, tmpl_no_model.id)
        self.assertEqual(rendered_inbox, "السلام عليكم أستاذ *عميل جديد*،")

    def test_multiple_attachments_in_composer_and_crm_stage(self):
        from unittest.mock import patch

        stage = self.env["crm.stage"].create({"name": "Multi File Stage", "sequence": 20})
        lead = self.env["crm.lead"].create({
            "name": "عميل كتالوجات",
            "contact_name": "يوسف",
            "phone": "01077889900",
            "country_id": self.egypt.id,
            "stage_id": stage.id,
        })
        att1 = self.env["ir.attachment"].create({
            "name": "brochure1.pdf", "raw": b"%PDF-1.4 file1", "mimetype": "application/pdf"
        })
        att2 = self.env["ir.attachment"].create({
            "name": "price_list.pdf", "raw": b"%PDF-1.4 file2", "mimetype": "application/pdf"
        })

        # 1) Direct CRM Lead Composer with 2 attachments
        composer = self.env["alomar.wa.composer"].with_context(
            active_model="crm.lead", active_id=lead.id
        ).create({
            "account_id": self.account_gw.id,
            "body": "مرفق الكتالوج وقائمة الأسعار",
            "attachment_ids": [(6, 0, [att1.id, att2.id])],
        })
        with patch.object(type(self.account_gw), "_wa_send_gateway", side_effect=["GW-F1", "GW-F2"]) as mock_send:
            composer.action_send()
            self.assertEqual(mock_send.call_count, 2)
            # First call has caption + att1, second call has empty caption + att2
            self.assertEqual(mock_send.call_args_list[0][0][1], "مرفق الكتالوج وقائمة الأسعار")
            self.assertEqual(mock_send.call_args_list[0][0][2].name, "brochure1.pdf")
            self.assertEqual(mock_send.call_args_list[1][0][1], "")
            self.assertEqual(mock_send.call_args_list[1][0][2].name, "price_list.pdf")

        # 2) CRM Stage Campaign Wizard with 2 attachments
        wiz = self.env["alomar.wa.crm.stage.wizard"].create({
            "stage_ids": [(6, 0, [stage.id])],
            "account_id": self.account_gw.id,
            "body": "أهلاً {{ object.contact_name }}",
            "attachment_ids": [(6, 0, [att1.id, att2.id])],
        })
        with patch.object(type(self.account_gw), "_wa_send_gateway", side_effect=["GW-C1", "GW-C2"]) as mock_send:
            wiz.action_send_campaign()
            self.assertEqual(mock_send.call_count, 2)
            self.assertEqual(wiz.sent_count, 1)
            self.assertEqual(mock_send.call_args_list[0][0][1], "أهلاً يوسف")
            self.assertEqual(mock_send.call_args_list[1][0][2].name, "price_list.pdf")
