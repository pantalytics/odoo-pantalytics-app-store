record = module(STYLE)
answer = record.button_immediate_install()
print("  Activate answered:", answer)
check(
    not (isinstance(answer, dict) and answer.get("type") == "ir.actions.act_url"),
    "Activate on a free app does not ask to connect",
)
done("install_free")
