# E2E_EXPECT_SHA: the commit still installed; E2E_BAD_SHA: the one refused.
record = module(FREE)
settle(lambda: bool(record.pan_store_error))
check(record.state == "installed", f"{FREE} is still installed")
check(pan_commit(FREE) == os.environ["E2E_EXPECT_SHA"], "the installed code was kept")
check(
    bool(record.pan_store_error),
    f"the refusal is on the card: {record.pan_store_error!r}",
)
done("verify_refused")
