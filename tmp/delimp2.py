import io
p = r"C:\Users\HP\Desktop\Bolt\tests\test_integrations.py"
with io.open(p, encoding="utf-8") as f:
    t = f.read()
t = t.replace("from rideops.db import (\n    Delivery,\n    ApiCredential,", "from rideops.db import (\n    ApiCredential,")
t = t.replace("    Driver,\n    Event,", "    Delivery,\n    DeliveryOffer,\n    Driver,\n    Event,")
with io.open(p, "w", encoding="utf-8", newline="") as f:
    f.write(t)
print("ok")
