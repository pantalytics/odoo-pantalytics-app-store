// SPDX-License-Identifier: LGPL-3.0-or-later
// Apps > Find more apps: search the open store, any module from any source
// (OCA, apps.odoo.com, GitHub, Pantalytics), for this Odoo's version.
// Installing is not done here yet: an installable result points to the
// Pantalytics panel.
import { Component, onWillStart, onWillUnmount, useState } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { Layout } from "@web/search/layout";
import { standardActionServiceProps } from "@web/webclient/actions/action_service";

// Wait for a pause in typing, and never ask the platform more than once a
// second (its floor per installation).
export const PAUSE_MS = 400;
export const FLOOR_MS = 1000;

export class StoreSearch extends Component {
    static template = "pan_apps.StoreSearch";
    static components = { Layout };
    static props = { ...standardActionServiceProps };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.state = useState({
            query: "",
            results: [],
            message: "",
            connect: false,
            loading: false,
            searched: false,
            panelUrl: "",
        });
        this.timer = null;
        this.lastSent = 0;
        this.asked = 0;
        onWillStart(() => this.search());
        onWillUnmount(() => clearTimeout(this.timer));
    }

    get display() {
        return { controlPanel: {} };
    }

    onInput(ev) {
        this.state.query = ev.target.value;
        this.schedule();
    }

    onKeydown(ev) {
        if (ev.key === "Enter") {
            this.schedule(0);
        }
    }

    schedule(pause = PAUSE_MS) {
        clearTimeout(this.timer);
        const floor = this.lastSent + FLOOR_MS - Date.now();
        this.timer = setTimeout(() => this.search(), Math.max(pause, floor, 0));
    }

    async search() {
        const asked = ++this.asked;
        this.lastSent = Date.now();
        this.state.loading = true;
        const answer = await this.orm.call("pan.apps.link", "search_store", [
            this.state.query,
        ]);
        if (asked !== this.asked) {
            return; // a newer search is under way
        }
        Object.assign(this.state, {
            results: answer.results || [],
            message: answer.message || "",
            connect: Boolean(answer.connect),
            panelUrl: answer.panel_url || "",
            loading: false,
            searched: true,
        });
    }

    labelClass(label) {
        return (
            {
                Pantalytics: "text-bg-primary",
                Reviewed: "text-bg-success",
                OCA: "text-bg-info",
            }[label] || "text-bg-warning"
        );
    }

    openSettings() {
        this.action.doAction("base_setup.action_general_configuration");
    }
}

StoreSearch.displayName = _t("Find more apps");

registry.category("actions").add("pan_apps.store_search", StoreSearch);
