import unittest

from rideops.delivery_states import (
    TERMINAL_DELIVERY_STATUSES,
    DeliveryActor,
    DeliveryStatus,
    InvalidDeliveryTransition,
    initial_delivery_status,
    validate_delivery_transition,
)
from rideops.ride_states import (
    TERMINAL_RIDE_STATUSES,
    RideActor,
    RideMode,
    RideStatus,
    InvalidRideTransition,
    initial_ride_status,
    validate_ride_transition,
)


class RideTransitionTests(unittest.TestCase):
    def test_each_booking_mode_has_an_explicit_initial_state(self):
        self.assertEqual(initial_ride_status(RideMode.ON_DEMAND), RideStatus.REQUESTED)
        self.assertEqual(
            initial_ride_status(RideMode.SCHEDULED),
            RideStatus.SCHEDULED,
        )
        self.assertEqual(
            initial_ride_status(RideMode.FLEXIBLE_DATE),
            RideStatus.FLEXIBLE_BOOKING_OPEN,
        )

    def test_dispatch_search_requires_operator_action_and_on_demand_mode(self):
        validate_ride_transition(
            RideMode.ON_DEMAND,
            RideStatus.REQUESTED,
            RideStatus.SEARCHING,
            RideActor.OPERATOR,
        )
        with self.assertRaises(InvalidRideTransition):
            validate_ride_transition(
                RideMode.SCHEDULED,
                RideStatus.REQUESTED,
                RideStatus.SEARCHING,
                RideActor.OPERATOR,
            )

    def test_assigned_driver_device_advances_only_the_ordered_lifecycle(self):
        validate_ride_transition(
            RideMode.ON_DEMAND,
            RideStatus.DRIVER_ASSIGNED,
            RideStatus.DRIVER_ARRIVING,
            RideActor.DRIVER_DEVICE,
        )
        with self.assertRaises(InvalidRideTransition):
            validate_ride_transition(
                RideMode.ON_DEMAND,
                RideStatus.DRIVER_ASSIGNED,
                RideStatus.COMPLETED,
                RideActor.DRIVER_DEVICE,
            )

    def test_flexible_guest_selection_is_capability_only(self):
        validate_ride_transition(
            RideMode.FLEXIBLE_DATE,
            RideStatus.FLEXIBLE_BOOKING_OPEN,
            RideStatus.FLEXIBLE_TIME_SELECTED,
            RideActor.GUEST_CAPABILITY,
        )
        with self.assertRaises(InvalidRideTransition):
            validate_ride_transition(
                RideMode.FLEXIBLE_DATE,
                RideStatus.FLEXIBLE_BOOKING_OPEN,
                RideStatus.FLEXIBLE_TIME_SELECTED,
                RideActor.APP,
            )

    def test_fixed_scheduled_ride_opens_dispatch_window(self):
        validate_ride_transition(
            RideMode.SCHEDULED,
            RideStatus.SCHEDULED,
            RideStatus.DISPATCH_WINDOW_OPEN,
            RideActor.SCHEDULER,
        )

    def test_rescheduling_is_state_preserving_and_app_only(self):
        validate_ride_transition(
            RideMode.SCHEDULED,
            RideStatus.SCHEDULED,
            RideStatus.SCHEDULED,
            RideActor.APP,
            reschedule=True,
        )
        with self.assertRaises(InvalidRideTransition):
            validate_ride_transition(
                RideMode.ON_DEMAND,
                RideStatus.SEARCHING,
                RideStatus.SEARCHING,
                RideActor.APP,
                reschedule=True,
            )

    def test_flexible_ride_reschedules_until_search_starts(self):
        for current, target in (
            (RideStatus.FLEXIBLE_TIME_SELECTED, RideStatus.SCHEDULED),
            (RideStatus.SCHEDULED, RideStatus.SCHEDULED),
            (RideStatus.DISPATCH_WINDOW_OPEN, RideStatus.SCHEDULED),
        ):
            with self.subTest(current=current):
                validate_ride_transition(
                    RideMode.FLEXIBLE_DATE,
                    current,
                    target,
                    RideActor.APP,
                    reschedule=True,
                )
        with self.assertRaises(InvalidRideTransition):
            validate_ride_transition(
                RideMode.FLEXIBLE_DATE,
                RideStatus.SEARCHING,
                RideStatus.SCHEDULED,
                RideActor.APP,
                reschedule=True,
            )

    def test_only_pre_trip_ride_states_are_cancellable_by_app(self):
        cancellable = {
            RideMode.ON_DEMAND: (RideStatus.REQUESTED, RideStatus.SEARCHING),
            RideMode.SCHEDULED: (
                RideStatus.SCHEDULED,
                RideStatus.DISPATCH_WINDOW_OPEN,
                RideStatus.SEARCHING,
                RideStatus.DRIVER_ASSIGNED,
                RideStatus.DRIVER_ARRIVING,
                RideStatus.DRIVER_ARRIVED,
            ),
            RideMode.FLEXIBLE_DATE: (
                RideStatus.FLEXIBLE_BOOKING_OPEN,
                RideStatus.FLEXIBLE_TIME_SELECTED,
                RideStatus.SCHEDULED,
                RideStatus.DISPATCH_WINDOW_OPEN,
                RideStatus.SEARCHING,
                RideStatus.DRIVER_ASSIGNED,
                RideStatus.DRIVER_ARRIVING,
                RideStatus.DRIVER_ARRIVED,
            ),
        }
        for mode, statuses in cancellable.items():
            for status in statuses:
                validate_ride_transition(
                    mode,
                    status,
                    RideStatus.CANCELLED,
                    RideActor.APP,
                )
        with self.assertRaises(InvalidRideTransition):
            validate_ride_transition(
                RideMode.ON_DEMAND,
                RideStatus.TRIP_STARTED,
                RideStatus.CANCELLED,
                RideActor.APP,
            )

    def test_mode_state_invariant_rejects_impossible_combinations(self):
        invalid_cases = (
            (RideMode.ON_DEMAND, RideStatus.SCHEDULED, RideStatus.CANCELLED, RideActor.APP),
            (RideMode.ON_DEMAND, RideStatus.REQUESTED, RideStatus.EXPIRED, RideActor.SCHEDULER),
            (RideMode.SCHEDULED, RideStatus.REQUESTED, RideStatus.SEARCHING, RideActor.LOCAL_WORKER),
            (RideMode.FLEXIBLE_DATE, RideStatus.REQUESTED, RideStatus.SEARCHING, RideActor.LOCAL_WORKER),
            (RideMode.ON_DEMAND, RideStatus.FLEXIBLE_BOOKING_OPEN, RideStatus.CANCELLED, RideActor.APP),
            (RideMode.SCHEDULED, RideStatus.SCHEDULED, RideStatus.FLEXIBLE_TIME_SELECTED, RideActor.APP),
        )
        for mode, current, target, actor in invalid_cases:
            with self.subTest(mode=mode, current=current), self.assertRaises(InvalidRideTransition):
                validate_ride_transition(mode, current, target, actor)

    def test_terminal_ride_states_reject_all_transitions(self):
        for status in TERMINAL_RIDE_STATUSES:
            with self.subTest(status=status), self.assertRaises(InvalidRideTransition):
                validate_ride_transition(
                    RideMode.ON_DEMAND,
                    status,
                    RideStatus.FAILED,
                    RideActor.SYSTEM,
                    permanent_failure=True,
                )

    def test_transient_ride_fault_cannot_become_terminal_failure(self):
        with self.assertRaises(InvalidRideTransition):
            validate_ride_transition(
                RideMode.ON_DEMAND,
                RideStatus.SEARCHING,
                RideStatus.FAILED,
                RideActor.SYSTEM,
            )
        validate_ride_transition(
            RideMode.ON_DEMAND,
            RideStatus.SEARCHING,
            RideStatus.FAILED,
            RideActor.SYSTEM,
            permanent_failure=True,
        )


class DeliveryTransitionTests(unittest.TestCase):
    def test_delivery_creation_starts_in_requested(self):
        self.assertEqual(initial_delivery_status(), DeliveryStatus.REQUESTED)

    def test_delivery_lifecycle_contains_distinct_handoff_steps(self):
        edges = (
            (DeliveryStatus.REQUESTED, DeliveryStatus.SEARCHING, DeliveryActor.SIMULATION),
            (DeliveryStatus.SEARCHING, DeliveryStatus.OFFERED, DeliveryActor.SIMULATION),
            (DeliveryStatus.OFFERED, DeliveryStatus.COUNTERED, DeliveryActor.SIMULATION),
            (DeliveryStatus.OFFERED, DeliveryStatus.COURIER_ASSIGNED, DeliveryActor.APP),
            (DeliveryStatus.COUNTERED, DeliveryStatus.COURIER_ASSIGNED, DeliveryActor.APP),
            (DeliveryStatus.COURIER_ASSIGNED, DeliveryStatus.COURIER_ARRIVING_PICKUP, DeliveryActor.SIMULATION),
            (DeliveryStatus.COURIER_ARRIVING_PICKUP, DeliveryStatus.COURIER_ARRIVED_PICKUP, DeliveryActor.SIMULATION),
            (DeliveryStatus.COURIER_ARRIVED_PICKUP, DeliveryStatus.AWAITING_SENDER_HANDOFF, DeliveryActor.SIMULATION),
            (DeliveryStatus.AWAITING_SENDER_HANDOFF, DeliveryStatus.PARCEL_PICKED_UP, DeliveryActor.SIMULATION),
            (DeliveryStatus.PARCEL_PICKED_UP, DeliveryStatus.IN_TRANSIT, DeliveryActor.SIMULATION),
            (DeliveryStatus.IN_TRANSIT, DeliveryStatus.COURIER_ARRIVED_DROPOFF, DeliveryActor.SIMULATION),
            (DeliveryStatus.COURIER_ARRIVED_DROPOFF, DeliveryStatus.AWAITING_RECIPIENT, DeliveryActor.SIMULATION),
            (DeliveryStatus.AWAITING_RECIPIENT, DeliveryStatus.DELIVERED, DeliveryActor.SIMULATION),
        )
        for current, target, actor in edges:
            validate_delivery_transition(current, target, actor)

    def test_the_requester_chooses_the_courier(self):
        validate_delivery_transition(
            DeliveryStatus.COUNTERED,
            DeliveryStatus.COURIER_ASSIGNED,
            DeliveryActor.APP,
        )
        validate_delivery_transition(
            DeliveryStatus.COUNTERED,
            DeliveryStatus.OFFERED,
            DeliveryActor.APP,
        )

    def test_a_courier_cannot_be_chosen_outside_the_negotiation(self):
        with self.assertRaises(InvalidDeliveryTransition):
            validate_delivery_transition(
                DeliveryStatus.IN_TRANSIT,
                DeliveryStatus.COURIER_ASSIGNED,
                DeliveryActor.APP,
            )

    def test_failed_handoff_is_terminal(self):
        validate_delivery_transition(
            DeliveryStatus.AWAITING_RECIPIENT,
            DeliveryStatus.DELIVERY_FAILED,
            DeliveryActor.LOCAL_WORKER,
        )
        self.assertIn(DeliveryStatus.DELIVERY_FAILED, TERMINAL_DELIVERY_STATUSES)

    def test_cancellation_stops_at_parcel_pickup(self):
        validate_delivery_transition(
            DeliveryStatus.AWAITING_SENDER_HANDOFF,
            DeliveryStatus.CANCELLED,
            DeliveryActor.APP,
        )
        with self.assertRaises(InvalidDeliveryTransition):
            validate_delivery_transition(
                DeliveryStatus.PARCEL_PICKED_UP,
                DeliveryStatus.CANCELLED,
                DeliveryActor.APP,
            )

    def test_terminal_delivery_states_reject_all_transitions(self):
        for status in TERMINAL_DELIVERY_STATUSES:
            with self.subTest(status=status), self.assertRaises(InvalidDeliveryTransition):
                validate_delivery_transition(
                    status,
                    DeliveryStatus.FAILED,
                    DeliveryActor.SYSTEM,
                    permanent_failure=True,
                )

    def test_transient_delivery_fault_cannot_become_terminal_failure(self):
        with self.assertRaises(InvalidDeliveryTransition):
            validate_delivery_transition(
                DeliveryStatus.IN_TRANSIT,
                DeliveryStatus.FAILED,
                DeliveryActor.SYSTEM,
            )
        validate_delivery_transition(
            DeliveryStatus.IN_TRANSIT,
            DeliveryStatus.FAILED,
            DeliveryActor.SYSTEM,
            permanent_failure=True,
        )


if __name__ == "__main__":
    unittest.main()
