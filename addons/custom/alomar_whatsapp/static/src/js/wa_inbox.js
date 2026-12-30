/** @odoo-module **/
import { Component, onWillStart, onWillUnmount, proxy, signal, useEffect, useProps } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardActionServiceProps } from "@web/webclient/actions/action_plugin";

export class AlomarWaInbox extends Component {
    static template = "alomar_whatsapp.Inbox";
    props = useProps({
        ...standardActionServiceProps,
    });
    messagesRef = signal.ref();
    fileInputRef = signal.ref();

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        this.busService = useService("bus_service");

        this.state = proxy({
            loading: true,
            sending: false,
            currentUid: null,
            isManager: false,
            accounts: [],
            users: [],
            templates: [],
            conversations: [],
            filterKey: "active",
            accountFilter: "",
            search: "",
            selectedId: null,
            selectedConv: null,
            messages: [],
            replyBody: "",
            replyTemplateId: "",
            replyTemplateParams: "",
            pendingFile: null,
        });

        this._searchTimer = null;
        this._onBusEvent = this._handleBusEvent.bind(this);

        onWillStart(async () => {
            await this.bootstrap();
            this._unsubscribe = this.busService.subscribe("alomar_whatsapp/event", this._onBusEvent);
        });

        onWillUnmount(() => {
            if (this._unsubscribe) {
                this._unsubscribe();
            }
            if (this._searchTimer) {
                clearTimeout(this._searchTimer);
            }
        });

        useEffect(() => {
            void this.state.messages.length;
            void this.state.selectedId;
            this._scrollToBottom();
        });
    }

    async bootstrap() {
        this.state.loading = true;
        try {
            const data = await this.orm.call("alomar.wa.conversation", "rpc_get_inbox_bootstrap", []);
            this.state.currentUid = data.current_uid;
            this.state.isManager = data.is_manager;
            this.state.accounts = data.accounts || [];
            this.state.users = data.users || [];
            this.state.templates = data.templates || [];
            this.state.conversations = data.conversations || [];
            if (this.state.conversations.length && !this.state.selectedId) {
                await this.selectConversation(this.state.conversations[0].id);
            }
        } finally {
            this.state.loading = false;
        }
    }

    async refreshConversations() {
        const list = await this.orm.call("alomar.wa.conversation", "rpc_get_conversations", [
            this.state.filterKey,
            this.state.search,
            this.state.accountFilter ? Number(this.state.accountFilter) : false,
            80,
        ]);
        this.state.conversations = list || [];
    }

    async setFilter(key) {
        this.state.filterKey = key;
        await this.refreshConversations();
    }

    async onAccountFilterChange(ev) {
        this.state.accountFilter = ev.target.value;
        await this.refreshConversations();
    }

    onSearchInput(ev) {
        this.state.search = ev.target.value;
        if (this._searchTimer) clearTimeout(this._searchTimer);
        this._searchTimer = setTimeout(() => this.refreshConversations(), 250);
    }

    async selectConversation(convId) {
        this.state.selectedId = convId;
        this.state.replyBody = "";
        this.state.replyTemplateId = "";
        this.state.replyTemplateParams = "";
        this.state.pendingFile = null;
        const data = await this.orm.call("alomar.wa.conversation", "rpc_get_messages", [convId, 150]);
        this.state.selectedConv = data.conversation || null;
        this.state.messages = data.messages || [];
        if (this.state.selectedConv && this.state.selectedConv.unread_count > 0) {
            await this.orm.silent.call("alomar.wa.conversation", "rpc_mark_read", [convId]);
            this.state.selectedConv.unread_count = 0;
            const item = this.state.conversations.find((c) => c.id === convId);
            if (item) item.unread_count = 0;
        }
    }

    _handleBusEvent(payload) {
        if (!payload || !payload.conversation_id) return;
        const conv = payload.conversation;
        if (conv) {
            const idx = this.state.conversations.findIndex((c) => c.id === conv.id);
            if (idx >= 0) {
                this.state.conversations.splice(idx, 1);
            }
            const show =
                (this.state.filterKey === "closed" && conv.state === "closed") ||
                (this.state.filterKey !== "closed" && conv.state !== "closed");
            if (show) {
                this.state.conversations.unshift(conv);
            }
            if (this.state.selectedId === conv.id) {
                this.state.selectedConv = conv;
            }
        }
        const msg = payload.message;
        if (msg && this.state.selectedId === payload.conversation_id) {
            const existingIdx = this.state.messages.findIndex((m) => m.id === msg.id);
            if (existingIdx >= 0) {
                this.state.messages[existingIdx] = msg;
            } else {
                this.state.messages.push(msg);
            }
            if (msg.direction === "in") {
                this.orm.silent.call("alomar.wa.conversation", "rpc_mark_read", [payload.conversation_id]);
            }
        }
    }

    get availableTemplates() {
        if (!this.state.selectedConv) return [];
        const accId = this.state.selectedConv.account_id;
        return this.state.templates.filter((t) => !t.account_id || t.account_id === accId);
    }

    get selectedTemplate() {
        if (!this.state.replyTemplateId) return null;
        return this.state.templates.find((t) => t.id === Number(this.state.replyTemplateId)) || null;
    }

    async onTemplateChange(ev) {
        this.state.replyTemplateId = ev.target.value;
        const tmpl = this.selectedTemplate;
        if (!tmpl) return;
        if (tmpl.source === "odoo" && this.state.selectedConv) {
            try {
                const rendered = await this.orm.silent.call("alomar.wa.conversation", "rpc_render_template", [
                    this.state.selectedConv.id,
                    tmpl.id,
                ]);
                this.state.replyBody = rendered || tmpl.body_text || "";
                return;
            } catch {
                // fallback below
            }
        }
        this.state.replyBody = tmpl.body_text || "";
    }

    triggerFileUpload() {
        const el = this.fileInputRef();
        if (el) {
            el.click();
        }
    }

    onFileSelected(ev) {
        const file = ev.target.files && ev.target.files[0];
        if (!file) return;
        if (file.size > 16 * 1024 * 1024) {
            this.notification.add(_t("File exceeds the 16 MB WhatsApp limit."), { type: "danger" });
            return;
        }
        const reader = new FileReader();
        reader.onload = () => {
            const result = String(reader.result || "");
            const base64 = result.includes(",") ? result.split(",")[1] : result;
            this.state.pendingFile = {
                name: file.name,
                mimetype: file.type || "application/octet-stream",
                base64,
            };
        };
        reader.readAsDataURL(file);
        ev.target.value = "";
    }

    clearPendingFile() {
        this.state.pendingFile = null;
    }

    onReplyKeydown(ev) {
        if (ev.key === "Enter" && !ev.shiftKey) {
            ev.preventDefault();
            this.sendReply();
        }
    }

    async sendReply() {
        if (!this.state.selectedConv || this.state.sending) return;
        const body = (this.state.replyBody || "").trim();
        const file = this.state.pendingFile;
        const tmplId = this.state.replyTemplateId ? Number(this.state.replyTemplateId) : false;
        if (!body && !file && !tmplId) return;

        this.state.sending = true;
        try {
            const res = await this.orm.call("alomar.wa.conversation", "rpc_send_reply", [
                this.state.selectedConv.id,
                body,
                file ? file.name : false,
                file ? file.base64 : false,
                file ? file.mimetype : false,
                tmplId,
                this.state.replyTemplateParams || "",
            ]);
            this.state.replyBody = "";
            this.state.replyTemplateId = "";
            this.state.replyTemplateParams = "";
            this.state.pendingFile = null;
            if (res.message) {
                const idx = this.state.messages.findIndex((m) => m.id === res.message.id);
                if (idx >= 0) this.state.messages[idx] = res.message;
                else this.state.messages.push(res.message);
            }
            if (res.conversation) {
                this.state.selectedConv = res.conversation;
            }
            if (res.click_to_chat_url) {
                window.open(res.click_to_chat_url, "_blank", "noopener,noreferrer");
            }
        } catch (err) {
            this.notification.add(err.data?.message || err.message || _t("Could not send message."), { type: "danger" });
        } finally {
            this.state.sending = false;
        }
    }

    async updateConv(action, value = false) {
        if (!this.state.selectedConv) return;
        const updated = await this.orm.call("alomar.wa.conversation", "rpc_update_conversation", [
            this.state.selectedConv.id,
            action,
            value,
        ]);
        if (updated) {
            this.state.selectedConv = updated;
            await this.refreshConversations();
        }
    }

    onAssignChange(ev) {
        this.updateConv("assign", ev.target.value ? Number(ev.target.value) : false);
    }

    openNewComposer() {
        this.action.doAction("alomar_whatsapp.action_wa_composer");
    }

    openPartner() {
        if (!this.state.selectedConv?.partner_id) return;
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "res.partner",
            res_id: this.state.selectedConv.partner_id,
            views: [[false, "form"]],
        });
    }

    openLastDocument() {
        const conv = this.state.selectedConv;
        if (!conv?.last_res_model || !conv?.last_res_id) return;
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: conv.last_res_model,
            res_id: conv.last_res_id,
            views: [[false, "form"]],
        });
    }

    initials(name) {
        const clean = (name || "?").trim();
        return clean.slice(0, 2).toUpperCase();
    }

    _scrollToBottom() {
        const el = this.messagesRef();
        if (el) {
            el.scrollTop = el.scrollHeight;
        }
    }
}

registry.category("actions").add("alomar_whatsapp.inbox", AlomarWaInbox);
