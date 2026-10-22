import io
p = r"C:\Users\HP\Desktop\Bolt\tests\test_api.py"
with io.open(p, encoding="utf-8") as f:
    t = f.read()
t = t.replace("from rideops.db import (\n    ApiCredential,", "from rideops.db import (\n    ApiCredential,")
t = t.replace("    Delivery,\n    DeliveryQuote,", "    Delivery,\n    DeliveryCourierAssignment,\n    DeliveryOffer,\n    DeliveryQuote,")
with io.open(p, "w", encoding="utf-8", newline="") as f:
    f.write(t)
print("ok")
