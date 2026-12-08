"""Regression test for the LabResult column-name fix.

A service read `result.result_value`, a field that does not exist on the
LabResult model; the fix maps onto the real column (value).
"""

from __future__ import annotations

from models.lab_request import LabResult
from services.fhir_service import FHIRService


class TestSerializeLabObservation:
    def test_real_lab_result_shape_does_not_crash(self, app, test_tenant):
        result = LabResult(
            tenant_id=test_tenant.id,
            request_id=1,
            patient_id=7,
            test_code='CBC',
            test_name='Hemoglobin',
            value='13.5',
            unit='g/dL',
            status='VALIDATED',
            is_critical=False,
        )
        observation = FHIRService.serialize_lab_observation(result)
        assert observation['resourceType'] == 'Observation'
        assert observation['valueQuantity']['value'] == '13.5'
        assert observation['valueQuantity']['unit'] == 'g/dL'
        assert observation['subject']['reference'] == 'Patient/7'

    def test_missing_value_omits_value_quantity(self, app, test_tenant):
        result = LabResult(
            tenant_id=test_tenant.id,
            request_id=1,
            patient_id=7,
            test_code='CBC',
            test_name='Hemoglobin',
            value=None,
            unit=None,
            status='PENDING',
            is_critical=False,
        )
        observation = FHIRService.serialize_lab_observation(result)
        assert 'valueQuantity' not in observation or observation.get('valueQuantity') is None
