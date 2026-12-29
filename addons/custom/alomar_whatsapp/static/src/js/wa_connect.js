/** @odoo-module **/
import { Component, onWillStart, onWillUnmount, proxy, useProps } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardActionServiceProps } from "@web/webclient/actions/action_plugin";

export class AlomarWaConnect extends Component {
    static template = "alomar_whatsapp.Connect";
    props = useProps({
        ...standardActionServiceProps,
    });

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        const params = (this.props.action && this.props.action.params) || {};
        this.accountId = params.account_id;
        this.state = proxy({
            status: "connecting",
            qr: null,
            phone: null,
            name: null,
            account: "",
            error: null,
            busy: false,
        });
        this.alive = true;

        onWillStart(() => this.refresh());
        this.timer = setInterval(() => this.refresh(), 2500);
        onWillUnmount(() => {
            this.alive = false;
            clearInterval(this.timer);
        });
    }

    async refresh() {
        if (!this.accountId) {
            this.state.status = "no_account";
            return;
        }
        let s;
        try {
            s = await this.orm.silent.call("alomar.wa.account", "wa_status", [[this.accountId]]);
        } catch {
            s = { state: "unreachable" };
        }
        if (this.alive) {
            this.state.status = s.state;
            this.state.qr = s.qr || null;
            this.state.phone = s.phone || null;
            this.state.name = s.name || null;
            this.state.account = s.account || this.state.account;
            this.state.error = s.error || null;
        }
    }

    async logout() {
        this.state.busy = true;
        try {
            await this.orm.call("alomar.wa.account", "wa_logout", [[this.accountId]]);
        } finally {
            this.state.busy = false;
            await this.refresh();
        }
    }

    openAccount() {
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "alomar.wa.account",
            res_id: this.accountId,
            views: [[false, "form"]],
        });
    }

    openInbox() {
        this.action.doAction("alomar_whatsapp.action_wa_inbox_realtime");
    }
}

registry.category("actions").add("alomar_whatsapp.connect", AlomarWaConnect);
