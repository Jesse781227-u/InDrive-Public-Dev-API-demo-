import io
p = r"C:\Users\HP\Desktop\Bolt\src\rideops\db.py"
with io.open(p, encoding="utf-8") as f:
    t = f.read()
old = '''class DeliveryCourierAssignment(Base):
    __tablename__ = "delivery_courier_assignments"
    __table_args__ = (
        UniqueConstraint("delivery_id", name="uq_delivery_courier_assignment"),
        UniqueConstraint("courier_id", name="uq_courier_single_assignment"),
        ForeignKeyConstraint(
            ["delivery_id", "application_id", "environment"],
            ["deliveries.id", "deliveries.application_id", "deliveries.environment"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["courier_id", "application_id", "environment"],
            ["synthetic_couriers.id", "synthetic_couriers.application_id", "synthetic_couriers.environment"],
            ondelete="RESTRICT",
        ),
    )'''
new = '''class DeliveryCourierAssignment(Base):
    """The courier carrying a delivery.

    A courier may carry more than one delivery, so the assignment is unique
    per delivery rather than per courier.
    """

    __tablename__ = "delivery_courier_assignments"
    __table_args__ = (
        UniqueConstraint("delivery_id", name="uq_delivery_courier_assignment"),
        ForeignKeyConstraint(
            ["delivery_id", "application_id", "environment"],
            ["deliveries.id", "deliveries.application_id", "deliveries.environment"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["courier_id", "application_id", "environment"],
            ["delivery_couriers.id", "delivery_couriers.application_id", "delivery_couriers.environment"],
            ondelete="RESTRICT",
        ),
    )'''
assert old in t
t = t.replace(old, new)
with io.open(p, "w", encoding="utf-8", newline="") as f:
    f.write(t)

p2 = r"C:\Users\HP\Desktop\Bolt\src\rideops\delivery_dispatch.py"
with io.open(p2, encoding="utf-8") as f:
    t2 = f.read()
t2 = t2.replace("from datetime import datetime, timedelta\n", "from datetime import timedelta\n")
t2 = t2.replace("from rideops.db import (\n    Delivery,\n    DeliveryCourier,",
                "from rideops.db import (\n    Delivery,\n    DeliveryCourier,\n    DeliveryCourierAssignment,")
with io.open(p2, "w", encoding="utf-8", newline="") as f:
    f.write(t2)
print("ok")
