// SPDX-License-Identifier: LGPL-3.0-or-later
// Apps > Find more apps: search the open store, any module from any source
// (OCA, apps.odoo.com, GitHub, Pantalytics), for this Odoo's version.
// On an Odoo Pantalytics hosts (`can_install`), Install shows what it takes
// and installs; elsewhere an installable result points to the Pantalytics
// panel.
import { Component, onWillStart, onWillUnmount, useState } from "@odoo/owl";
import { Dialog } from "@web/core/dialog/dialog";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { Layout } from "@web/search/layout";
import { standardActionServiceProps } from "@web/webclient/actions/action_service";

// Wait for a pause in typing, and never ask the platform more than once a
// second (its floor per installation).
export const PAUSE_MS = 400;
export const FLOOR_MS = 1000;
// While the host installs (Odoo restarts meanwhile), ask Odoo for the
// module's state this often, for this long.
export const POLL_MS = 10000;
export const POLL_FOR_MS = 15 * 60 * 1000;

function errorText(error) {
    return error?.data?.message || error?.message || _t("Something went wrong. Try again.");
}

// What installing one module takes, and the Install that does it.
export class StoreInstallDialog extends Component {
    static template = "pan_apps.StoreInstallDialog";
    static components = { Dialog };
    static props = {
        plan: Object,
        onInstalled: Function,
        close: Function,
    };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.state = useState({ understood: false, busy: false, error: "" });
    }

    get blocked() {
        const plan = this.props.plan;
        return plan.blocked || plan.paid || !plan.can_install;
    }

    get canConfirm() {
        return (
            !this.blocked &&
            !this.state.busy &&
            (!this.props.plan.unreviewed || this.state.understood)
        );
    }

    async confirm() {
        if (!this.canConfirm) {
            return;
        }
        this.state.busy = true;
        this.state.error = "";
        let answer;
        try {
            answer = await this.orm.call("pan.apps.link", "store_install", [
                this.props.plan.module,
            ], { unreviewed_ok: this.state.understood });
        } catch (error) {
            Object.assign(this.state, { busy: false, error: errorText(error) });
            return;
        }
        this.props.close();
        if (answer && answer.installing) {
            this.props.onInstalled(this.props.plan.module, answer.message || "");
        } else if (answer && answer.type) {
            await this.action.doAction(answer);
        }
    }
}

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
            canInstall: false,
            // module: "planning" | "installing" | "installed" | "waiting"
            progress: {},
            // module: a sentence under its row
            notes: {},
        });
        this.dialog = useService("dialog");
        this.polls = {};
        this.timer = null;
        this.lastSent = 0;
        this.asked = 0;
        onWillStart(() => this.search());
        this.gone = false;
        onWillUnmount(() => {
            this.gone = true;
            clearTimeout(this.timer);
            Object.values(this.polls).forEach(clearTimeout);
        });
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
            canInstall: Boolean(answer.can_install),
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

    canInstallRow(app) {
        return (
            this.state.canInstall &&
            app.installable &&
            !app.installed &&
            !app.paid &&
            !["planning", "installing"].includes(this.state.progress[app.module])
        );
    }

    async openInstall(app) {
        const module = app.module;
        this.state.progress[module] = "planning";
        delete this.state.notes[module];
        let plan;
        try {
            plan = await this.orm.call("pan.apps.link", "store_plan", [module]);
        } catch (error) {
            delete this.state.progress[module];
            this.state.notes[module] = errorText(error);
            return;
        }
        delete this.state.progress[module];
        if (plan.state === "installed") {
            app.installed = true;
            return;
        }
        this.dialog.add(StoreInstallDialog, {
            plan,
            onInstalled: (name, message) => this.watchInstall(name, message),
        });
    }

    // The host installs and Odoo restarts meanwhile: ask for the module's
    // state until it is installed, shrugging off the calls that fail while
    // Odoo is down.
    watchInstall(module, message) {
        if (this.gone) {
            return;
        }
        this.state.progress[module] = "installing";
        this.state.notes[module] = message;
        const until = Date.now() + POLL_FOR_MS;
        const poll = async () => {
            if (this.gone) {
                return;
            }
            let moduleState = "";
            try {
                moduleState = await this.orm.silent.call("pan.apps.link", "store_module_state", [
                    module,
                ]);
            } catch {
                moduleState = "";
            }
            if (this.gone) {
                return;
            }
            if (moduleState === "installed") {
                delete this.state.progress[module];
                delete this.state.notes[module];
                const row = this.state.results.find((app) => app.module === module);
                if (row) {
                    row.installed = true;
                }
                return;
            }
            if (Date.now() >= until) {
                this.state.progress[module] = "waiting";
                this.state.notes[module] = _t(
                    "Still not installed. Check Apps in a few minutes, press Install to try again, or mail support@pantalytics.com."
                );
                return;
            }
            this.polls[module] = setTimeout(poll, POLL_MS);
        };
        this.polls[module] = setTimeout(poll, POLL_MS);
    }

    openSettings() {
        this.action.doAction("base_setup.action_general_configuration");
    }
}

StoreSearch.displayName = _t("Find more apps");

registry.category("actions").add("pan_apps.store_search", StoreSearch);
