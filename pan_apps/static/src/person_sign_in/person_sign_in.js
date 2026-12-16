// SPDX-License-Identifier: LGPL-3.0-or-later
// Sign In on Preferences, tab Pantalytics (res_users.py): the platform's
// approval page opens in a popup, and this page stays where it is.
//
// After Sign in there, the platform sends the popup to this Odoo's
// /pan_apps/pantalytics/person/return, which collects the key and lands on
// another page of this Odoo. The moment the popup is on such a page, it is
// closed and Preferences opens again on the same tab: the row shows the
// name and its check mark. While the popup is still on the platform, the server is asked every
// few seconds as well (`pan_apps_person_check`), for a platform that shows
// its own done page; never while the return route may be collecting, so
// the two never ask the platform at once. A blocked popup: the approval
// page opens in this tab, as before.
import { browser } from "@web/core/browser/browser";
import { registry } from "@web/core/registry";
import { user } from "@web/core/user";

export const WATCH_MS = 500;
export const DEFAULT_INTERVAL_S = 5;
export const RETURN_PATH = "/pan_apps/pantalytics/person/return";
const WIDTH = 520;
const HEIGHT = 720;

export function pollMs(interval) {
    const seconds = Number.isInteger(interval) && interval > 0 ? interval : DEFAULT_INTERVAL_S;
    return Math.min(Math.max(seconds, 2), 10) * 1000;
}

/** Where the popup is: "platform" (another origin), "returning" (the
 * return route, still collecting) or "back" (a page of this Odoo). */
export function whereIs(popup) {
    let location;
    try {
        location = popup.location;
        if (location.origin !== browser.location.origin) {
            return "platform";
        }
    } catch {
        return "platform"; // another origin: not readable
    }
    return location.pathname === RETURN_PATH ? "returning" : "back";
}

function openPopup(url) {
    const left = Math.max(0, (window.screenX || 0) + (window.outerWidth - WIDTH) / 2);
    const top = Math.max(0, (window.screenY || 0) + (window.outerHeight - HEIGHT) / 2);
    const features = `popup=yes,width=${WIDTH},height=${HEIGHT},left=${left},top=${top}`;
    return browser.open(url, "pan_apps_person_sign_in", features);
}

async function personSignIn(env, action) {
    const { url, interval } = action.params || {};
    const popup = openPopup(url);
    if (!popup) {
        browser.location.assign(url);
        return;
    }
    const every = pollMs(interval);
    let lastAsked = Date.now();
    let busy = false;
    let timer = null;
    const check = () => env.services.orm.call("res.users", "pan_apps_person_check", [[user.userId]]);
    const finish = async () => {
        browser.clearInterval(timer);
        if (!popup.closed) {
            popup.close();
        }
        // Preferences again, on the tab Pantalytics, whatever the answer:
        // the key may have come in through the return route. Preferences is a
        // dialog, so a reload of the page would close it.
        const preferences = await env.services.orm.call(
            "res.users",
            "action_pan_apps_preferences",
            []
        );
        await env.services.action.doAction(preferences);
    };
    const tick = async () => {
        if (busy) {
            return;
        }
        const where = popup.closed ? "closed" : whereIs(popup);
        if (where === "returning") {
            return; // the return route is collecting: wait for its landing
        }
        if (where === "back") {
            busy = true;
            await finish();
            return;
        }
        if (where === "platform" && Date.now() - lastAsked < every) {
            return;
        }
        busy = true;
        lastAsked = Date.now();
        let state = "waiting";
        try {
            state = await check();
        } catch {
            // a hiccup: ask again on the next round
        }
        if (where === "closed" || state !== "waiting") {
            await finish();
            return;
        }
        busy = false;
    };
    timer = browser.setInterval(tick, WATCH_MS);
}

registry.category("actions").add("pan_apps_person_sign_in", personSignIn);
