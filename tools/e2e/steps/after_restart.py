expected = os.environ["E2E_EXPECT_SHA"]
record = module(FREE)
check(record.state == "installed", f"{FREE} is still installed after the restart")
check(FREE in env.registry._init_modules, f"{FREE} is loaded in the registry")
check(pan_commit(FREE) == expected, "the code on the volume is the installed commit")
done("after_restart")
