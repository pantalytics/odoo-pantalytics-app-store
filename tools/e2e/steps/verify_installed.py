# E2E_EXPECT_SHA: the commit the catalog names for Open Style.
expected = os.environ["E2E_EXPECT_SHA"]
record = module(FREE)
settle(lambda: record.state == "installed" and pan_commit(FREE) == expected)
check(record.state == "installed", f"{FREE} is installed (state {record.state})")
check(
    (DATA_ADDONS / FREE / "__manifest__.py").exists(), f"its code is in {DATA_ADDONS}"
)
check(
    pan_commit(FREE) == expected,
    f"its .pan_commit is {expected[:12]} ({pan_commit(FREE)})",
)
check(addon_dir(FREE).parent == DATA_ADDONS, f"Odoo loads it from {DATA_ADDONS}")
check(
    record.latest_version == manifest_version(FREE),
    f"the installed version is the code's ({record.latest_version})",
)
check(not record.pan_store_error, "its card shows no error")
check(not_connected(), "no Pantalytics link was needed")
done("verify_installed")
