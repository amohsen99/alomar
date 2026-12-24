/** @odoo-module **/

import { Component, proxy, xml } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { session } from "@web/session";
import { useService } from "@web/core/utils/hooks";
import { user } from "@web/core/user";
import { cookie } from "@web/core/browser/cookie";

function resolveActiveTheme() {
    const configured = session.am_apps_menu?.theme || "enterprise_dark";
    const scheme = cookie.get("color_scheme");
    if (scheme === "dark" && configured !== "community") {
        return "enterprise_dark";
    }
    if (scheme === "light" && configured === "enterprise_dark") {
        return "enterprise";
    }
    return configured;
}

function applyThemeAttributes(theme) {
    document.documentElement.setAttribute("data-am-apps-theme", theme);
    if (document.body) {
        document.body.setAttribute("data-am-apps-theme", theme);
    }
}

export const amThemeService = {
    start() {
        applyThemeAttributes(resolveActiveTheme());
    },
};

export class AmDarkModeToggle extends Component {
    setup() {
        const currentTheme = resolveActiveTheme();
        this.state = proxy({ isDark: currentTheme === "enterprise_dark" });
        this.orm = useService("orm");
    }

    async toggleScheme() {
        const nextIsDark = !this.state.isDark;
        const nextScheme = nextIsDark ? "dark" : "light";
        const nextTheme = nextIsDark ? "enterprise_dark" : "enterprise";

        // Apply instantly without requiring a full page reload
        this.state.isDark = nextIsDark;
        cookie.set("color_scheme", nextScheme);
        applyThemeAttributes(nextTheme);
        if (session.am_apps_menu) {
            session.am_apps_menu.theme = nextTheme;
        }

        try {
            await this.orm.call("res.users", "set_am_apps_menu_theme", [nextTheme]);
        } catch {
            // Keep instant local toggle even if RPC fails
        }
    }
}

AmDarkModeToggle.template = xml`
    <div class="o_nav_entry d-flex align-items-center">
        <button
            role="button"
            type="button"
            t-att-title="this.state.isDark ? 'Switch to Light Mode' : 'Switch to Dark Mode'"
            class="btn btn-link text-reset border-0 px-2 py-1 d-inline-flex align-items-center o_am_systray_btn"
            t-on-click.stop.prevent="() => this.toggleScheme()">
            <svg t-if="this.state.isDark" width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="#facc15" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <circle cx="12" cy="12" r="5"/>
                <line x1="12" y1="1" x2="12" y2="3"/>
                <line x1="12" y1="21" x2="12" y2="23"/>
                <line x1="4.22" y1="4.22" x2="5.64" y2="5.64"/>
                <line x1="18.36" y1="18.36" x2="19.78" y2="19.78"/>
                <line x1="1" y1="12" x2="3" y2="12"/>
                <line x1="21" y1="12" x2="23" y2="12"/>
                <line x1="4.22" y1="19.78" x2="5.64" y2="18.36"/>
                <line x1="18.36" y1="5.64" x2="19.78" y2="4.22"/>
            </svg>
            <svg t-else="" width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/>
            </svg>
        </button>
    </div>
`;

export class AmAppsMenuPreferences extends Component {
    setup() {
        this.action = useService("action");
        this.orm = useService("orm");
    }

    async onClickPreferences() {
        const onClose = async () => {
            cookie.delete("color_scheme");
            try {
                const [record] = await this.orm.read(
                    "res.users",
                    [user.userId],
                    ["apps_menu_theme"]
                );
                if (record && record.apps_menu_theme) {
                    if (session.am_apps_menu) {
                        session.am_apps_menu.theme = record.apps_menu_theme;
                    }
                    applyThemeAttributes(record.apps_menu_theme);
                    return;
                }
            } catch {
                // Fallback to reload
            }
            window.location.reload();
        };
        const action = await this.action.loadAction(
            "am_web_responsive.res_users_view_form_am_theme_preferences_action"
        );
        await this.action.doAction(
            { ...action, res_id: user.userId },
            { onClose }
        );
    }
}

AmAppsMenuPreferences.template = xml`
    <div class="o_nav_entry d-flex align-items-center">
        <button
            role="button"
            type="button"
            title="Apps Menu Theme &amp; Preferences"
            class="btn btn-link text-reset border-0 px-2 py-1 d-inline-flex align-items-center o_am_systray_btn"
            t-on-click.stop.prevent="() => this.onClickPreferences()">
            <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                <circle cx="13.5" cy="6.5" r=".5" fill="currentColor"/>
                <circle cx="17.5" cy="10.5" r=".5" fill="currentColor"/>
                <circle cx="8.5" cy="7.5" r=".5" fill="currentColor"/>
                <circle cx="6.5" cy="12.5" r=".5" fill="currentColor"/>
                <path d="M12 2C6.5 2 2 6.5 2 12s4.5 10 10 10c.926 0 1.648-.746 1.648-1.688 0-.437-.18-.835-.437-1.125-.29-.289-.438-.652-.438-1.125a1.64 1.64 0 0 1 1.668-1.668h1.996c3.051 0 5.555-2.503 5.555-5.554C21.965 6.012 17.461 2 12 2z"/>
            </svg>
        </button>
    </div>
`;

registry.category("services").add("am_theme_service", amThemeService);
registry.category("systray").add("AmDarkModeToggle", { Component: AmDarkModeToggle }, { sequence: 99 });
registry.category("systray").add("AmAppsMenuPreferences", { Component: AmAppsMenuPreferences }, { sequence: 100 });
