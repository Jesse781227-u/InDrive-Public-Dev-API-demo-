from enum import StrEnum


class RideStatus(StrEnum):
    REQUESTED = "REQUESTED"
    FLEXIBLE_BOOKING_OPEN = "FLEXIBLE_BOOKING_OPEN"
    FLEXIBLE_TIME_SELECTED = "FLEXIBLE_TIME_SELECTED"
    SCHEDULED = "SCHEDULED"
    DISPATCH_WINDOW_OPEN = "DISPATCH_WINDOW_OPEN"
    OFFERED = "OFFERED"
    COUNTERED = "COUNTERED"
    SEARCHING = "SEARCHING"
    DRIVER_ASSIGNED = "DRIVER_ASSIGNED"
    DRIVER_ARRIVING = "DRIVER_ARRIVING"
    DRIVER_ARRIVED = "DRIVER_ARRIVED"
    TRIP_STARTED = "TRIP_STARTED"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"
    NO_DRIVERS_AVAILABLE = "NO_DRIVERS_AVAILABLE"
    FAILED = "FAILED"


class RideMode(StrEnum):
    ON_DEMAND = "on_demand"
    SCHEDULED = "scheduled"
    FLEXIBLE_DATE = "flexible_date"


class RideActor(StrEnum):
    APP = "app"
    GUEST_CAPABILITY = "guest_capability"
    SCHEDULER = "scheduler"
    LOCAL_WORKER = "local_worker"
    OPERATOR = "operator"
    DRIVER_DEVICE = "driver_device"
    SIMULATION = "simulation"
    SYSTEM = "system"


#: The order a ride passes through while it is dispatched, negotiated, and
#: driven. A ride that is further along can be advanced to a later state
#: without skipping the states in between, so the history stays complete.
RIDE_PROGRESS_CHAIN = (
    RideStatus.SEARCHING,
    RideStatus.OFFERED,
    RideStatus.COUNTERED,
    RideStatus.DRIVER_ASSIGNED,
    RideStatus.DRIVER_ARRIVING,
    RideStatus.DRIVER_ARRIVED,
    RideStatus.TRIP_STARTED,
    RideStatus.COMPLETED,
)


TERMINAL_RIDE_STATUSES = frozenset(
    {
        RideStatus.COMPLETED,
        RideStatus.CANCELLED,
        RideStatus.EXPIRED,
        RideStatus.NO_DRIVERS_AVAILABLE,
        RideStatus.FAILED,
    }
)

_MODE_STATES = {
    RideMode.ON_DEMAND: frozenset(
        {
            RideStatus.REQUESTED,
            RideStatus.OFFERED,
            RideStatus.COUNTERED,
            RideStatus.SEARCHING,
            RideStatus.DRIVER_ASSIGNED,
            RideStatus.DRIVER_ARRIVING,
            RideStatus.DRIVER_ARRIVED,
            RideStatus.TRIP_STARTED,
            RideStatus.COMPLETED,
            RideStatus.CANCELLED,
            RideStatus.NO_DRIVERS_AVAILABLE,
            RideStatus.FAILED,
        }
    ),
    RideMode.SCHEDULED: frozenset(
        {
            RideStatus.SCHEDULED,
            RideStatus.DISPATCH_WINDOW_OPEN,
            RideStatus.OFFERED,
            RideStatus.COUNTERED,
            RideStatus.SEARCHING,
            RideStatus.DRIVER_ASSIGNED,
            RideStatus.DRIVER_ARRIVING,
            RideStatus.DRIVER_ARRIVED,
            RideStatus.TRIP_STARTED,
            RideStatus.COMPLETED,
            RideStatus.CANCELLED,
            RideStatus.NO_DRIVERS_AVAILABLE,
            RideStatus.FAILED,
        }
    ),
    RideMode.FLEXIBLE_DATE: frozenset(
        {
            RideStatus.FLEXIBLE_BOOKING_OPEN,
            RideStatus.FLEXIBLE_TIME_SELECTED,
            RideStatus.SCHEDULED,
            RideStatus.DISPATCH_WINDOW_OPEN,
            RideStatus.OFFERED,
            RideStatus.COUNTERED,
            RideStatus.SEARCHING,
            RideStatus.DRIVER_ASSIGNED,
            RideStatus.DRIVER_ARRIVING,
            RideStatus.DRIVER_ARRIVED,
            RideStatus.TRIP_STARTED,
            *TERMINAL_RIDE_STATUSES,
        }
    ),
}

_APP_CANCELLABLE = frozenset(
    {
        RideStatus.REQUESTED,
        RideStatus.FLEXIBLE_BOOKING_OPEN,
        RideStatus.FLEXIBLE_TIME_SELECTED,
        RideStatus.SCHEDULED,
        RideStatus.DISPATCH_WINDOW_OPEN,
        RideStatus.OFFERED,
        RideStatus.COUNTERED,
        RideStatus.SEARCHING,
        RideStatus.DRIVER_ASSIGNED,
        RideStatus.DRIVER_ARRIVING,
        RideStatus.DRIVER_ARRIVED,
    }
)

_TRANSITIONS = {
    (RideStatus.REQUESTED, RideStatus.SEARCHING): (
        RideMode.ON_DEMAND,
        (RideActor.OPERATOR, RideActor.SIMULATION),
    ),
    (RideStatus.FLEXIBLE_BOOKING_OPEN, RideStatus.FLEXIBLE_TIME_SELECTED): (
        RideMode.FLEXIBLE_DATE,
        (RideActor.GUEST_CAPABILITY,),
    ),
    (RideStatus.FLEXIBLE_BOOKING_OPEN, RideStatus.EXPIRED): (
        RideMode.FLEXIBLE_DATE,
        (RideActor.SCHEDULER,),
    ),
    (RideStatus.FLEXIBLE_TIME_SELECTED, RideStatus.SCHEDULED): (
        RideMode.FLEXIBLE_DATE,
        (RideActor.SCHEDULER,),
    ),
    (RideStatus.SCHEDULED, RideStatus.DISPATCH_WINDOW_OPEN): (
        None,
        (RideActor.SCHEDULER, RideActor.SIMULATION),
    ),
    (RideStatus.DISPATCH_WINDOW_OPEN, RideStatus.SEARCHING): (
        None,
        (RideActor.OPERATOR, RideActor.SIMULATION),
    ),
    (RideStatus.SCHEDULED, RideStatus.SEARCHING): (
        None,
        (RideActor.OPERATOR, RideActor.SIMULATION),
    ),
    # The offer is live. Drivers may accept it, counter it, or decline it.
    (RideStatus.SEARCHING, RideStatus.OFFERED): (
        None,
        (RideActor.SIMULATION,),
    ),
    (RideStatus.OFFERED, RideStatus.COUNTERED): (
        None,
        (RideActor.SIMULATION,),
    ),
    (RideStatus.OFFERED, RideStatus.DRIVER_ASSIGNED): (
        None,
        (RideActor.SIMULATION,),
    ),
    # The requester accepted a driver's counter-offer.
    (RideStatus.COUNTERED, RideStatus.DRIVER_ASSIGNED): (
        None,
        (RideActor.APP, RideActor.SIMULATION),
    ),
    # The requester made a new offer instead of accepting a counter-offer.
    (RideStatus.COUNTERED, RideStatus.OFFERED): (
        None,
        (RideActor.APP,),
    ),
    (RideStatus.SEARCHING, RideStatus.DRIVER_ASSIGNED): (
        None,
        (RideActor.OPERATOR, RideActor.SIMULATION),
    ),
    (RideStatus.DRIVER_ASSIGNED, RideStatus.DRIVER_ARRIVING): (
        None,
        (RideActor.DRIVER_DEVICE, RideActor.SIMULATION),
    ),
    (RideStatus.DRIVER_ARRIVING, RideStatus.DRIVER_ARRIVED): (
        None,
        (RideActor.DRIVER_DEVICE, RideActor.SIMULATION),
    ),
    (RideStatus.DRIVER_ARRIVED, RideStatus.TRIP_STARTED): (
        None,
        (RideActor.DRIVER_DEVICE, RideActor.SIMULATION),
    ),
    (RideStatus.TRIP_STARTED, RideStatus.COMPLETED): (
        None,
        (RideActor.DRIVER_DEVICE, RideActor.SIMULATION),
    ),
    (RideStatus.OFFERED, RideStatus.NO_DRIVERS_AVAILABLE): (
        None,
        (RideActor.SIMULATION,),
    ),
    (RideStatus.COUNTERED, RideStatus.NO_DRIVERS_AVAILABLE): (
        None,
        (RideActor.SIMULATION,),
    ),
    (RideStatus.SEARCHING, RideStatus.NO_DRIVERS_AVAILABLE): (
        None,
        (RideActor.LOCAL_WORKER, RideActor.SIMULATION),
    ),
    (RideStatus.REQUESTED, RideStatus.NO_DRIVERS_AVAILABLE): (
        None,
        (RideActor.SIMULATION,),
    ),
    (RideStatus.SCHEDULED, RideStatus.NO_DRIVERS_AVAILABLE): (
        None,
        (RideActor.SIMULATION,),
    ),
    (RideStatus.DISPATCH_WINDOW_OPEN, RideStatus.NO_DRIVERS_AVAILABLE): (
        None,
        (RideActor.SIMULATION,),
    ),
}


class InvalidRideTransition(ValueError):
    pass


def initial_ride_status(mode: RideMode) -> RideStatus:
    return {
        RideMode.ON_DEMAND: RideStatus.REQUESTED,
        RideMode.SCHEDULED: RideStatus.SCHEDULED,
        RideMode.FLEXIBLE_DATE: RideStatus.FLEXIBLE_BOOKING_OPEN,
    }[mode]


def validate_ride_transition(
    mode: RideMode,
    current: RideStatus,
    target: RideStatus,
    actor: RideActor,
    *,
    reschedule: bool = False,
    permanent_failure: bool = False,
) -> None:
    if current not in _MODE_STATES[mode] or target not in _MODE_STATES[mode]:
        raise InvalidRideTransition("Ride state is not valid for this booking mode.")

    if current in TERMINAL_RIDE_STATUSES:
        raise InvalidRideTransition("Terminal rides cannot transition.")

    if target == RideStatus.CANCELLED:
        if actor not in (RideActor.APP, RideActor.SIMULATION) or current not in _APP_CANCELLABLE:
            raise InvalidRideTransition("Ride cancellation is not allowed in this state.")
        return

    if target == RideStatus.FAILED:
        if actor not in (RideActor.SYSTEM, RideActor.SIMULATION) or not permanent_failure:
            raise InvalidRideTransition(
                "Only a classified permanent system fault may fail a ride."
            )
        return

    if reschedule:
        allowed = (
            (current == RideStatus.SCHEDULED and target == RideStatus.SCHEDULED)
            or (
                mode == RideMode.FLEXIBLE_DATE
                and current == RideStatus.FLEXIBLE_BOOKING_OPEN
                and target == RideStatus.FLEXIBLE_BOOKING_OPEN
            )
            or (
                mode == RideMode.FLEXIBLE_DATE
                and current == RideStatus.FLEXIBLE_TIME_SELECTED
                and target == RideStatus.SCHEDULED
            )
            or (
                mode == RideMode.FLEXIBLE_DATE
                and current == RideStatus.SCHEDULED
                and target == RideStatus.SCHEDULED
            )
            or (
                mode == RideMode.FLEXIBLE_DATE
                and current == RideStatus.DISPATCH_WINDOW_OPEN
                and target == RideStatus.SCHEDULED
            )
        )
        if actor != RideActor.APP or not allowed:
            raise InvalidRideTransition("Ride rescheduling is not allowed in this state.")
        return

    rule = _TRANSITIONS.get((current, target))
    if rule is None:
        raise InvalidRideTransition("Ride transition is not allowed.")

    required_mode, allowed_actors = rule
    if actor not in allowed_actors or (required_mode is not None and mode != required_mode):
        raise InvalidRideTransition("Ride transition actor or booking mode is invalid.")
