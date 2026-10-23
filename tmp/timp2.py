import io
p = r"C:\Users\HP\Desktop\Bolt\tests\test_api.py"
with io.open(p, encoding="utf-8") as f:
    t = f.read()
t = t.replace("    DeliveryCourierAssignment,\n    DeliveryOffer,", "    DeliveryCourierAssignment,\n    DeliveryOffer,\n    Driver,")
with io.open(p, "w", encoding="utf-8", newline="") as f:
    f.write(t)
print("ok")
