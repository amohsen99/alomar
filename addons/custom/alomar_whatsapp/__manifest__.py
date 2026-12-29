# -*- coding: utf-8 -*-
{
    "name": "Alomar WhatsApp Hub",
    "version": "20.0.1.0.0",
    "category": "Marketing",
    "summary": "Unified WhatsApp Hub for Odoo 20: Real-Time Inbox, Hybrid Connection (Click-to-Chat, QR Gateway 24/7, Meta Cloud API), Dynamic Templates & PDF, Chatter Sync, Full Arabic Support",
    "description": """
Alomar WhatsApp Hub
===================
A unified, Odoo 20-native WhatsApp communication suite inspired by the best features of modern Odoo WhatsApp connectors:

- **Hybrid Connection per Number:**
  - Click-to-Chat (WhatsApp Web URL) — instant, zero setup, proper UTF-8 encoding.
  - QR Code Gateway (included Node.js Baileys Docker service) — 24/7 server-side send & receive with media and PDFs.
  - Meta Official Cloud API & Coexistence — official WhatsApp Business Platform with 24h window and approved templates.
- **Real-Time 2-Pane WhatsApp Inbox (OWL + Bus):**
  - Instant message updates via Odoo Bus (no page refresh needed).
  - Staff assignment, unread counters, search, status workflow (To Answer / Answered / Closed).
  - Automatic STOP / START opt-out handling (Arabic & English: توقف / إلغاء / ابدأ / STOP / START).
- **Dynamic Odoo Templates + Meta Templates:**
  - Inline Jinja expressions (e.g. ``{{ object.partner_id.name }}``), automatic QWeb PDF report attachment, live WhatsApp-style preview, and one-click Action menu binding.
- **Seamless Document & Chatter Integration:**
  - Top-bar Systray quick icon with live unread badge.
  - Direct WhatsApp button on Contacts, Action menu on Invoices/Orders/Documents, multi-document merge for the same customer, and Portal Share link option.
  - Server Action (``Send WhatsApp``) for Odoo Automation Rules & Scheduled Actions.
- **Full Arabic & RTL Support:**
  - Complete Arabic translation, RTL message bubbles, automatic Arabic-Indic numeral normalization (٠١٢٣٤٥٦٧٨٩), and ready-made Arabic templates.
    """,
    "author": "Alomar",
    "license": "LGPL-3",
    "depends": ["mail", "bus", "contacts", "crm"],
    "data": [
        "security/alomar_whatsapp_security.xml",
        "security/ir.access.csv",
        "data/ir_cron.xml",
        "data/default_templates.xml",
        "wizard/wa_composer_views.xml",
        "wizard/wa_crm_stage_wizard_views.xml",
        "views/wa_account_views.xml",
        "views/wa_conversation_views.xml",
        "views/wa_message_views.xml",
        "views/wa_template_views.xml",
        "views/res_partner_views.xml",
        "views/crm_views.xml",
        "views/res_config_settings_views.xml",
        "views/ir_actions_server_views.xml",
        "views/menus.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "alomar_whatsapp/static/src/css/wa_inbox.scss",
            "alomar_whatsapp/static/src/js/wa_inbox.js",
            "alomar_whatsapp/static/src/js/wa_connect.js",
            "alomar_whatsapp/static/src/js/wa_systray.js",
            "alomar_whatsapp/static/src/xml/wa_inbox.xml",
            "alomar_whatsapp/static/src/xml/wa_connect.xml",
            "alomar_whatsapp/static/src/xml/wa_systray.xml",
        ],
    },
    "post_init_hook": "post_init_hook",
    "uninstall_hook": "uninstall_hook",
    "installable": True,
    "application": True,
    "auto_install": False,
}
