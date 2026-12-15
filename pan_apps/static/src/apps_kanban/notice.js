// SPDX-License-Identifier: LGPL-3.0-or-later
// The line the approval left for this screen (pan_apps link.NOTICE_KEY,
// handed over once by ir.http.session_info): "Installing Mail Pro", or why
// it did not start. The approval ends in a redirect, which can show nothing.
import { registry } from "@web/core/registry";
import { session } from "@web/session";

export const panAppsNoticeService = {
    dependencies: ["notification"],
    start(env, { notification }) {
        const notice = session.pan_apps_notice;
        if (!notice?.title) {
            return;
        }
        delete session.pan_apps_notice;
        notification.add(notice.message || "", {
            title: notice.title,
            type: notice.type || "info",
        });
    },
};

registry.category("services").add("pan_apps_notice", panAppsNoticeService);
