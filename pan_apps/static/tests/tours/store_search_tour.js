// SPDX-License-Identifier: LGPL-3.0-or-later
// Apps > Find More Apps against the stand-in platform of test_store_search.
import { registry } from "@web/core/registry";

registry.category("web_tour.tours").add("pan_apps_store_search", {
    steps: () => [
        { trigger: ".o_pan_store_search input.o_pan_store_query" },
        // Odoo drops a slot it does not know without an error.
        { trigger: ".o_control_panel button.o_pan_store_add_github" },
        { trigger: ".o_pan_store_result:contains(Mail Pro) .o_pan_store_installed" },
        { trigger: "input.o_pan_store_query", run: "edit queue" },
        { trigger: ".o_pan_store_result:contains(Job Queue):contains(OCA)" },
        { trigger: ".o_pan_store_result:contains(Job Queue) .o_pan_store_install a" },
        { trigger: ".o_pan_store_search:not(:has(.o_pan_store_result:contains(Mail Pro)))" },
    ],
});

// Install from Find More Apps on an Odoo Pantalytics hosts: the plan in a
// dialog, the unreviewed box, and the row waiting while the host installs.
registry.category("web_tour.tours").add("pan_apps_store_install", {
    steps: () => [
        { trigger: ".o_pan_store_search input.o_pan_store_query" },
        { trigger: ".o_pan_store_result:contains(Mail Pro) .o_pan_store_installed" },
        { trigger: ".o_pan_store_search:not(:has(.o_pan_store_panel_hint))" },
        { trigger: "input.o_pan_store_query", run: "edit queue" },
        {
            trigger: ".o_pan_store_result:contains(Job Queue) .o_pan_store_install_button",
            run: "click",
        },
        { trigger: ".modal-title:contains(Install Job Queue)" },
        // Repositories and technical names only in developer mode.
        { trigger: ".modal:not(:has(.o_pan_store_adds)):not(:has(.o_pan_store_modules))" },
        { trigger: ".modal .o_pan_store_unreviewed:contains(OCA/queue)" },
        // Install before the box: the box asks to be ticked, nothing is sent.
        { trigger: ".modal button.o_pan_store_confirm", run: "click" },
        { trigger: ".modal .o_pan_store_understood_needed" },
        { trigger: ".modal input.o_pan_store_understood", run: "check" },
        { trigger: ".modal button.o_pan_store_confirm:not([disabled])", run: "click" },
        { trigger: "body:not(:has(.modal))" },
        { trigger: ".o_pan_store_result:contains(Job Queue) .o_pan_store_installing" },
    ],
});
