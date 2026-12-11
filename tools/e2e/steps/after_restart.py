expected = os.environ["E2E_EXPECT_SHA"]
record = module(STYLE)
check(record.state == "installed", f"{STYLE} is still installed after the restart")
check(STYLE in env.registry._init_modules, f"{STYLE} is loaded in the registry")
check(pan_commit(STYLE) == expected, "the code on the volume is the installed commit")
done("after_restart")
