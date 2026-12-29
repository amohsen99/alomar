/** @odoo-module **/
import { Component, onWillStart, onWillUnmount, proxy } from "@odoo/owl";
import { Dropdown } from "@web/core/dropdown/dropdown";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

export class AlomarWaSystray extends Component {
    static template = "alomar_whatsapp.Systray";
    static components = { Dropdown };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.busService = useService("bus_service");
        this.state = proxy({
            enabled: false,
            unreadCount: 0,
            accounts: [],
        });

        this._onBusEvent = () => this.refresh();

        onWillStart(async () => {
            await this.refresh();
            this._unsubscribe = this.busService.subscribe("alomar_whatsapp/event", this._onBusEvent);
        });

        onWillUnmount(() => {
            if (this._unsubscribe) {
                this._unsubscribe();
            }
        });
    }

    async refresh() {
        try {
            const res = await this.orm.silent.call("alomar.wa.conversation", "rpc_systray_summary", []);
            this.state.enabled = Boolean(res?.enabled);
            this.state.unreadCount = res?.unread_count || 0;
            this.state.accounts = res?.accounts || [];
        } catch {
            this.state.enabled = false;
        }
    }

    openInbox() {
        this.action.doAction("alomar_whatsapp.action_wa_inbox_realtime");
    }

    openComposer() {
        this.action.doAction("alomar_whatsapp.action_wa_composer");
    }

    openAccounts() {
        this.action.doAction("alomar_whatsapp.action_wa_account");
    }
}

registry.category("systray").add("alomar_wa_systray", { Component: AlomarWaSystray }, { sequence: 24 });
