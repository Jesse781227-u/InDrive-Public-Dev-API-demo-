import io
p = r"C:\Users\HP\Desktop\Bolt\tmp\dbgdel.py"
with io.open(p, encoding="utf-8") as f:
    t = f.read()
t = t.replace('''with app.app_context():
    for i in range(4):
        process_one(engine)
        with Session(engine) as s:
            print("jobs:", [(j.job_type, j.status, j.last_error_code) for j in s.scalars(select(OutboxJob)).all()])
            dl = s.scalar(select(Delivery))
            print("  delivery:", dl.status, dl.dispatch_state)''',
'''with app.app_context():
    process_one(engine)
with Session(engine) as s:
    dl = s.scalar(select(Delivery))
    offer = s.scalar(select(DeliveryOffer))
    print("offer", offer.public_id, offer.offered_fare_minor)
    oid = offer.public_id
acc = cl.patch(f"/api/ride-ops/v1/deliveries/{d.json['id']}", json={"idempotency_key": str(uuid.uuid4()), "accepted_offer_id": oid}, headers=H)
print("accept", acc.status_code, acc.json.get("status"), acc.json.get("meta"))
with app.app_context():
    for i in range(6):
        process_one(engine)
        with Session(engine) as s:
            print("jobs:", [(j.job_type, j.status, j.last_error_code) for j in s.scalars(select(OutboxJob)).all()])
            dl = s.scalar(select(Delivery))
            print("  delivery:", dl.status, dl.dispatch_state)''')
with io.open(p, "w", encoding="utf-8") as f:
    f.write(t)
