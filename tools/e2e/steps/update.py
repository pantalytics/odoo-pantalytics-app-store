read_store()
record = module(STYLE)
print(
    "  update available:", record.pan_update_available, "error:", record.pan_store_error
)
print("  Update answered:", update(record))
done("update")
