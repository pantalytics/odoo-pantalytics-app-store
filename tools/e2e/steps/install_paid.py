record = module(MAIL)
action = record.button_immediate_install()
print("  Activate answered:", action)
check(
    isinstance(action, dict) and action.get("type") == "ir.actions.act_url",
    "Activate on a paid app opens the connect page",
)
done("install_paid")
