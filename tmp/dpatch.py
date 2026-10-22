import io
p = r"C:\Users\HP\Desktop\Bolt\src\rideops\api.py"
with io.open(p, encoding="utf-8") as f:
    t = f.read()

old = '''                if body.get("status") != "cancelled":
                    raise ApiError(
                        422,
                        "unsupported_delivery_change",
                        "The only supported delivery change is cancellation.",
                        field="status",
                    )
                try:
                    validate_delivery_transition(DeliveryStatus(delivery.status), DeliveryStatus.CANCELLED, DeliveryActor.APP)
                except InvalidDeliveryTransition as error:
                    raise ApiError(409, "delivery_not_cancellable", str(error)) from error
                old_status = delivery.status
                now = utcnow()
                delivery.status, delivery.status_changed_at, delivery.updated_at = DeliveryStatus.CANCELLED.value, now, now
                delivery.version += 1
                delivery.event_sequence += 1
                session.add(DeliveryTransition(delivery_id=delivery.id, sequence=delivery.event_sequence, from_status=old_status, to_status=delivery.status, actor="app", occurred_at=now))
                data = _delivery_data(delivery)
                emit_event(session, principal=principal, resource_type="delivery", resource_id=delivery.public_id, sequence=delivery.event_sequence, event_type="delivery.cancelled", data=_delivery_event_data(delivery))
                body_out = _response_body(data)'''

new = '''                if body.get("status") == "cancelled":
                    try:
                        validate_delivery_transition(
                            DeliveryStatus(delivery.status),
                            DeliveryStatus.CANCELLED,
                            DeliveryActor.APP,
                        )
                    except InvalidDeliveryTransition as error:
                        raise ApiError(409, "delivery_not_cancellable", str(error)) from error
                    old_status = delivery.status
                    now = utcnow()
                    delivery.status, delivery.status_changed_at, delivery.updated_at = (
                        DeliveryStatus.CANCELLED.value,
                        now,
                        now,
                    )
                    delivery.version += 1
                    delivery.event_sequence += 1
                    delivery.dispatch_state = "cancelled"
                    session.add(
                        DeliveryTransition(
                            delivery_id=delivery.id,
                            sequence=delivery.event_sequence,
                            from_status=old_status,
                            to_status=delivery.status,
                            actor="app",
                            occurred_at=now,
                        )
                    )
                    emit_event(
                        session,
                        principal=principal,
                        resource_type="delivery",
                        resource_id=delivery.public_id,
                        sequence=delivery.event_sequence,
                        event_type="delivery.cancelled",
                        data=_delivery_event_data(delivery),
                    )
                elif body.get("accepted_offer_id"):
                    data = _accept_courier_offer(session, principal, delivery, body)
                elif body.get("offered_fare") is not None:
                    data = _reoffer_delivery(session, principal, delivery, body)
                else:
                    raise ApiError(
                        422,
                        "unsupported_delivery_change",
                        "A delivery can be cancelled, a courier can be accepted, "
                        "or a new offer can be made.",
                        field="status",
                    )
                body_out = _response_body(data)'''
assert old in t
t = t.replace(old, new)

# --- The helpers the route calls. -----------------------------------------
helper = '''

def _accept_courier_offer(session, principal, delivery, body) -> dict[str, Any]:
    """The sender accepts a courier's response."""
    from rideops.delivery_dispatch import accept_courier

    offer_public_id = _required_string(
        body.get("accepted_offer_id"), "accepted_offer_id", 64
    )
    offer = session.scalar(
        select(DeliveryOffer).where(
            DeliveryOffer.delivery_id == delivery.id,
            (DeliveryOffer.public_id == offer_public_id)
            | (DeliveryOffer.external_offer_id == offer_public_id),
        )
    )
    if offer is None:
        raise ApiError(404, "resource_not_found", "The requested resource could not be found.")
    if offer.status != "pending":
        raise ApiError(
            409, "delivery_offer_not_available", "That courier response is no longer available."
        )
    if DeliveryStatus(delivery.status) not in {
        DeliveryStatus.OFFERED,
        DeliveryStatus.COUNTERED,
    }:
        raise ApiError(
            409,
            "delivery_offer_not_acceptable",
            "A courier can only be chosen while the price is still being negotiated.",
        )
    accept_courier(session, delivery, offer)
    return _delivery_data(delivery)


def _reoffer_delivery(session, principal, delivery, body) -> dict[str, Any]:
    """The sender makes a new offer instead of accepting a counter-offer."""
    from rideops.delivery_dispatch import _transition  # local import: same package

    offered = body.get("offered_fare")
    if isinstance(offered, bool) or not isinstance(offered, int) or offered <= 0:
        raise ApiError(
            422,
            "invalid_field",
            "offered_fare must be a positive integer in minor currency units.",
            field="offered_fare",
        )
    if offered < delivery.recommended_fare_minor:
        raise ApiError(
            422,
            "offered_fare_below_recommended",
            "The offered fare must not be below the recommended minimum fare.",
            field="offered_fare",
        )
    if DeliveryStatus(delivery.status) not in {
        DeliveryStatus.OFFERED,
        DeliveryStatus.COUNTERED,
    }:
        raise ApiError(
            409,
            "delivery_offer_not_changeable",
            "The price cannot be changed once a courier has been chosen.",
        )
    now = utcnow()
    for offer in session.scalars(
        select(DeliveryOffer).where(
            DeliveryOffer.delivery_id == delivery.id,
            DeliveryOffer.status == "pending",
        )
    ).all():
        offer.status = "expired"
        offer.updated_at = now
    delivery.offered_fare_minor = offered
    delivery.version += 1
    delivery.event_sequence += 1
    delivery.updated_at = now
    if DeliveryStatus(delivery.status) is DeliveryStatus.COUNTERED:
        _transition(
            session, delivery, DeliveryStatus.OFFERED, DeliveryActor.APP
        )
    else:
        session.add(
            DeliveryTransition(
                delivery_id=delivery.id,
                sequence=delivery.event_sequence,
                from_status=DeliveryStatus.OFFERED.value,
                to_status=DeliveryStatus.OFFERED.value,
                actor="app",
                occurred_at=now,
            )
        )
        emit_event(
            session,
            principal=principal,
            resource_type="delivery",
            resource_id=delivery.public_id,
            sequence=delivery.event_sequence,
            event_type="delivery.offer_changed",
            data=_delivery_event_data(delivery),
        )
    return _delivery_data(delivery)
'''
marker = '\n\n@api.patch("/deliveries/<string:delivery_id>")'
assert marker in t
t = t.replace(marker, helper + marker, 1)
with io.open(p, "w", encoding="utf-8", newline="") as f:
    f.write(t)
print("ok")
