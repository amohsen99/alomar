# -*- coding: utf-8 -*-
import json
import logging

from odoo import SUPERUSER_ID, http
from odoo.http import request

_logger = logging.getLogger(__name__)


class AlomarWhatsappWebhook(http.Controller):
    """Receives incoming WhatsApp messages & delivery statuses from Meta Cloud API or the Baileys Docker Gateway."""

    @http.route(
        "/alomar/whatsapp/webhook/<string:token>",
        type="http",
        auth="none",
        methods=["GET", "POST"],
        csrf=False,
        save_session=False,
        readonly=False,
    )
    def alomar_whatsapp_webhook(self, token, **kwargs):
        if not request.db:
            return request.make_response("no database", status=404)
        request.update_env(user=SUPERUSER_ID)
        Account = request.env["alomar.wa.account"].sudo()
        account = Account.search([("webhook_token", "=", token)], limit=1) if len(token or "") >= 16 else Account
        if not account:
            return request.make_response("unknown", status=404)

        http_req = request.httprequest
        if http_req.method == "GET":
            args = http_req.args
            challenge = account._wa_verify_challenge(
                args.get("hub.mode"), args.get("hub.verify_token"), args.get("hub.challenge")
            )
            if challenge is None:
                return request.make_response("forbidden", status=403)
            return request.make_response(challenge, headers=[("Content-Type", "text/plain")])

        raw = http_req.get_data()
        if not account._wa_check_signature(raw, http_req.headers):
            _logger.warning("Alomar WA webhook rejected (bad signature) for account %s", account.id)
            return request.make_response("bad signature", status=403)

        try:
            payload = json.loads(raw or b"{}")
        except ValueError:
            return request.make_response("bad json", status=400)

        try:
            with request.env.cr.savepoint():
                account._wa_process(payload)
        except Exception:
            # Always return 200 to Meta so it doesn't retry endlessly; error is in server logs.
            _logger.exception("Alomar WA webhook processing error for account %s", account.id)
        return request.make_response("ok", headers=[("Content-Type", "text/plain")])
