"""State-machine tests for the appointment workflow service.

LEAN: `can_transition` is pure (no DB). Stateful methods are exercised against
the centralized FakeSession so transitions and guards are verified without an
engine.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.modules.workflows.appointment import AppointmentService
from app.shared.enums import AppointmentWorkflowStatus as A

# ---------------------------------------------------------------------------
# Appointment transition matrix
# ---------------------------------------------------------------------------
_APPT_VALID = [
    (A.SCHEDULED, A.CONFIRMED),
    (A.SCHEDULED, A.CANCELLED),
    (A.CONFIRMED, A.CHECKED_IN),
    (A.CONFIRMED, A.CANCELLED),
    (A.CONFIRMED, A.NO_SHOW),
    (A.CHECKED_IN, A.IN_PROGRESS),
    (A.CHECKED_IN, A.CANCELLED),
    (A.IN_PROGRESS, A.DONE),
]
_APPT_INVALID = [
    (A.SCHEDULED, A.CHECKED_IN),
    (A.SCHEDULED, A.DONE),
    (A.CONFIRMED, A.DONE),
    (A.DONE, A.SCHEDULED),
    (A.CANCELLED, A.CONFIRMED),
    (A.NO_SHOW, A.CONFIRMED),
    (A.IN_PROGRESS, A.CANCELLED),
]


@pytest.mark.parametrize('current,target', _APPT_VALID)
def test_appointment_valid_transitions(current, target):
    assert AppointmentService.can_transition(current, target) is True


@pytest.mark.parametrize('current,target', _APPT_INVALID)
def test_appointment_invalid_transitions(current, target):
    assert AppointmentService.can_transition(current, target) is False


def test_appointment_transition_mutates_on_valid(patch_db_session):
    session = patch_db_session()
    appt = SimpleNamespace(status=A.SCHEDULED, updated_at=None)
    AppointmentService.transition(appt, A.CONFIRMED)
    assert appt.status == A.CONFIRMED
    assert appt.updated_at is not None
    assert appt in session.added


def test_appointment_transition_raises_on_invalid(patch_db_session):
    patch_db_session()
    appt = SimpleNamespace(status=A.DONE, updated_at=None)
    with pytest.raises(ValueError):
        AppointmentService.transition(appt, A.SCHEDULED)


@pytest.mark.parametrize('status', [A.CHECKED_IN, A.IN_PROGRESS, A.DONE])
def test_convert_to_visit_allowed_states(patch_db_session, status):
    session = patch_db_session()
    appt = SimpleNamespace(
        status=status,
        patient_id=1,
        doctor_id=2,
        department_id=3,
        id=10,
    )
    visit = AppointmentService.convert_to_visit(appt, created_by=99)
    assert visit.patient_id == 1
    assert appt.status == A.DONE
    assert visit in session.added


@pytest.mark.parametrize('status', [A.SCHEDULED, A.CONFIRMED, A.CANCELLED, A.NO_SHOW])
def test_convert_to_visit_blocked_states(patch_db_session, status):
    patch_db_session()
    appt = SimpleNamespace(status=status, patient_id=1, doctor_id=2, department_id=3, id=10)
    with pytest.raises(ValueError):
        AppointmentService.convert_to_visit(appt)
