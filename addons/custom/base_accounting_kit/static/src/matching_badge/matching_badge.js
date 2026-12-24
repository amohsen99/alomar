import { Component, useProps } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardFieldProps } from "@web/views/fields/standard_field_props";

const COLOR_COUNT = 8;

export class MatchingBadgeField extends Component {
    static template = "base_accounting_kit.MatchingBadgeField";
    props = useProps({
        ...standardFieldProps,
    });

    setup() {
        this.action = useService("action");
    }

    get value() {
        const val = this.props.record.data[this.props.name];
        return val ? String(val).trim() : "";
    }

    get isPartial() {
        return this.value.startsWith("P");
    }

    get colorIndex() {
        if (!this.value) {
            return 0;
        }
        const digits = this.value.replace(/\D/g, "");
        if (digits) {
            const num = parseInt(digits, 10);
            if (!Number.isNaN(num)) {
                return Math.abs(num) % COLOR_COUNT;
            }
        }
        let hash = 0;
        for (let i = 0; i < this.value.length; i++) {
            hash = (hash * 31 + this.value.charCodeAt(i)) >>> 0;
        }
        return hash % COLOR_COUNT;
    }

    get badgeClasses() {
        return [
            "o_kit_matching_pill",
            `o_kit_match_color_${this.colorIndex}`,
            this.isPartial ? "o_kit_match_partial" : "",
        ]
            .filter(Boolean)
            .join(" ");
    }

    async onClickBadge(ev) {
        ev.stopPropagation();
        ev.preventDefault();
        if (!this.value) {
            return;
        }
        await this.action.doAction({
            type: "ir.actions.act_window",
            name: _t("Matched Journal Items (%s)", this.value),
            res_model: "account.move.line",
            views: [
                [false, "list"],
                [false, "form"],
            ],
            domain: [["matching_number", "=", this.value]],
            context: {
                create: false,
            },
            target: "current",
        });
    }
}

export const matchingBadgeField = {
    component: MatchingBadgeField,
    displayName: _t("Matching Badge"),
    supportedTypes: ["char"],
};

registry.category("fields").add("matching_badge", matchingBadgeField);
