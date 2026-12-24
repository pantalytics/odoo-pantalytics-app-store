// SPDX-License-Identifier: LGPL-3.0-or-later
// Apps: a card that says Installing or Updating turns into what happened by
// itself, and so does the app's own page, where the approval of a paid app
// lands. While an app on screen is busy, it is read again every POLL_MS; once
// none is, nothing runs. Only Apps' own kanban and form (ir.module.module),
// and never while the tab is hidden.
import { onMounted, onPatched, onWillUnmount, useExternalListener } from "@odoo/owl";
import { browser } from "@web/core/browser/browser";
import { patch } from "@web/core/utils/patch";
import { FormController } from "@web/views/form/form_controller";
import { KanbanController } from "@web/views/kanban/kanban_controller";

export const POLL_MS = 5000;
// What Apps was searched for, carried to Find More Apps (store_search.js).
export const QUERY_KEY = "pan_apps.store_query";

// The words typed in Apps' search: its field facets, not its filters.
export function searchedText(searchModel) {
    return (searchModel?.facets || [])
        .filter((facet) => facet.type === "field")
        .flatMap((facet) => facet.values || [])
        .join(" ")
        .trim();
}

export function isBusy(record) {
    const data = record.data || {};
    return data.pan_store_state === "installing" || Boolean(data.pan_updating);
}

export function anyBusy(root) {
    return (root?.records || []).some(isBusy);
}

// Call in setup(): reads the controller's model again while isBusyNow().
function pollWhile(controller, isBusyNow) {
    let timer = null;
    let alive = true;
    const schedule = () => {
        if (alive && !timer && isBusyNow()) {
            timer = browser.setTimeout(tick, POLL_MS);
        }
    };
    const tick = async () => {
        timer = null;
        if (!alive || !isBusyNow()) {
            return;
        }
        if (!document.hidden) {
            try {
                await controller.model.load();
            } catch {
                // Odoo restarts once while it installs: try again later.
            }
        }
        schedule();
    };
    onMounted(schedule);
    onPatched(schedule);
    onWillUnmount(() => {
        alive = false;
        browser.clearTimeout(timer);
        timer = null;
    });
}

patch(KanbanController.prototype, {
    setup() {
        super.setup(...arguments);
        if (this.props.resModel !== "ir.module.module") {
            return;
        }
        // Find More Apps opens with what was searched here.
        useExternalListener(
            window,
            "click",
            (ev) => {
                if (ev.target.closest?.(".o_pan_apps_find_more")) {
                    browser.sessionStorage.setItem(QUERY_KEY, searchedText(this.env.searchModel));
                }
            },
            { capture: true }
        );
        pollWhile(this, () => anyBusy(this.model.root));
    },
});

patch(FormController.prototype, {
    setup() {
        super.setup(...arguments);
        if (this.props.resModel !== "ir.module.module") {
            return;
        }
        pollWhile(this, () => isBusy(this.model.root || {}));
    },
});
