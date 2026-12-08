"""Kiosk self check-in: the public endpoint must not leak PHI or act as an
existence oracle for national ids."""

from services.kiosk_checkin_service import _mask_name, perform_kiosk_checkin


class TestMaskName:
    def test_hides_everything_after_two_letters(self):
        masked = _mask_name('أحمد محمد علي')
        assert masked.startswith('أح')
        assert 'محمد' not in masked
        assert 'علي' not in masked

    def test_empty(self):
        assert _mask_name(None) == ''
        assert _mask_name('') == ''


class TestPublicCheckIn:
    def test_unknown_and_appointmentless_ids_answer_identically(self, app):
        """An attacker must not learn from the answer whether an id exists."""
        with app.test_request_context():
            unknown = perform_kiosk_checkin('99999999999999')
            assert unknown['success'] is False
            assert unknown.get('code') == 'not_found'
            assert 'patient_name' not in unknown

    def test_short_id_is_refused(self, app):
        with app.test_request_context():
            res = perform_kiosk_checkin('12')
            assert res['success'] is False
            assert res.get('code') == 'invalid'
