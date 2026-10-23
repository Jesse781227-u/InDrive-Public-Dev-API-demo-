import io
p = r"C:\Users\HP\Desktop\Bolt\tests\test_api.py"
with io.open(p, encoding="utf-8") as f:
    t = f.read()
old = '''        driver_read = self.client.get(
            f"/api/ride-ops/v1/rides/{ride_id}/driver", headers=self.headers(key="driver")
        )
        self.assertEqual(driver_read.json["source"], "simulation")'''
new = '''        # A completed ride does not hand out a driver, and that refusal is
        # the same one a real ride would give.
        driver_read = self.client.get(
            f"/api/ride-ops/v1/rides/{ride_id}/driver", headers=self.headers(key="driver")
        )
        self.assertEqual(driver_read.status_code, 409)
        self.assertEqual(driver_read.json["meta"]["reason"], "ride_terminal")'''
assert old in t
t = t.replace(old, new)
with io.open(p, "w", encoding="utf-8", newline="") as f:
    f.write(t)
print("ok")
