# SPDX-License-Identifier: LGPL-3.0-or-later
"""New code on a database that missed its -u keeps working (25-12-2026: two
test servers got 19.0.1.25.1 without it, and mail stopped coming in)."""

from odoo.models import MAGIC_COLUMNS
from odoo.tests import TransactionCase, tagged

#: The columns of 19.0.1.23.1, which every database that can get this version
#: has. A new one is not added here: it gets prefetch=False.
KNOWN = {
    "ir.module.module": {
        "module_type",  # Odoo's own; we add a choice
        "pan_store_key",
        "pan_store_state",
        "pan_store_error",
        "pan_update_available",
        "pan_updating",
        "pan_rating",
        "pan_rating_count",
        "pan_installs",
        "pan_updated",
        "pan_listing_size",
        "pan_screenshots",
        "pan_listing_html",
        "pan_whats_new",
        "pan_price",
        "pan_plan",
        "pan_usage",
    },
    "pan.apps.link": {
        "status",
        "key",
        "user_code",
        "verify_url",
        "device_token",
        "staging",
        "valid_until",
        "entitlement_json",
        "last_check",
        "last_sync",
        "last_error",
        "person_user_id",
        "pairing_expires",
    },
    "res.users": {
        "pan_apps_person_key",
        "pan_apps_person_name",
        "pan_apps_person_email",
        "pan_apps_person_token",
        "pan_apps_person_url",
        "pan_apps_person_expires",
        "pan_apps_signed_in",
        "pan_apps_account_status",
    },
}


@tagged("post_install", "-at_install")
class TestBehind(TransactionCase):
    def test_a_column_of_ours_is_read_only_when_asked_for(self):
        for model, known in KNOWN.items():
            for name, field in self.env[model]._fields.items():
                if (
                    field._module == "pan_apps"
                    and field.store
                    and field.column_type
                    and name not in known
                    and name not in MAGIC_COLUMNS
                ):
                    with self.subTest(field=f"{model}.{name}"):
                        self.assertFalse(field.prefetch)
