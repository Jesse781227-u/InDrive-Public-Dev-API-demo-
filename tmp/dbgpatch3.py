import io
p = r"C:\Users\HP\Desktop\Bolt\tmp\dbgdel.py"
with io.open(p, encoding="utf-8") as f:
    t = f.read()
t = t.replace('''with app.app_context():
    for i in range(6):''', '''from rideops.delivery_dispatch import _COURIER_STEPS, advance_delivery
print("steps:", [(s.value, sec) for s, sec in _COURIER_STEPS][:3])
with app.app_context():
    with Session(engine) as s, s.begin():
        print("direct advance ->", advance_delivery(s, delivery_public_id=d.json["id"], application_id=None, environment="test"))
with app.app_context():
    for i in range(6):''')
with io.open(p, "w", encoding="utf-8") as f:
    f.write(t)
