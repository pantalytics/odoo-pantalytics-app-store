# E2E_EXPECT_SHA: the commit still installed; E2E_BAD_SHA: the one refused.
record = module(STYLE)
check(record.state == "installed", f"{STYLE} is still installed")
check(pan_commit(STYLE) == os.environ["E2E_EXPECT_SHA"], "the installed code was kept")
check(
    bool(record.pan_store_error),
    f"the refusal is on the card: {record.pan_store_error!r}",
)
done("verify_refused")
