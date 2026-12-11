check(not_connected(), "this Odoo is not connected to Pantalytics")
read_store()
for name, key in ((STYLE, "style_pro"), (MAIL, "mail_pro")):
    record = module(name)
    check(
        record.module_type == "pantalytics", f"{name} is listed under Pantalytics Apps"
    )
    check(record.pan_store_key == key, f"{name} has store key {key}")
    check(record.state == "uninstalled", f"{name} is not installed yet")
    check(not record.pan_store_error, f"{name} shows no error")
    check(not (DATA_ADDONS / name).exists(), f"{name} has no code here yet")
done("catalog")
