import io
p = r"C:\Users\HP\Desktop\Bolt\tests\test_integrations.py"
with io.open(p, encoding="utf-8") as f:
    t = f.read()
t = t.replace("    DeliveryCourierAssignment,\n", "    Delivery,\n    DeliveryCourierAssignment,\n")
if "    Delivery,\n" not in t:
    t = t.replace("from rideops.db import (\n", "from rideops.db import (\n    Delivery,\n", 1)
with io.open(p, "w", encoding="utf-8", newline="") as f:
    f.write(t)
print("ok")
