import io, re
p = r"C:\Users\HP\Desktop\Bolt\tests\test_api.py"
with io.open(p, encoding="utf-8") as f:
    t = f.read()

start = t.index("    def test_worker_does_not_invent_ride_or_delivery_outcomes(self):")
end = t.index("    def test_delivery_scenario_fixtures_are_not_accepted_by_runtime(self):")
new = '''    def test_the_worker_simulates_the_dispatch_and_says_so(self):
        """The dispatch is simulated, and every part of it says so.

        The product no longer leaves a ride pending and invents nothing: it
        simulates a driver responding and a ride progressing. What it must not
        do is pretend any of that was real.
        """
        engine = self.app.extensions["database_engine"]
        quote = self.ride_estimate()
        ride_response = self.client.post(
            "/api/ride-ops/v1/rides",
            json={
                "estimate_id": quote.json["id"],
                "requester": {"name": "Requester"},
                "passenger": {"name": "Guest", "phone": "+15550102030"},
            },
            headers=self.headers(key="worker-ride"),
        )
        self.assertEqual(ride_response.status_code, 202)
        ride_id = ride_response.json["id"]
        self._drain_synthetic_jobs()

        with Session(engine) as session:
            ride = session.scalar(select(Ride).where(Ride.public_id == ride_id))
            self.assertNotEqual(ride.status, "REQUESTED")
            # The driver summary is a simulated one, and it says so.
            driver = session.scalar(select(Driver))
            self.assertEqual(driver.source, "simulation")
            # No device reported a location, because none did.
            self.assertEqual(
                session.scalar(select(func.count()).select_from(RideLocationUpdate)), 0
            )
            ride_events = list(
                session.scalars(
                    select(Event).where(Event.resource_id == ride_id).order_by(Event.sequence)
                )
            )
            self.assertGreater(len(ride_events), 1)
            self.assertEqual(ride_events[0].event_type, "ride.requested")

        # The representation says the dispatch is simulated, and the driver
        # summary says it is a simulation too.
        read = self.client.get(
            f"/api/ride-ops/v1/rides/{ride_id}", headers=self.headers(key="read")
        )
        self.assertTrue(read.json["dispatch"]["simulated"])
        self.assertEqual(read.json["dispatch"]["mode"], "simulated")
        driver_read = self.client.get(
            f"/api/ride-ops/v1/rides/{ride_id}/driver", headers=self.headers(key="driver")
        )
        self.assertEqual(driver_read.json["source"], "simulation")

    def test_the_worker_simulates_a_delivery_and_says_so(self):
        engine = self.app.extensions["database_engine"]
        quote = self.delivery_quote()
        delivery_response = self.client.post(
            "/api/ride-ops/v1/deliveries",
            json={
                "quote_id": quote.json["id"],
                "requester": {"name": "Business"},
                "sender": {"name": "Sender", "phone": "+15550102030"},
                "recipient": {"name": "Recipient", "phone": "+15550102031"},
            },
            headers=self.headers(key="worker-delivery"),
        )
        self.assertEqual(delivery_response.status_code, 202)
        delivery_id = delivery_response.json["id"]
        self._drain_synthetic_jobs()
        with Session(engine) as session:
            delivery = session.scalar(
                select(Delivery).where(Delivery.public_id == delivery_id)
            )
            self.assertNotEqual(delivery.status, "REQUESTED")
            self.assertEqual(delivery.dispatch_state, "assigned")
            self.assertEqual(delivery.agreed_fare_minor, delivery.offered_fare_minor)
            offers = session.scalars(
                select(DeliveryOffer).where(DeliveryOffer.delivery_id == delivery.id)
            ).all()
            self.assertGreaterEqual(len(offers), 1)
            self.assertEqual(
                session.scalar(select(func.count()).select_from(DeliveryCourierAssignment)),
                1,
            )
        read = self.client.get(
            f"/api/ride-ops/v1/deliveries/{delivery_id}",
            headers=self.headers(key="read"),
        )
        self.assertTrue(read.json["dispatch"]["simulated"])
        self.assertEqual(read.json["dispatch"]["mode"], "simulated")

'''
t = t[:start] + new + t[end:]

# The scenario fixture test now sends the addresses the surface expects.
t = t.replace('''                "product_id": self.delivery_product_id,
                "pickup": {"latitude": 52.52, "longitude": 13.405},
                "dropoff": {"latitude": 52.51, "longitude": 13.39},
                "package": {
                    "dimensions_mm": {"length": 100, "width": 100, "height": 100},
                    "weight_grams": 100,
                },
                "scenario": "no_courier",''', '''                "product_id": self.delivery_product_id,
                "stops": [{"latitude": 52.52, "longitude": 13.405}],
                "package": {
                    "dimensions_mm": {"length": 100, "width": 100, "height": 100},
                    "weight_grams": 100,
                },
                "scenario": "no_courier",''')
with io.open(p, "w", encoding="utf-8", newline="") as f:
    f.write(t)
print("ok")
