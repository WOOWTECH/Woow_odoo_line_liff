"""B2: private Insight credentials retain caller config access checks."""
from datetime import timedelta
from unittest.mock import MagicMock, patch

from odoo.exceptions import AccessError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged('post_install', '-at_install', 'line_candidate', 'line_review_followup', 'line_ci')
class TestReviewInsightManager(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.manager = new_test_user(cls.env, login='line_insight_review_manager',
                                   groups='base.group_user,woow_line_base.group_line_manager')
        cls.env['line.liff.config'].search([('active', '=', True)]).write({'active': False})
        cls.config = cls.env['line.liff.config'].create({
            'name': 'Review Insight config', 'messaging_channel_id': 'review-insight-channel',
            'messaging_channel_secret': 'synthetic-insight-only',
        })
        cls.date = cls.env['line.insight.log']._tokyo_today() - timedelta(days=2)

    def test_non_system_manager_backfill_succeeds_with_transport_mocks(self):
        from odoo.addons.woow_line_base.models import line_api_service
        self.assertFalse(self.manager.has_group('base.group_system'))
        self.assertTrue(self.manager.has_group('woow_line_base.group_line_manager'))
        line_api_service._token_cache.clear()
        token = MagicMock(status_code=200)
        token.json.return_value = {'access_token': 'synthetic-insight-response', 'expires_in': 3600}

        def insight_response(url, **kwargs):
            self.assertEqual(kwargs['params']['date'], self.date.strftime('%Y%m%d'))
            response = MagicMock(status_code=200)
            if url.endswith('/insight/message/delivery'):
                response.json.return_value = {'status': 'ready', 'apiPush': 7, 'apiReply': 3}
            elif url.endswith('/insight/followers'):
                response.json.return_value = {'status': 'ready', 'followers': 9, 'targetedReaches': 8, 'blocks': 1}
            else:
                self.fail('Unexpected Insight endpoint')
            return response

        with patch.object(line_api_service.http_requests, 'post', return_value=token) as post, \
                patch.object(line_api_service.http_requests, 'get', side_effect=insight_response) as get:
            summaries = self.env['line.insight.log'].with_user(self.manager).backfill_insight(
                [self.date.isoformat()], config_ids=[self.config.id])
        self.assertEqual(len(summaries), 1)
        self.assertEqual(summaries[0]['fetch_state'], 'ready')
        self.assertTrue(summaries[0]['updated'])
        self.assertEqual(post.call_count, 1)
        self.assertEqual(get.call_count, 2)
        result = self.env['line.insight.log'].browse(summaries[0]['record_id'])
        self.assertEqual(result.delivery_push, 7)
        self.assertEqual(result.delivery_reply, 3)
        self.assertEqual(result.followers, 9)
        # Controlled private elevation must never grant the caller field access.
        config = self.config.with_user(self.manager)
        for field in ('messaging_channel_secret', 'messaging_access_token', 'login_channel_secret'):
            with self.subTest(field=field):
                self.assertNotIn(field, config.fields_get())
                with self.assertRaises(AccessError):
                    config.read([field])
                with self.assertRaises(AccessError):
                    config.write({field: 'synthetic-denied-change'})
                self.assertNotIn(field, summaries[0])

    def test_denied_config_record_is_rejected_before_http(self):
        from odoo.addons.woow_line_base.models import line_api_service
        self.env['ir.rule'].create({
            'name': 'Review denied Insight configuration',
            'model_id': self.env['ir.model']._get_id('line.liff.config'),
            'domain_force': "[('id', '!=', %d)]" % self.config.id,
            'perm_read': True, 'perm_write': False, 'perm_create': False, 'perm_unlink': False,
        })
        Log = self.env['line.insight.log'].with_user(self.manager)
        with patch.object(line_api_service, 'http_requests') as http:
            with self.assertRaises(ValidationError):
                Log.backfill_insight([self.date.isoformat()], config_ids=[self.config.id])
            # Also check the private credential boundary itself in the caller's
            # environment; AccessError must not be swallowed as a transport error.
            with self.assertRaises(AccessError):
                Log._call_insight_api(self.env['line.api.service'], 'get_insight_delivery',
                                      self.date.strftime('%Y%m%d'), self.config.with_user(self.manager),
                                      {'apiPush': 'delivery_push'}, 'delivery')
            self.assertEqual(http.mock_calls, [], 'Forbidden configuration must never reach HTTP')
