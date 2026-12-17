// SPDX-License-Identifier: LGPL-3.0-or-later
// Apps > Find More Apps: search the open store, any module from any source
// (Pantalytics, the apps we reviewed, the workspace's own repositories), for this Odoo's version.
// On an Odoo Pantalytics hosts (`can_install`), Install shows what it takes
// and installs; elsewhere an installable result points to the Pantalytics
// panel.
// Odoo 20 runs Owl 3: props come from `useProps`, `proxy` and `signal.ref`
// stand where Owl 2 had useState and useRef, and the templates say `this.`. Icons are `oi` with
// `data-icon`: FontAwesome is not in its backend.
import {
    Component,
    onMounted,
    onWillStart,
    onWillUnmount,
    proxy,
    signal,
    t,
    usePlugin,
    useProps,
} from "@odoo/owl";
import { QUERY_KEY } from "@pan_apps/apps_kanban/installing_poll";
import { browser } from "@web/core/browser/browser";
import { DebugModePlugin } from "@web/core/debug_mode_plugin";
import { Dialog, dialogProps } from "@web/core/dialog/dialog";
import { _t } from "@web/core/l10n/translation";
import { ConnectionLostError } from "@web/core/network/rpc";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { Layout } from "@web/search/layout";
import { standardActionServiceProps } from "@web/webclient/actions/action_plugin";

// Wait for a pause in typing, and never ask the platform more than once a
// second (its floor per installation).
export const PAUSE_MS = 400;
export const FLOOR_MS = 1000;
// While the host installs (Odoo restarts meanwhile), ask Odoo for the
// module's state this often, for this long. Odoo asks Pantalytics how the
// install goes at most every 30 s of these (STATUS_EVERY).
export const POLL_MS = 10000;
// As long as the server keeps the install as under way (PENDING_MINUTES).
export const POLL_FOR_MS = 20 * 60 * 1000;
// When the answer to Install never came (the connection to Odoo was cut),
// how long Odoo may still be asking Pantalytics before the poll trusts that
// no install is under way (the server's STORE_INSTALL_TIMEOUT, and some).
export const UNSURE_MS = 2 * 60 * 1000;
// The name of the app this Odoo just installed itself, across the reload
// that follows, for the screen to say so once it is back.
export const INSTALLED_KEY = "pan_apps.store_installed";
// This screen's own address (apps_menu.xml, `path`), for the way back from
// the approval page.
export const STORE_SEARCH_PATH = "/odoo/find-apps";

function errorText(error) {
    return error?.data?.message || error?.message || _t("Something went wrong. Try again.");
}

// Odoo's dialog, which cannot be closed while `locked`: no X, no Esc, while
// the install request is out.
export class LockableDialog extends Dialog {
    static propsSchema = { ...dialogProps, locked: t.boolean().optional() };

    async dismiss() {
        if (this.props.locked) {
            return;
        }
        return super.dismiss();
    }
}

// What installing one module takes, and the Install that does it.
export class StoreInstallDialog extends Component {
    static template = "pan_apps.StoreInstallDialog";
    static components = { Dialog: LockableDialog };
    props = useProps({
        plan: t.object(),
        // The name the row showed: the plan may carry only the module's
        // technical name.
        appName: t.string().optional(),
        // Can this Odoo install from this screen at all (the search's word).
        canInstall: t.boolean(),
        // A sentence to show first: why the plan is shown again.
        notice: t.string().optional(),
        onInstalled: t.function(),
        onReplan: t.function(),
        close: t.function(),
    });
    // Repositories and technical names only in developer mode.
    debugMode = usePlugin(DebugModePlugin);

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.state = proxy({ understood: false, busy: false, error: "", needsTick: false });
        this.primaryRef = signal.ref();
        this.cancelRef = signal.ref();
        this.understoodRef = signal.ref();
        onMounted(() => {
            // Start on the action, not on the first repository link.
            const first = this.showUnderstood
                ? this.understoodRef()
                : this.primaryRef() || this.cancelRef();
            first?.focus();
        });
    }

    get name() {
        return this.props.appName || this.props.plan.result?.name || this.props.plan.module;
    }

    get title() {
        return _t("Install %s", this.name);
    }

    get blocked() {
        const plan = this.props.plan;
        return plan.blocked || plan.paid || !plan.can_install;
    }

    // The listed reasons a blocked plan stops on.
    get blockers() {
        const plan = this.props.plan.plan;
        return plan.missing.length + plan.enterprise.length + plan.conflicts.length;
    }

    // The platform's note, unless it only repeats a reason listed above it.
    get showNote() {
        const plan = this.props.plan.plan;
        if (!plan.note || plan.unverified.length) {
            return false;
        }
        return !(this.blocked && this.blockers);
    }

    get showUnderstood() {
        return this.props.plan.unreviewed && !this.blocked;
    }

    // Whom the unreviewed app comes from, in a few words.
    get source() {
        const plan = this.props.plan;
        return plan.adds[0]?.short || plan.result?.author || plan.module;
    }

    get restarts() {
        return this.props.plan.adds.length > 0;
    }

    get canConfirm() {
        return !this.blocked && !this.state.busy;
    }

    async confirm() {
        if (!this.canConfirm) {
            return;
        }
        if (this.showUnderstood && !this.state.understood) {
            this.state.needsTick = true;
            this.understoodRef()?.focus();
            return;
        }
        const plan = this.props.plan;
        Object.assign(this.state, { busy: true, error: "", needsTick: false });
        let answer;
        try {
            answer = await this.orm.call("pan.apps.link", "store_install", [plan.module], {
                unreviewed_ok: this.state.understood,
            });
        } catch (error) {
            if (error instanceof ConnectionLostError) {
                if (!browser.navigator.onLine) {
                    Object.assign(this.state, {
                        busy: false,
                        error: _t("Your connection dropped. Check your internet and try again."),
                    });
                    return;
                }
                // Odoo restarts while the host adds the app: the install is
                // most likely under way, not failed. The poll checks.
                this.state.busy = false;
                this.props.close();
                this.props.onInstalled(
                    plan.module,
                    _t(
                        "Odoo restarted while the app was added. This page shows Installed when it is done."
                    ),
                    { unsure: true }
                );
                return;
            }
            Object.assign(this.state, { busy: false, error: errorText(error) });
            return;
        }
        this.state.busy = false;
        if (answer && answer.replan) {
            // Before close: closing runs the screen's onClose at once.
            this.props.onReplan(answer.message || "");
            this.props.close();
            return;
        }
        if (answer && answer.installing) {
            this.props.close();
            this.props.onInstalled(plan.module, answer.message || "");
            return;
        }
        if (answer && answer.type) {
            // This Odoo installed it itself and reloads: say so once back.
            browser.sessionStorage.setItem(INSTALLED_KEY, this.name);
            this.state.busy = true;
            await this.action.doAction(answer);
            return;
        }
        this.props.close();
    }
}

export class StoreSearch extends Component {
    static template = "pan_apps.StoreSearch";
    static components = { Layout };
    props = useProps({ ...standardActionServiceProps });
    debugMode = usePlugin(DebugModePlugin);

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        // What Apps was searched for, or what was typed here before Connect
        // left for the approval page: read once.
        const carried = browser.sessionStorage.getItem(QUERY_KEY) || "";
        browser.sessionStorage.removeItem(QUERY_KEY);
        this.state = proxy({
            query: carried,
            results: [],
            message: "",
            connect: false,
            final: false,
            loading: false,
            searched: false,
            // The words of the search that answered: "no match" only
            // means something once something was typed.
            searchedFor: "",
            panelUrl: "",
            canInstall: false,
            // module: "planning" | "installing" | "waiting"
            progress: {},
            // module: a sentence under its row
            notes: {},
            // module: true when its install failed; the note is an alert
            failed: {},
            // What a screen reader hears: searching, found, installing...
            announce: "",
            // Whether the platform lets this Odoo add a repository: Add
            // from GitHub shows only then (link_github.py, repo_add_on).
            repoAdd: false,
        });
        this.dialog = useService("dialog");
        this.polls = {};
        this.timer = null;
        this.lastSent = 0;
        this.asked = 0;
        // The module whose plan is loading or whose dialog is open: one at
        // a time.
        this.opening = null;
        this.gone = false;
        // The first search starts at once, without holding up the screen.
        onWillStart(() => {
            this.search();
            this.askRepoAdd();
        });
        onMounted(() => this.sayInstalled());
        onWillUnmount(() => {
            this.gone = true;
            clearTimeout(this.timer);
            Object.values(this.polls).forEach(clearTimeout);
        });
    }

    get display() {
        return { controlPanel: {} };
    }

    // The page-level hint: only above results, once a search answered,
    // without an error, that this screen does not install. Above nothing it
    // is the only line on screen, about installing nothing.
    get showPanelHint() {
        return (
            this.state.searched &&
            this.state.results.length > 0 &&
            !this.state.canInstall &&
            !this.state.message
        );
    }

    sayInstalled() {
        const name = browser.sessionStorage.getItem(INSTALLED_KEY);
        if (!name) {
            return;
        }
        browser.sessionStorage.removeItem(INSTALLED_KEY);
        const text = _t("%s is installed.", name);
        this.notification.add(text, { type: "success" });
        this.state.announce = text;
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
        Object.assign(this.state, {
            loading: true,
            message: "",
            connect: false,
            final: false,
            announce: _t("Searching"),
        });
        const query = this.state.query;
        let answer;
        try {
            answer = await this.orm.call("pan.apps.link", "search_store", [query]);
        } catch (error) {
            answer = { results: [], message: errorText(error) };
        }
        if (this.gone || asked !== this.asked) {
            return; // gone, or a newer search is under way
        }
        const results = answer.results || [];
        Object.assign(this.state, {
            results,
            message: answer.message || "",
            connect: Boolean(answer.connect),
            final: Boolean(answer.final),
            panelUrl: answer.panel_url || this.state.panelUrl,
            // A refused search says nothing about installing here.
            canInstall: answer.message ? this.state.canInstall : Boolean(answer.can_install),
            loading: false,
            searched: true,
            searchedFor: query.trim(),
            announce:
                answer.message ||
                (results.length === 1
                    ? _t("1 app found")
                    : _t("%s apps found", results.length)),
        });
        // An install under way, asked before a reload or in another tab;
        // one that failed says why.
        for (const app of results) {
            if (app.failure && !this.polls[app.module]) {
                this.state.notes[app.module] = app.failure;
                this.state.failed[app.module] = true;
            } else if (!app.failure) {
                delete this.state.failed[app.module];
            }
            if (app.installing && !this.polls[app.module]) {
                this.watchInstall(
                    app.module,
                    _t(
                        "Pantalytics is still adding the app. This page shows Installed when it is done."
                    ),
                    app.name
                );
            }
        }
    }

    labelClass(label) {
        return (
            {
                Pantalytics: "bg-primary-subtle text-primary-emphasis",
                Reviewed: "bg-success-subtle text-success-emphasis",
                OCA: "bg-info-subtle text-info-emphasis",
                Unreviewed: "bg-warning-subtle text-warning-emphasis",
            }[label] || "text-bg-light border"
        );
    }

    canInstallRow(app) {
        return (
            this.state.canInstall &&
            app.installable &&
            !app.installed &&
            !app.paid &&
            this.state.progress[app.module] !== "installing"
        );
    }

    buyLabel(app) {
        return app.url.startsWith("https://apps.odoo.com/")
            ? _t("Buy on apps.odoo.com")
            : _t("Buy");
    }

    installButton(module) {
        return document.querySelector(
            `.o_pan_store_install_button[data-module="${CSS.escape(module)}"]`
        );
    }

    async openInstall(app, notice = "") {
        const module = app.module;
        // One plan or dialog at a time: a second press is ignored.
        if (this.opening) {
            return;
        }
        this.opening = module;
        this.state.progress[module] = "planning";
        this.state.announce = _t("Checking %s", app.name);
        delete this.state.notes[module];
        delete this.state.failed[module];
        let plan;
        try {
            plan = await this.orm.call("pan.apps.link", "store_plan", [module]);
        } catch (error) {
            this.opening = null;
            delete this.state.progress[module];
            this.state.notes[module] = errorText(error);
            this.state.announce = errorText(error);
            return;
        } finally {
            if (this.state.progress[module] === "planning") {
                delete this.state.progress[module];
            }
        }
        if (this.gone) {
            this.opening = null;
            return;
        }
        if (plan.state === "installed") {
            this.opening = null;
            app.installed = true;
            this.state.announce = _t("%s is installed.", app.name);
            return;
        }
        let replan = null;
        this.dialog.add(
            StoreInstallDialog,
            {
                plan,
                appName: app.name,
                canInstall: this.state.canInstall,
                notice,
                onInstalled: (name, message, options) =>
                    this.watchInstall(name, message, app.name, options),
                onReplan: (message) => {
                    replan = message;
                },
            },
            {
                onClose: () => {
                    this.opening = null;
                    if (replan !== null && !notice) {
                        // The platform wants the plan looked at again: show
                        // it fresh, once, with why.
                        this.openInstall(app, replan);
                        return;
                    }
                    if (replan !== null) {
                        this.state.notes[module] = replan;
                    }
                    // Back to the row's Install, or to the search box.
                    setTimeout(() => {
                        const target =
                            this.installButton(module) ||
                            document.querySelector(".o_pan_store_query");
                        target?.focus();
                    });
                },
            }
        );
    }

    // The host installs and Odoo restarts meanwhile: ask for the module's
    // state until it is installed, shrugging off the calls that fail while
    // Odoo is down.
    // `unsure`: the answer to Install never came. Once Odoo has had time to
    // finish asking and holds no install of it, say so and offer Install
    // again, still watching in case the app arrives.
    watchInstall(module, message, name = module, { unsure = false } = {}) {
        if (this.gone) {
            return;
        }
        clearTimeout(this.polls[module]);
        this.state.progress[module] = "installing";
        this.state.notes[module] = message;
        this.state.announce = _t("Installing %s", name);
        const started = Date.now();
        const until = started + POLL_FOR_MS;
        const poll = async () => {
            if (this.gone) {
                return;
            }
            let answer = null;
            try {
                answer = await this.orm.silent.call("pan.apps.link", "store_install_state", [
                    module,
                ]);
            } catch {
                answer = null; // Odoo is restarting
            }
            if (this.gone) {
                return;
            }
            if (answer?.state === "failed") {
                // The platform says the install stopped: Install again.
                delete this.polls[module];
                delete this.state.progress[module];
                this.state.notes[module] =
                    answer.message || _t("The install did not finish. Press Try again to start it again.");
                this.state.failed[module] = true;
                this.state.announce = this.state.notes[module];
                return;
            }
            if (answer?.state === "installed") {
                delete this.polls[module];
                delete this.state.progress[module];
                delete this.state.notes[module];
                const row = this.state.results.find((app) => app.module === module);
                if (row) {
                    row.installed = true;
                }
                this.state.announce = _t("%s is installed.", name);
                return;
            }
            if (
                unsure &&
                answer &&
                !answer.pending &&
                Date.now() - started >= UNSURE_MS &&
                this.state.progress[module] === "installing"
            ) {
                this.state.progress[module] = "waiting";
                this.state.notes[module] = _t(
                    "Odoo could not tell whether the install started. Check Apps in a few minutes, or press Install to try again."
                );
            }
            if (Date.now() >= until) {
                delete this.polls[module];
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

    // Not connected: the approval page at once, as Activate on a paid app
    // does, and back on this screen afterwards (link.py, `pan_apps_back`).
    async connect() {
        // Back from the approval page, the search is where it was.
        browser.sessionStorage.setItem(QUERY_KEY, this.state.query);
        const action = await this.orm.call("pan.apps.link", "action_sign_in", [], {
            context: { pan_apps_back: STORE_SEARCH_PATH },
        });
        this.action.doAction(action);
    }

    // Asked each time the screen opens, so it follows the platform's word.
    async askRepoAdd() {
        let on = false;
        try {
            on = await this.orm.call("pan.apps.link", "repo_add_on", []);
        } catch {
            on = false;
        }
        if (!this.gone) {
            this.state.repoAdd = Boolean(on);
        }
    }

    // Apps > Add from GitHub: a repository onto this Odoo. Its apps show
    // in this search once it is added, so search again on the way back.
    addFromGithub() {
        this.action.doAction("pan_apps.action_pan_apps_repo_add", {
            onClose: () => {
                if (!this.gone) {
                    this.search();
                }
            },
        });
    }
}

StoreSearch.displayName = _t("Find More Apps");

registry.category("actions").add("pan_apps.store_search", StoreSearch);
