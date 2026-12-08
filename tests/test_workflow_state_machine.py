"""Batch 2: WorkflowOrchestrator + VisitWorkflowService alignment with VSM/Gatekeeper."""

import uuid
from unittest.mock import patch

import pytest
from flask import g

from app.shared.enums import VisitArchiveStatus, VisitState
from models.patient import Patient
from models.visit import Visit
from services.visit_state_machine_service import set_vsm_authorized
from services.workflow_orchestrator import WorkflowOrchestrator
from tests.tenant_context import ensure_default_test_tenant


def _complete_visit(visit):
    """Transition visit OPEN -> CHECKED_IN -> IN_PROGRESS -> COMPLETED via VSM."""
    WorkflowOrchestrator.transition(visit, VisitState.CHECKED_IN)
    WorkflowOrchestrator.transition(visit, VisitState.IN_PROGRESS)
    WorkflowOrchestrator.transition(visit, VisitState.COMPLETED)


@pytest.fixture(autouse=True)
def _no_bundle_limits(monkeypatch):
    monkeypatch.setattr(
        'app.shared.tenant_filter._check_bundle_limits_on_create',
        lambda *_a, **_k: None,
    )
    monkeypatch.setattr(
        'app.shared.tenant_filter._check_bundle_limits_on_update',
        lambda *_a, **_k: None,
    )


@pytest.fixture
def wf_visit(rollback_db, monkeypatch, app):
    monkeypatch.setattr(
        'app.shared.tenant_filter._is_tenant_bypass',
        lambda: True,
    )
    # Ensure a real tenant exists for the NOT NULL constraint, and bind
    # its id so auto_assign_tenant assigns it to the patient/visit records.
    tenant = ensure_default_test_tenant(app)
    g.tenant_id = tenant.id
    g.current_tenant = tenant
    g.tenant_slug = tenant.slug
    p = Patient(
        first_name='و', last_name='س', phone='050' + format(uuid.uuid4().int % 10**7, '07d')
    )
    rollback_db.session.add(p)
    rollback_db.session.commit()
    v = Visit(patient_id=p.id, status=VisitState.OPEN)
    rollback_db.session.add(v)
    rollback_db.session.commit()
    return v


class TestWorkflowOrchestrator:
    def test_clinical_transition_via_vsm(self, wf_visit):
        assert WorkflowOrchestrator.transition(wf_visit, VisitState.CHECKED_IN) is True
        assert wf_visit.status == VisitState.CHECKED_IN

    def test_invalid_transition_rejected(self, wf_visit):
        assert WorkflowOrchestrator.transition(wf_visit, VisitState.COMPLETED) is False

    def test_archive_delegates_to_gatekeeper(self, wf_visit):
        _complete_visit(wf_visit)
        with patch(
            'services.gatekeeper_service.GatekeeperService.archive_visit', return_value=(True, 'ok')
        ) as arch:
            ok = WorkflowOrchestrator.transition(wf_visit, VisitArchiveStatus.ARCHIVED, user_id=1)
        assert ok is True
        arch.assert_called_once_with(wf_visit.id, 1)

    def test_create_case_initializes_open(self, wf_visit):
        set_vsm_authorized(True)
        try:
            wf_visit.status = None
        finally:
            set_vsm_authorized(False)
        WorkflowOrchestrator.create_case(wf_visit, VisitState.OPEN)
        assert wf_visit.status == VisitState.OPEN

    def test_valid_transitions_from_open(self):
        assert VisitState.CHECKED_IN in WorkflowOrchestrator.valid_transitions(VisitState.OPEN)
