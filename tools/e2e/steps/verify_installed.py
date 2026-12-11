# E2E_EXPECT_SHA: the commit the catalog names for Open Style.
expected = os.environ["E2E_EXPECT_SHA"]
record = module(STYLE)
check(record.state == "installed", f"{STYLE} is installed (state {record.state})")
check(
    (DATA_ADDONS / STYLE / "__manifest__.py").exists(), f"its code is in {DATA_ADDONS}"
)
check(
    pan_commit(STYLE) == expected,
    f"its .pan_commit is {expected[:12]} ({pan_commit(STYLE)})",
)
manifest = Manifest.for_addon(STYLE, display_warning=False)
check(Path(manifest.path).parent == DATA_ADDONS, f"Odoo loads it from {DATA_ADDONS}")
check(
    record.latest_version == manifest_version(STYLE),
    f"the installed version is the code's ({record.latest_version})",
)
check(not record.pan_store_error, "its card shows no error")
check(not_connected(), "no Pantalytics link was needed")
done("verify_installed")
