// Alomar WhatsApp Gateway (Multi-session Baileys) for Odoo 20
// - Isolated session per Odoo account (32-hex key passed via x-session header)
// - Built-in rate-limiting queue (WA_SEND_DELAY_MS) to reduce ban risk
// - HMAC-SHA256 signed webhook forwarding (x-alomar-wa-signature) to Odoo
import http from 'node:http'
import fs from 'node:fs'
import path from 'node:path'
import crypto from 'node:crypto'
import pino from 'pino'
import QRCode from 'qrcode'
import makeWASocket, {
  useMultiFileAuthState,
  DisconnectReason,
  fetchLatestBaileysVersion,
  Browsers,
  downloadMediaMessage,
} from '@whiskeysockets/baileys'

const PORT = Number(process.env.PORT || 3000)
const SESSIONS_DIR = process.env.SESSIONS_DIR || '/data/sessions'
const API_KEY = process.env.WA_API_KEY || ''
const SEND_DELAY_MS = Number(process.env.WA_SEND_DELAY_MS || 1500)
const INCOMING = (process.env.WA_INCOMING || 'on') !== 'off'
const MAX_MEDIA = Number(process.env.WA_MAX_MEDIA || 16e6)
const KEY_RE = /^[a-f0-9]{32}$/
const STATUS_MAP = { 2: 'sent', 3: 'delivered', 4: 'read', 5: 'read' }
const log = pino({ level: process.env.LOG_LEVEL || 'warn' })

if (API_KEY.length < 16) {
  console.error('WA_API_KEY must be set and at least 16 characters long.')
  process.exit(1)
}

const sessions = new Map()

class Session {
  constructor (key) {
    this.key = key
    this.dir = path.join(SESSIONS_DIR, key)
    this.st = { state: 'starting', qr: null, phone: null, name: null }
    this.sock = null
    this.starting = false
    this.sent = new Map()
    this.chain = Promise.resolve()
    this.outbox = Promise.resolve()
    const wh = readWebhook(this.dir)
    this.webhook = wh.url
    this.webhookDb = wh.db
  }

  async start () {
    if (this.starting) return
    this.starting = true
    try {
      fs.mkdirSync(this.dir, { recursive: true })
      const { state, saveCreds } = await useMultiFileAuthState(this.dir)
      const { version } = await fetchLatestBaileysVersion()
      const sock = makeWASocket({
        version,
        auth: state,
        logger: log,
        browser: Browsers.appropriate('Chrome'),
        markOnlineOnConnect: false,
        syncFullHistory: false,
        emitOwnEvents: false,
        getMessage: async (k) => this.sent.get(k.id),
      })
      this.sock = sock
      sock.ev.on('creds.update', saveCreds)
      sock.ev.on('messages.upsert', ({ messages, type }) => {
        if (this.sock === sock && type === 'notify') this.forwardMessages(messages)
      })
      sock.ev.on('messages.update', (updates) => {
        if (this.sock === sock) this.forwardStatuses(updates)
      })
      sock.ev.on('connection.update', async (u) => {
        if (this.sock !== sock) return
        const { connection, lastDisconnect, qr } = u
        const st = this.st
        if (qr) {
          st.state = 'qr'
          st.qr = await QRCode.toDataURL(qr, { margin: 1, width: 320 })
        }
        if (connection === 'connecting' && st.state !== 'qr') st.state = 'connecting'
        if (connection === 'open') {
          st.state = 'connected'
          st.qr = null
          st.phone = (sock.user?.id || '').split(':')[0].split('@')[0] || null
          st.name = sock.user?.name || null
        }
        if (connection === 'close') {
          const code = lastDisconnect?.error?.output?.statusCode
          st.qr = null
          st.phone = null
          st.name = null
          this.starting = false
          if (code === DisconnectReason.loggedOut) {
            st.state = 'logged_out'
            fs.rmSync(this.dir, { recursive: true, force: true })
          } else {
            st.state = 'connecting'
          }
          setTimeout(() => this.start(), 3000)
        }
      })
    } catch (e) {
      log.error(e)
      this.starting = false
      setTimeout(() => this.start(), 5000)
      return
    }
    this.starting = false
  }

  enqueue (fn) {
    const run = this.chain.then(fn)
    this.chain = run.catch(() => {}).then(() => new Promise((resolve) => setTimeout(resolve, SEND_DELAY_MS)))
    return run
  }

  async send ({ to, text, filename, pdf_base64: pdf, media_base64: media, mimetype }) {
    if (this.st.state !== 'connected' || !this.sock) {
      throw httpErr(409, 'WhatsApp is not connected. Scan the QR code first.')
    }
    const digits = String(to || '').replace(/\D/g, '')
    if (digits.length < 8 || digits.length > 15) throw httpErr(400, 'Invalid phone number.')
    const [res] = (await this.sock.onWhatsApp(`${digits}@s.whatsapp.net`)) || []
    if (!res?.exists) throw httpErr(404, 'This phone number is not registered on WhatsApp.')

    let content = { text: text || '' }
    if (pdf) {
      content = {
        document: Buffer.from(pdf, 'base64'),
        mimetype: 'application/pdf',
        fileName: filename || 'document.pdf',
        caption: text || '',
      }
    } else if (media) {
      const buf = Buffer.from(media, 'base64')
      const mt = String(mimetype || 'application/octet-stream')
      if (mt.startsWith('image/')) content = { image: buf, mimetype: mt, caption: text || '' }
      else if (mt.startsWith('video/')) content = { video: buf, mimetype: mt, caption: text || '' }
      else if (mt.startsWith('audio/')) content = { audio: buf, mimetype: mt }
      else content = { document: buf, mimetype: mt, fileName: filename || 'file', caption: text || '' }
    }

    const msg = await this.sock.sendMessage(res.jid, content)
    this.sent.set(msg.key.id, msg.message)
    if (this.sent.size > 250) this.sent.delete(this.sent.keys().next().value)
    return { id: msg.key.id }
  }

  setWebhook (url, db) {
    if (url && !/^https?:\/\/[^\s]+$/.test(url)) throw httpErr(400, 'Invalid webhook URL.')
    this.webhook = url || null
    this.webhookDb = db || null
    fs.mkdirSync(this.dir, { recursive: true })
    const file = path.join(this.dir, 'webhook.json')
    if (this.webhook) fs.writeFileSync(file, JSON.stringify({ url: this.webhook, db: this.webhookDb }))
    else fs.rmSync(file, { force: true })
    return { ok: true, incoming: INCOMING && !!this.webhook }
  }

  phoneOf (key) {
    for (const jid of [key.remoteJid, key.remoteJidAlt, key.senderPn]) {
      if (jid && jid.endsWith('@s.whatsapp.net')) return jid.split('@')[0].split(':')[0]
    }
    return null
  }

  async forwardMessages (messages) {
    if (!INCOMING || !this.webhook) return
    const items = []
    for (const m of messages || []) {
      const key = m.key || {}
      if (!m.message || this.sent.has(key.id)) continue
      const phone = this.phoneOf(key)
      if (!phone) continue
      const msg = m.message.ephemeralMessage?.message || m.message.viewOnceMessage?.message || m.message
      const item = {
        id: key.id,
        from_me: !!key.fromMe,
        timestamp: Number(m.messageTimestamp || 0),
        name: key.fromMe ? null : (m.pushName || null),
      }
      item[key.fromMe ? 'to' : 'from'] = phone

      const media = msg.imageMessage || msg.videoMessage || msg.audioMessage || msg.documentMessage ||
        msg.stickerMessage || msg.documentWithCaptionMessage?.message?.documentMessage
      if (msg.conversation || msg.extendedTextMessage) {
        item.type = 'text'
        item.text = msg.conversation || msg.extendedTextMessage.text || ''
      } else if (media) {
        item.type = msg.imageMessage || msg.stickerMessage ? 'image'
          : msg.videoMessage ? 'video' : msg.audioMessage ? 'audio' : 'document'
        item.caption = media.caption || ''
        item.filename = media.fileName || null
        item.mimetype = media.mimetype || null
        if (Number(media.fileLength || 0) <= MAX_MEDIA) {
          try {
            const buf = await downloadMediaMessage(m, 'buffer', {}, {
              logger: log,
              reuploadRequest: this.sock.updateMediaMessage,
            })
            item.media_base64 = buf.toString('base64')
          } catch (e) {
            log.warn(e, 'media download skipped')
          }
        }
      } else if (msg.locationMessage) {
        const l = msg.locationMessage
        item.type = 'location'
        item.text = `${l.name || '📍'} https://maps.google.com/?q=${l.degreesLatitude},${l.degreesLongitude}`
      } else if (msg.reactionMessage) {
        item.type = 'text'
        item.text = msg.reactionMessage.text || ''
        if (!item.text) continue
      } else {
        continue
      }
      items.push(item)
    }
    if (items.length) this.post({ session: this.key, messages: items })
  }

  forwardStatuses (updates) {
    if (!INCOMING || !this.webhook) return
    const statuses = []
    for (const u of updates || []) {
      const status = STATUS_MAP[u.update?.status]
      if (u.key?.fromMe && status && this.sent.has(u.key.id)) {
        statuses.push({ id: u.key.id, status })
      }
    }
    if (statuses.length) this.post({ session: this.key, statuses })
  }

  post (payload) {
    const body = JSON.stringify(payload)
    const signature = crypto.createHmac('sha256', API_KEY).update(body).digest('hex')
    const headers = {
      'content-type': 'application/json',
      'x-alomar-wa-signature': signature,
    }
    if (this.webhookDb) headers['X-Odoo-Database'] = this.webhookDb
    this.outbox = this.outbox.then(async () => {
      for (let attempt = 0; attempt < 3; attempt++) {
        try {
          const r = await fetch(this.webhook, { method: 'POST', body, headers })
          if (r.ok || (r.status >= 400 && r.status < 500)) return
        } catch (e) {
          log.warn(e, 'webhook unreachable')
        }
        await new Promise((resolve) => setTimeout(resolve, 2000 * (attempt + 1)))
      }
    })
  }

  async logout () {
    try { await this.sock?.logout() } catch { /* already logged out */ }
  }
}

function readWebhook (dir) {
  try {
    const data = JSON.parse(fs.readFileSync(path.join(dir, 'webhook.json'), 'utf8'))
    return { url: data.url || null, db: data.db || null }
  } catch {
    return { url: null, db: null }
  }
}

function getSession (key) {
  if (!KEY_RE.test(key || '')) throw httpErr(400, 'Invalid session key.')
  let s = sessions.get(key)
  if (!s) { s = new Session(key); sessions.set(key, s); s.start() }
  return s
}

function httpErr (status, message) { const e = new Error(message); e.status = status; return e }

function json (res, status, payload) {
  const s = JSON.stringify(payload)
  res.writeHead(status, { 'content-type': 'application/json', 'content-length': Buffer.byteLength(s) })
  res.end(s)
}

function authorized (req) {
  const given = crypto.createHash('sha256').update(String(req.headers['x-api-key'] || '')).digest()
  const expected = crypto.createHash('sha256').update(API_KEY).digest()
  return crypto.timingSafeEqual(given, expected)
}

function readBody (req) {
  return new Promise((resolve, reject) => {
    const chunks = []
    let size = 0
    req.on('data', (c) => {
      size += c.length
      if (size > 24e6) { reject(httpErr(413, 'Payload too large')); req.destroy() } else chunks.push(c)
    })
    req.on('end', () => {
      try { resolve(chunks.length ? JSON.parse(Buffer.concat(chunks)) : {}) } catch { reject(httpErr(400, 'Invalid JSON')) }
    })
  })
}

// Resume persisted sessions on startup
if (fs.existsSync(SESSIONS_DIR)) {
  for (const name of fs.readdirSync(SESSIONS_DIR)) {
    if (KEY_RE.test(name)) getSession(name)
  }
}

http.createServer(async (req, res) => {
  try {
    if (req.method === 'GET' && req.url === '/health') return json(res, 200, { ok: true })
    if (!authorized(req)) return json(res, 401, { error: 'Unauthorized' })

    const s = getSession(req.headers['x-session'])
    if (req.method === 'GET' && req.url === '/status') return json(res, 200, s.st)
    if (req.method === 'POST' && req.url === '/webhook') {
      const body = await readBody(req)
      return json(res, 200, s.setWebhook(body.url, body.db))
    }
    if (req.method === 'POST' && req.url === '/send') {
      const body = await readBody(req)
      const result = await s.enqueue(() => s.send(body))
      return json(res, 200, result)
    }
    if (req.method === 'POST' && req.url === '/logout') {
      await s.logout()
      return json(res, 200, { ok: true })
    }
    return json(res, 404, { error: 'Not found' })
  } catch (err) {
    return json(res, err.status || 500, { error: err.message || 'Internal error' })
  }
}).listen(PORT, '0.0.0.0', () => {
  console.log(`Alomar WhatsApp Gateway listening on :${PORT}`)
})
