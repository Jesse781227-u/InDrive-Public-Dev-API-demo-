import io
p = r"C:\Users\HP\Desktop\Bolt\src\rideops\api.py"
with io.open(p, encoding="utf-8") as f:
    t = f.read()
t = t.replace("from rideops.db import (\n    Delivery,\n    DeliveryQuote,",
              "from rideops.db import (\n    Delivery,\n    DeliveryOffer,\n    DeliveryQuote,")
with io.open(p, "w", encoding="utf-8", newline="") as f:
    f.write(t)
print("ok")
