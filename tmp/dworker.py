import io
p = r"C:\Users\HP\Desktop\Bolt\src\rideops\worker.py"
with io.open(p, encoding="utf-8") as f:
    t = f.read()

old = '''        elif job.job_type == "simulate_guest_notification":
            _run_guest_notification(engine, providers, job)'''
new = '''        elif job.job_type == "simulate_guest_notification":
            _run_guest_notification(engine, providers, job)
        elif job.job_type == "simulate_delivery_dispatch":
            _run_delivery_dispatch(engine, job)
        elif job.job_type == "simulate_delivery_negotiation_end":
            _run_delivery_negotiation_end(engine, job)
        elif job.job_type == "simulate_delivery_progress":
            _run_delivery_progress(engine, job)'''
assert old in t
t = t.replace(old, new)

handlers = '''

def _run_delivery_dispatch(engine, job: ClaimedJob) -> None:
    """Put the sender's offer live and collect the couriers' responses."""
    from rideops.delivery_dispatch import dispatch_delivery

    delivery_public_id = job.payload.get("delivery_id")
    if not isinstance(delivery_public_id, str):
        _dead_letter(engine, job, "invalid_job_payload")
        return
    session = Session(engine)
    try:
        with session.begin():
            outcome = dispatch_delivery(
                session,
                delivery_public_id=delivery_public_id,
                application_id=job.application_id,
                environment=job.environment,
            )
    finally:
        session.close()
    if outcome.state == "missing":
        _dead_letter(engine, job, "invalid_job_payload")
        return
    _schedule_delivery_negotiation_end(engine, job, delivery_public_id)
    _complete_job(engine, job)


def _schedule_delivery_negotiation_end(engine, job: ClaimedJob, delivery_public_id: str) -> None:
    """Queue the moment the offer stops attracting responses."""
    session = Session(engine)
    try:
        with session.begin():
            delivery = session.scalar(
                select(Delivery).where(
                    Delivery.public_id == delivery_public_id,
                    Delivery.application_id == job.application_id,
                    Delivery.environment == job.environment,
                )
            )
            if delivery is None:
                return
            window = int(_worker_config(engine).get("SIMULATION_OFFER_WINDOW_SECONDS", 120))
            schedule_job(
                session,
                principal=_ride_principal(delivery),
                job_type="simulate_delivery_negotiation_end",
                payload={"delivery_id": delivery.public_id},
                dedupe_key=f"delivery:{delivery.public_id}:negotiation-end",
                run_at=_now() + timedelta(seconds=window),
            )
    finally:
        session.close()


def _run_delivery_negotiation_end(engine, job: ClaimedJob) -> None:
    """The offer window closes and a courier takes the offered price."""
    from rideops.delivery_dispatch import close_negotiation

    delivery_public_id = job.payload.get("delivery_id")
    if not isinstance(delivery_public_id, str):
        _dead_letter(engine, job, "invalid_job_payload")
        return
    session = Session(engine)
    try:
        with session.begin():
            outcome = close_negotiation(
                session,
                delivery_public_id=delivery_public_id,
                application_id=job.application_id,
                environment=job.environment,
            )
    finally:
        session.close()
    if outcome.state == "assigned":
        _schedule_delivery_progress(engine, job, delivery_public_id)
    _complete_job(engine, job)


def _schedule_delivery_progress(engine, job: ClaimedJob, delivery_public_id: str) -> None:
    """Queue the next step of the delivery's journey."""
    session = Session(engine)
    try:
        with session.begin():
            delivery = session.scalar(
                select(Delivery).where(
                    Delivery.public_id == delivery_public_id,
                    Delivery.application_id == job.application_id,
                    Delivery.environment == job.environment,
                )
            )
            if delivery is None:
                return
            delay = int(_worker_config(engine).get("SIMULATION_PROGRESS_DELAY_SECONDS", 8))
            schedule_job(
                session,
                principal=_ride_principal(delivery),
                job_type="simulate_delivery_progress",
                payload={"delivery_id": delivery.public_id, "generation": delivery.event_sequence},
                dedupe_key=f"delivery:{delivery.public_id}:progress:{delivery.event_sequence}",
                run_at=_now() + timedelta(seconds=delay),
            )
    finally:
        session.close()


def _run_delivery_progress(engine, job: ClaimedJob) -> None:
    """Move a delivery one step further along its journey."""
    from rideops.delivery_dispatch import advance_delivery

    delivery_public_id = job.payload.get("delivery_id")
    if not isinstance(delivery_public_id, str):
        _dead_letter(engine, job, "invalid_job_payload")
        return
    session = Session(engine)
    try:
        with session.begin():
            result = advance_delivery(
                session,
                delivery_public_id=delivery_public_id,
                application_id=job.application_id,
                environment=job.environment,
            )
    finally:
        session.close()
    if result in {"courier_arriving_pickup", "in_transit", "awaiting_recipient"}:
        _schedule_delivery_progress(engine, job, delivery_public_id)
    _complete_job(engine, job)
'''
marker = "\n\ndef _run_retention(engine, job: ClaimedJob) -> None:"
assert marker in t
t = t.replace(marker, handlers + marker, 1)
with io.open(p, "w", encoding="utf-8", newline="") as f:
    f.write(t)
print("ok")
