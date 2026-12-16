// SPDX-License-Identifier: LGPL-3.0-or-later
// Apps: a card that says Installing or Updating turns into what happened by
// itself. While at least one card on screen is busy, the list is read again
// every POLL_MS; once none is, nothing runs. Only Apps' own kanban
// (ir.module.module), and never while the tab is hidden.
import { onMounted, onPatched, onWillUnmount } from "@odoo/owl";
import { browser } from "@web/core/browser/browser";
import { patch } from "@web/core/utils/patch";
import { KanbanController } from "@web/views/kanban/kanban_controller";

export const POLL_MS = 5000;

export function isBusy(record) {
    const data = record.data || {};
    return data.pan_store_state === "installing" || Boolean(data.pan_updating);
}

export function anyBusy(root) {
    return (root?.records || []).some(isBusy);
}

patch(KanbanController.prototype, {
    setup() {
        super.setup(...arguments);
        if (this.props.resModel !== "ir.module.module") {
            return;
        }
        let timer = null;
        let alive = true;
        const schedule = () => {
            if (alive && !timer && anyBusy(this.model.root)) {
                timer = browser.setTimeout(tick, POLL_MS);
            }
        };
        const tick = async () => {
            timer = null;
            if (!alive || !anyBusy(this.model.root)) {
                return;
            }
            if (!document.hidden) {
                try {
                    await this.model.load();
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
    },
});
