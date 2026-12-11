check(not_connected(), "this Odoo is not connected to Pantalytics")
read_store()
listed = [(FREE, FREE_KEY), (MAIL, "mail_pro")] + ([(AI, "ai_pro")] if AI else [])
for name, key in listed:
    record = module(name)
    check(
        record.module_type == "pantalytics", f"{name} is listed under Pantalytics Apps"
    )
    check(record.pan_store_key == key, f"{name} has store key {key}")
    check(record.state == "uninstalled", f"{name} is not installed yet")
    check(not record.pan_store_error, f"{name} shows no error")
    check(not (DATA_ADDONS / name).exists(), f"{name} has no code here yet")
if not AI:
    check(
        not Module.search(
            [("name", "=", "pan_ai_pro"), ("pan_store_key", "!=", False)]
        ),
        "AI Pro, with no commit for this series, is not listed",
    )
done("catalog")
