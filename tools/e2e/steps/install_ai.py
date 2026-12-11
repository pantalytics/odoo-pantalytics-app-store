# AI Pro: paid, with pinned Python packages. Activate on a paid app asks to
# connect first (install_paid.py); here the pairing is approved and the
# platform said no provider of ours hosts this Odoo (state answer `hosted`
# false), as the unit tests fake it. Activate then installs it here.
read_store()
record = module(AI)
check(record.pan_paid, f"{AI} is a paid app")
check(bool(record.pan_source.get("python")), f"the catalog pins {AI}'s Python packages")
link = env["pan.apps.link"].current()
link.sudo().write({"status": "active", "key": "e2e-key", "device_token": False})
set_param("pan_apps.hosted", "0")
env.cr.commit()
check(not not_connected(), "this Odoo is connected now, and not hosted by us")
archives_from_git()
answer = record.button_immediate_install()
print("  Activate answered:", answer)
url = answer.get("url", "") if isinstance(answer, dict) else ""
check(not url.startswith("http"), "Activate does not ask to connect again")
done("install_ai")
