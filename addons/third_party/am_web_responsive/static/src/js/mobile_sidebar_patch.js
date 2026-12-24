/** @odoo-module **/

import { patch } from "@web/core/utils/patch";
import { NavBar } from "@web/webclient/navbar/navbar";

patch(NavBar.prototype, {
    _openAppMenuSidebar() {
        this.state.isAppMenuSidebarOpened = !this.state.isAppMenuSidebarOpened;
    },

    _closeAppMenuSidebar() {
        this.state.isAppMenuSidebarOpened = false;
        this.state.isAllAppsMenuOpened = false;
    },

    onAllAppsBtnClick() {
        this._closeAppMenuSidebar();
        if (typeof this._onClickCustomAction === "function") {
            this._onClickCustomAction();
        }
    },

    async _onMenuClicked(menu) {
        await this.menuService.selectMenu(menu);
        this._closeAppMenuSidebar();
    },
});
