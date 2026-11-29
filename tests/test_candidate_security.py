"""Security behavior for the private candidate; only synthetic fixtures."""
import json
from unittest.mock import patch
from types import SimpleNamespace

from odoo.exceptions import AccessError, ValidationError
from odoo.service.model import get_public_method
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged

from ..controllers import liff_redirect
from ..controllers.liff_redirect import LiffRedirectController
from ..controllers import webhook
from ..models.line_auto_reply import _validate_regex_pattern

WRAPPERS = {
    'line.user': ('push_text', 'push_messages', 'push_flex'),
    'res.partner': ('push_to_line',),
    'line.bridge': ('notify_partner', 'notify_group'),
}
BAD_PATTERNS = ('a*a*a*a*a*a*b', '.*.*.*.*.*x', '(a?){40}a{40}',
                '(a+)+b', '(a|ab)+c', '(?=a+)+b', r'(a)\1', 'a{1,500}a{1,500}b')


@tagged('post_install', '-at_install', 'line_candidate', 'line_ci')
class TestCandidateLiffSecurity(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.employee = new_test_user(cls.env, login='candidate_line_employee', groups='base.group_user')
        cls.portal = new_test_user(cls.env, login='candidate_line_portal', groups='base.group_portal')
        cls.manager = new_test_user(cls.env, login='candidate_line_manager',
                                   groups='base.group_user,woow_line_base.group_line_manager')
        cls.line_user = cls.env['line.user'].create({
            'line_user_id': 'U' + 'c' * 32, 'display_name': 'Candidate',
        })
        cls.menu = cls.env['line.richmenu'].create({'name': 'Candidate menu'})

    def test_server_wrappers_are_blocked_at_rpc_dispatch(self):
        for user in (self.employee, self.portal, self.manager):
            for model, names in WRAPPERS.items():
                for name in names:
                    with self.subTest(user=user.login, method=name), self.assertRaises(AccessError):
                        get_public_method(self.env[model].with_user(user), name)

    def test_python_wrappers_still_call_service(self):
        service = type(self.env['line.api.service'])
        with patch.object(service, 'push', return_value=1) as push:
            self.assertEqual(self.line_user.with_user(self.employee).push_text('hello'), 1)
            self.assertEqual(self.line_user.with_user(self.employee).push_messages([{'type': 'text', 'text': 'hi'}]), 1)
            self.assertEqual(self.line_user.with_user(self.employee).push_flex('test', {'type': 'bubble'}), 1)
        self.assertEqual(push.call_count, 3)

    def test_push_button_requires_line_manager_before_service(self):
        service = type(self.env['line.api.service'])
        self.assertTrue(get_public_method(self.line_user, 'action_push_test'))
        with patch.object(service, 'push', return_value=1) as push:
            for user in (self.employee, self.portal):
                with self.assertRaises(AccessError):
                    self.line_user.with_user(user).action_push_test()
            push.assert_not_called()
            self.assertEqual(self.line_user.with_user(self.manager).action_push_test()['tag'], 'display_notification')
        push.assert_called_once()

    def test_richmenu_actions_deny_before_any_http(self):
        from odoo.addons.woow_line_base.models import line_api_service
        with patch.object(line_api_service, 'http_requests') as http:
            for user in (self.employee, self.portal):
                for name in ('action_clear_default', 'action_set_as_default', 'action_create_on_line',
                             'action_reupload_to_line', 'action_archive', 'action_preview', 'unlink'):
                    with self.subTest(method=name, user=user.login), self.assertRaises(AccessError):
                        getattr(self.menu.with_user(user), name)()
            self.assertEqual(http.mock_calls, [])

    def test_record_rule_is_checked_before_remote_clear(self):
        self.env['ir.rule'].create({
            'name': 'Candidate denies this richmenu',
            'model_id': self.env['ir.model']._get_id('line.richmenu'),
            'domain_force': "[('id', '!=', %d)]" % self.menu.id,
            'perm_read': False, 'perm_write': True, 'perm_create': False, 'perm_unlink': False,
        })
        service = type(self.env['line.api.service'])
        with patch.object(service, 'richmenu_clear_default') as clear:
            with self.assertRaises(AccessError):
                self.menu.with_user(self.manager).action_clear_default()
        clear.assert_not_called()

    def test_manager_can_clear_default(self):
        service = type(self.env['line.api.service'])
        with patch.object(service, 'richmenu_clear_default', return_value=True) as clear:
            self.assertTrue(self.menu.with_user(self.manager).action_clear_default())
        clear.assert_called_once()
        self.assertEqual(self.menu.state, 'uploaded')

    def test_alias_denies_employee_and_checks_parent_record(self):
        alias = self.env['line.richmenu.alias'].create({
            'alias_id': 'candidate-alias', 'richmenu_id': self.menu.id})
        api = type(self.env['line.api.service'])
        with patch.object(api, 'richmenu_create_alias') as create:
            with self.assertRaises(AccessError):
                alias.with_user(self.employee).action_create_on_line()
        create.assert_not_called()

    def test_tracking_cards_filter_group_fields_and_model_visibility(self):
        partner = self.employee.partner_id
        message = self.env['mail.message'].with_context(skip_line_notification=True).create({
            'model': 'res.partner', 'res_id': partner.id, 'body': 'Candidate tracking'})
        fields = self.env['ir.model.fields']
        ordinary = self.env['mail.tracking.value'].create({
            'mail_message_id': message.id, 'field_id': fields._get('res.partner', 'name').id,
            'old_value_char': 'Old candidate', 'new_value_char': 'New candidate'})
        secret = self.env['mail.tracking.value'].create({
            'mail_message_id': message.id, 'field_id': fields._get('line.liff.config', 'messaging_channel_secret').id,
            'old_value_char': 'candidate-private-old', 'new_value_char': 'candidate-private-new'})
        factory = self.env['line.flex.factory'].sudo()
        rows, _kind = factory._tracking_rows(message, partner)
        self.assertIn('New candidate', str(rows))
        self.assertNotIn('candidate-private', str(rows))
        record_type = type(self.env['res.partner'])
        with patch.object(record_type, '_track_filter_for_display', lambda record, values: values - ordinary):
            rows, _kind = factory._tracking_rows(message, partner)
        self.assertEqual(rows, [])
        self.assertTrue(secret.exists())

    def test_config_secrets_are_system_only_for_read_write_and_metadata(self):
        Config = self.env['line.liff.config']
        config = Config.create({'name': 'Candidate secrets', 'active': False,
                                'messaging_channel_secret': 'candidate-dummy-secret',
                                'messaging_access_token': 'candidate-dummy-token',
                                'login_channel_secret': 'candidate-dummy-login'})
        names = ('messaging_channel_secret', 'messaging_access_token', 'login_channel_secret')
        for name in names:
            self.assertNotIn(name, Config.with_user(self.manager).fields_get())
            with self.assertRaises(AccessError):
                config.with_user(self.manager).read([name])
            with self.assertRaises(AccessError):
                config.with_user(self.manager).write({name: 'other-dummy'})
            self.assertTrue(config.read([name])[0][name])
        config.with_user(self.manager).write({'shop_name': 'Normal edit'})
        self.assertEqual(config.shop_name, 'Normal edit')

    def test_archived_portal_is_not_recreated_even_if_email_changes(self):
        partner = self.env['res.partner'].create({'name': 'Archived candidate'})
        old_user = new_test_user(self.env, login='candidate_old_portal', groups='base.group_portal',
                                 partner_id=partner.id)
        old_user.active = False
        self.line_user.bind_partner(partner.id)
        controller = LiffRedirectController()
        with patch.object(liff_redirect, 'request', SimpleNamespace(env=self.env)) as req:
            found, blocked = controller._find_portal_user_for_partner(partner)
            self.assertFalse(found)
            self.assertTrue(blocked)
            with patch.object(controller, '_create_portal_user') as create:
                self.assertFalse(controller._ensure_portal_user(
                    self.line_user, {'email': 'changed-candidate@example.invalid'})[1])
            create.assert_not_called()
            self.assertFalse(controller._create_portal_user(partner, 'changed-candidate@example.invalid'))
        self.assertEqual(self.env['res.users'].with_context(active_test=False).search_count(
            [('partner_id', '=', partner.id)]), 1)

    def test_active_portal_and_existing_staff_member_persona_are_reused(self):
        controller = LiffRedirectController()
        with patch.object(liff_redirect, 'request', SimpleNamespace(env=self.env)) as req:
            found, blocked = controller._find_portal_user_for_partner(self.portal.partner_id)
            self.assertFalse(blocked)
            self.assertEqual(found, self.portal)
            staff_portal = new_test_user(self.env, login='candidate_staff_share', groups='base.group_portal',
                                         partner_id=self.employee.partner_id.id)
            self.assertTrue(staff_portal.share)
            found, blocked = controller._find_portal_user_for_partner(self.employee.partner_id)
            self.assertFalse(blocked)
            self.assertEqual(found, staff_portal)

    def test_polynomial_and_exponential_patterns_rejected_on_create_and_write(self):
        for pattern in BAD_PATTERNS:
            with self.subTest(pattern=pattern), self.assertRaises(ValidationError), self.cr.savepoint():
                self.env['line.auto.reply'].create({
                    'name': 'Candidate unsafe regex', 'keyword': pattern,
                    'match_type': 'regex', 'response_text': 'unused'})
        rule = self.env['line.auto.reply'].create({
            'name': 'Candidate regex', 'keyword': '^(預約|booking)',
            'match_type': 'regex', 'response_text': 'safe'})
        with self.assertRaises(ValidationError), self.cr.savepoint():
            rule.write({'keyword': BAD_PATTERNS[0]})
        self.assertEqual(rule.keyword, '^(預約|booking)')
        for good in ('^booking', r'^\d{2,4}$', '^hello.*$', '^(預約|booking)', '[a-z]+'):
            self.assertIsNone(_validate_regex_pattern(good), good)

    def test_legacy_polynomial_regex_skipped_before_search(self):
        self.env['line.auto.reply'].search([]).write({'active': False})
        rule = self.env['line.auto.reply'].create({
            'name': 'Candidate legacy', 'keyword': 'valid', 'match_type': 'regex', 'response_text': 'unused'})
        for pattern in BAD_PATTERNS[:3]:
            self.env.cr.execute('UPDATE line_auto_reply SET keyword = %s WHERE id = %s', (pattern, rule.id))
            rule.invalidate_recordset(['keyword'])
            with patch.object(webhook, 'request', SimpleNamespace(env=self.env)), patch.object(webhook.re, 'search') as search:
                self.assertFalse(webhook.LineWebhookController()._match_keyword('a' * 500))
            search.assert_not_called()


@tagged('post_install', '-at_install', 'line_candidate', 'line_ci')
class TestCandidatePushRpc(HttpCase):
    def test_portal_and_employee_cannot_dispatch_push_wrappers(self):
        for login, groups in (('candidate_rpc_portal', 'base.group_portal'),
                              ('candidate_rpc_employee', 'base.group_user')):
            new_test_user(self.env, login=login, password=login, groups=groups)
            self.authenticate(login, login)
            for model, methods in WRAPPERS.items():
                for method in methods:
                    payload = {'jsonrpc': '2.0', 'id': 1, 'method': 'call',
                               'params': {'model': model, 'method': method, 'args': [], 'kwargs': {}}}
                    response = self.url_open('/web/dataset/call_kw', data=json.dumps(payload),
                                             headers={'Content-Type': 'application/json'}).json()
                    self.assertNotIn('result', response)
                    self.assertEqual(response['error']['data']['name'], 'odoo.exceptions.AccessError')
