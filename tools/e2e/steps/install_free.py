record = module(STYLE)
answer = record.button_immediate_install()
print("  Activate answered:", answer)
# Odoo's own install answers with a reload ('/odoo'); connecting would open
# the platform's page.
url = answer.get("url", "") if isinstance(answer, dict) else ""
check(not url.startswith("http"), "Activate on a free app does not ask to connect")
done("install_free")
