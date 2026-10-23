import io
p = r"C:\Users\HP\Desktop\Bolt\src\rideops\api.py"
with io.open(p, encoding="utf-8") as f:
    t = f.read()

# --- The couriers' responses. ---------------------------------------------
route = '''

@api.get("/deliveries/<string:delivery_id>/offers")
@require_scope("deliveries:read")
def list_delivery_offers(delivery_id: str):
    """List the couriers' responses to the sender's offer."""
    _require_delivery_surface()
    principal = g.principal
    with Session(current_app.extensions["database_engine"]) as session:
        delivery = session.scalar(
            select(Delivery).where(
                Delivery.public_id == delivery_id,
                Delivery.application_id == principal.application_id,
                Delivery.environment == principal.environment,
            )
        )
        if delivery is None:
            raise ApiError(404, "resource_not_found", "The requested resource could not be found.")
        offers = session.scalars(
            select(DeliveryOffer)
            .where(
                DeliveryOffer.delivery_id == delivery.id,
                DeliveryOffer.application_id == principal.application_id,
                DeliveryOffer.environment == principal.environment,
            )
            .order_by(DeliveryOffer.offered_fare_minor.asc(), DeliveryOffer.created_at.asc())
        ).all()
        data = [
            {
                "id": offer.public_id,
                "external_offer_id": offer.external_offer_id,
                "courier_label": offer.courier_label,
                "courier_rating": float(offer.courier_rating)
                if offer.courier_rating is not None
                else None,
                "vehicle": offer.vehicle_summary,
                "offered_fare": offer.offered_fare_minor,
                "currency": offer.currency,
                "arrival_estimate_seconds": offer.arrival_estimate_seconds,
                "status": offer.status,
                "created_at": _timestamp(offer.created_at),
            }
            for offer in offers
        ]
    return jsonify(_collection("offers", data))
'''
marker = '\n\n@api.post("/guest-bookings/select-time")'
assert marker in t
t = t.replace(marker, route + marker, 1)

# --- Creating a delivery queues its dispatch. -----------------------------
old = '''                data = _delivery_data(delivery)
                emit_event(session, principal=principal, resource_type="delivery", resource_id=delivery.public_id, sequence=1, event_type="delivery.requested", data=_delivery_event_data(delivery))
                body_out = _response_body(data)'''
new = '''                data = _delivery_data(delivery)
                emit_event(session, principal=principal, resource_type="delivery", resource_id=delivery.public_id, sequence=1, event_type="delivery.requested", data=_delivery_event_data(delivery))
                schedule_job(
                    session,
                    principal=principal,
                    job_type="simulate_delivery_dispatch",
                    payload={
                        "delivery_id": delivery.public_id,
                        "expected_version": delivery.version,
                    },
                    dedupe_key=f"delivery:{delivery.public_id}:dispatch",
                    run_at=utcnow()
                    + timedelta(
                        seconds=int(
                            current_app.config.get("SIMULATION_DISPATCH_DELAY_SECONDS", 6)
                        )
                    ),
                )
                body_out = _response_body(data)'''
assert old in t
t = t.replace(old, new)
with io.open(p, "w", encoding="utf-8", newline="") as f:
    f.write(t)
print("ok")
