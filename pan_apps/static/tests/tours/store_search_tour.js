// SPDX-License-Identifier: LGPL-3.0-or-later
// Apps > Find more apps against the stand-in platform of test_store_search.
import { registry } from "@web/core/registry";

registry.category("web_tour.tours").add("pan_apps_store_search", {
    steps: () => [
        { trigger: ".o_pan_store_search input.o_pan_store_query" },
        { trigger: ".o_pan_store_result:contains(Mail Pro) .o_pan_store_installed" },
        { trigger: "input.o_pan_store_query", run: "edit queue" },
        { trigger: ".o_pan_store_result:contains(Job Queue):contains(OCA)" },
        { trigger: ".o_pan_store_result:contains(Job Queue) .o_pan_store_install a" },
        { trigger: ".o_pan_store_search:not(:has(.o_pan_store_result:contains(Mail Pro)))" },
    ],
});
