import io
p = r"C:\Users\HP\Desktop\Bolt\src\rideops\worker.py"
with io.open(p, encoding="utf-8") as f:
    t = f.read()
old = '''    if result in {"courier_arriving_pickup", "in_transit", "awaiting_recipient"}:
        _schedule_delivery_progress(engine, job, delivery_public_id)'''
new = '''    # Every step but the last schedules the next one, so the journey runs to
    # the recipient rather than stalling half way.
    if result not in {"delivered", "idle", "missing"}:
        _schedule_delivery_progress(engine, job, delivery_public_id)'''
assert old in t
t = t.replace(old, new)
with io.open(p, "w", encoding="utf-8", newline="") as f:
    f.write(t)
print("ok")
