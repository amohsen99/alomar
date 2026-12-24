/** @odoo-module **/

import { onWillStart, signal } from "@odoo/owl";
import { patch } from "@web/core/utils/patch";
import { useBus, useService } from "@web/core/utils/hooks";
import { useSortable } from "@web/core/utils/sortable_owl";
import { registry } from "@web/core/registry";
import { NavBar } from "@web/webclient/navbar/navbar";

function sortApps(apps, savedOrder) {
    if (!savedOrder || !savedOrder.length || !Array.isArray(apps)) {
        return apps;
    }
    const rank = new Map(savedOrder.map((menuId, index) => [menuId, index]));
    const ordered = apps
        .filter((app) => rank.has(app.id))
        .sort((a, b) => rank.get(a.id) - rank.get(b.id));
    const untouched = apps.filter((app) => !rank.has(app.id));
    return [...ordered, ...untouched];
}

patch(NavBar.prototype, {
    setup() {
        super.setup(...arguments);
        this.orm = useService("orm");
        this.savedAppOrder = [];
        this.state.isDashboardView = false;
        this.state.isMobileSubmenuOpen = false;
        this.state.activeMobileSection = null;

        useBus(this.env.bus, "AM_APPS_MENU:ORDER_CHANGED", (ev) => {
            this.savedAppOrder = ev.detail || [];
        });

        useBus(this.env.bus, "APP_MENU:TOGGLE_SIDEBAR", () => {
            this._openAppMenuSidebar();
        });

        onWillStart(async () => {
            this.savedAppOrder = await this.orm.call(
                "res.users",
                "get_responsive_app_order",
                []
            );
        });
    },

    toggleMobileSubmenu(section = null) {
        if (this.state.isMobileSubmenuOpen && this.state.activeMobileSection === section) {
            this.closeMobileSubmenu();
        } else {
            this.state.activeMobileSection = section;
            this.state.isMobileSubmenuOpen = true;
        }
    },

    openMobileAllSections() {
        this.state.activeMobileSection = null;
        this.state.isMobileSubmenuOpen = true;
    },

    closeMobileSubmenu() {
        this.state.isMobileSubmenuOpen = false;
        this.state.activeMobileSection = null;
    },

    get displayedMobileSections() {
        if (this.state.activeMobileSection) {
            return [this.state.activeMobileSection];
        }
        return this.currentAppSections;
    },

    onMobileSubmenuItemClick(menu) {
        this.onNavBarDropdownItemSelection(menu);
        this.closeMobileSubmenu();
    },

    _onClickCustomAction() {
        this.state.isDashboardView = true;
        super._onClickCustomAction(...arguments);
    },

    _onRouteChange() {
        this.state.isDashboardView = false;
        super._onRouteChange(...arguments);
    },

    onEnterpriseBackToApp() {
        this.state.isDashboardView = false;
        if (this.currentApp && this.currentApp.id) {
            this.menuService.selectMenu(this.currentApp.id);
        } else {
            window.history.back();
        }
    },

    sortAppsByUserOrder(apps) {
        return sortApps(apps, this.savedAppOrder);
    },
});

const WebResponsive = registry.category("actions").get("web_responsive");
if (WebResponsive) {
    patch(WebResponsive.prototype, {
        setup() {
            super.setup(...arguments);
            this.orm = useService("orm");
            this.appsMenuList = signal.ref();
            this.savedAppOrder = [];

            useBus(this.env.bus, "AM_APPS_MENU:ORDER_CHANGED", (ev) => {
                this.savedAppOrder = ev.detail || [];
                this.state.menus = sortApps(this.menuService.getApps(), this.savedAppOrder);
            });

            onWillStart(async () => {
                this.savedAppOrder = await this.orm.call(
                    "res.users",
                    "get_responsive_app_order",
                    []
                );
                this.state.menus = sortApps(this.menuService.getApps(), this.savedAppOrder);
            });

            useSortable({
                ref: this.appsMenuList,
                elements: ".o_app",
                delay: 300,
                touchDelay: 300,
                cursor: "move",
                placeholderClasses: ["o-app-menu-item-placeholder"],
                onDrop: (params) => this._onAppDrop(params),
            });
        },

        async _onAppDrop({ element, previous, next }) {
            const listEl = this.appsMenuList();
            if (!listEl) {
                return;
            }
            const appIds = [...listEl.querySelectorAll(".o_app:not(.o-app-menu-item-placeholder)")]
                .map((el) => Number(el.dataset.appId))
                .filter((appId) => appId);

            const draggedId = Number(element.dataset.appId);
            const from = appIds.indexOf(draggedId);
            if (from === -1) {
                return;
            }

            appIds.splice(from, 1);

            let to = appIds.length;
            if (previous && previous.dataset.appId) {
                const at = appIds.indexOf(Number(previous.dataset.appId));
                to = at === -1 ? appIds.length : at + 1;
            } else if (next && next.dataset.appId) {
                const at = appIds.indexOf(Number(next.dataset.appId));
                to = at === -1 ? 0 : at;
            } else if (!previous) {
                to = 0;
            }

            appIds.splice(to, 0, draggedId);

            await this.orm.call("res.users", "set_responsive_app_order", [appIds]);
            this.env.bus.trigger("AM_APPS_MENU:ORDER_CHANGED", appIds);
        },
    });
}
