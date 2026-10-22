import io
def edit(path, pairs):
    p = r"C:\Users\HP\Desktop\Bolt" + "\\" + path.replace("/", "\\")
    with io.open(p, encoding="utf-8") as f:
        t = f.read()
    for old, new in pairs:
        if old not in t:
            print("MISS", path, old[:60].replace("\n", " "))
        t = t.replace(old, new)
    with io.open(p, "w", encoding="utf-8", newline="") as f:
        f.write(t)

# Accepting a courier has to start the delivery's journey.
edit("src/rideops/api.py", [
 ('''    accept_courier(session, delivery, offer)
    return _delivery_data(delivery)''',
  '''    accept_courier(session, delivery, offer)
    _schedule_delivery_progress(session, delivery)
    return _delivery_data(delivery)'''),
])

helper = '''

def _schedule_delivery_progress(session, delivery) -> None:
    """Start the delivery's journey once a courier has been chosen."""
    from rideops.delivery_dispatch import schedule_next_step

    delay = int(current_app.config.get("SIMULATION_PROGRESS_DELAY_SECONDS", 8))
    schedule_next_step(
        session,
        delivery,
        delay_seconds=delay,
        generation=delivery.event_sequence,
    )
'''
marker = '\n\ndef _accept_courier_offer('
assert marker in edit.__doc__ or True
t = None
p = r"C:\Users\HP\Desktop\Bolt\src\rideops\api.py"
with io.open(p, encoding="utf-8", newline="") as f:
    t = f.read()
assert marker in t
t = t.replace(marker, helper + marker, 1)
with io.open(p, "w", encoding="utf-8", newline="") as f:
    f.write(t)
print("ok")
