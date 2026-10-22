import io
p = r"C:\Users\HP\Desktop\Bolt\tests\test_api.py"
with io.open(p, encoding="utf-8") as f:
    t = f.read()
old = '''            self.assertNotEqual(delivery.status, "REQUESTED")
            self.assertEqual(delivery.dispatch_state, "assigned")
            self.assertEqual(delivery.agreed_fare_minor, delivery.offered_fare_minor)'''
new = '''            self.assertNotEqual(delivery.status, "REQUESTED")
            self.assertEqual(delivery.status, "DELIVERED")
            self.assertEqual(delivery.dispatch_state, "completed")
            self.assertEqual(delivery.agreed_fare_minor, delivery.offered_fare_minor)'''
assert old in t
t = t.replace(old, new)
with io.open(p, "w", encoding="utf-8", newline="") as f:
    f.write(t)
print("ok")
