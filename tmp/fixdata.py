import io
p = r"C:\Users\HP\Desktop\Bolt\src\rideops\api.py"
with io.open(p, encoding="utf-8") as f:
    t = f.read()
old = '''                    emit_event(
                        session,
                        principal=principal,
                        resource_type="delivery",
                        resource_id=delivery.public_id,
                        sequence=delivery.event_sequence,
                        event_type="delivery.cancelled",
                        data=_delivery_event_data(delivery),
                    )
                elif body.get("accepted_offer_id"):'''
new = '''                    emit_event(
                        session,
                        principal=principal,
                        resource_type="delivery",
                        resource_id=delivery.public_id,
                        sequence=delivery.event_sequence,
                        event_type="delivery.cancelled",
                        data=_delivery_event_data(delivery),
                    )
                    data = _delivery_data(delivery)
                elif body.get("accepted_offer_id"):'''
assert old in t
t = t.replace(old, new)
with io.open(p, "w", encoding="utf-8", newline="") as f:
    f.write(t)
print("ok")
