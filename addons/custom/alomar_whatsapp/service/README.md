# Alomar WhatsApp Gateway (QR 24/7)

Lightweight Node.js (Baileys) microservice for linking WhatsApp numbers by QR code without a Meta Business API account.

## Quick Setup with `/opt/alomar/docker-compose.yml`

1. Add a strong `WA_API_KEY` (at least 16 characters) to `/opt/alomar/.env`.
2. Add the service block from `docker-compose.snippet.yml` to `/opt/alomar/docker-compose.yml` (on `internal_net`, no exposed host port) and declare the `wa_sessions:` volume.
3. Run:
   ```bash
   docker compose up -d --build wa_gateway
   ```
4. In Odoo: **WhatsApp → Configuration → WhatsApp Accounts → New**:
   - **Connection Mode:** `QR Code Gateway (Docker 24/7)`
   - **Gateway URL:** `http://alomar-wa-gateway:3000`
   - **Gateway API Key:** same value as `WA_API_KEY`
   - **Odoo Callback URL (Incoming Webhook tab):** `http://web:8069`
5. Save and click **Link with QR Code**, then scan with WhatsApp → Linked Devices.
