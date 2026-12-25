# -*- coding: utf-8 -*-
"""員工聯絡人（同時掛著後台帳號與 LINE 入口帳號的聯絡人）在入口網站與重設密碼的行為。

  * 「我的帳號」頁面：入口帳號不能改這種聯絡人的名字和 Email（畫面提示改用後台），
    電話、地址照常可改；一般會員不受影響。
  * 這種聯絡人的 Email 被改掉時，寄安全通知到舊信箱（改 res.users 時 mail 模組
    本來就會寄，這裡不重複寄）。
  * 重設密碼：同一個聯絡人有兩個帳號時，重設連結帶上申請的那個帳號的登入名，
    送出後改的就是那個帳號（原生一律改 partner.user_ids[0]，可能改到 LINE 入口帳號）；
    用 Email 申請時寄給後台帳號，不會因為「兩個帳號同信箱」而失敗。
"""
import re
from unittest.mock import patch

from odoo import Command
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged

from .common import use_zh_tw

NOTICE_SUBJECT = '帳號安全通知：Email 已變更'
NO_MAIL = {'no_reset_password': True}


def _make_persona(env, staff, login, password=None):
    vals = {
        'login': login,
        'partner_id': staff.partner_id.id,
        'groups_id': [Command.set([env.ref('base.group_portal').id])],
    }
    if password:
        vals['password'] = password
    return env['res.users'].with_context(no_reset_password=True).create(vals)


@tagged('post_install', '-at_install', 'line_ci', 'line_staff_guard')
class TestStaffContactEmailNotice(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.staff = new_test_user(
            cls.env, context=NO_MAIL, login='notice-staff', groups='base.group_user',
            name='Notice Staff', email='notice.old@example.com')
        use_zh_tw(cls.env)
        cls.staff.partner_id.lang = 'zh_TW'
        cls.persona = _make_persona(cls.env, cls.staff, 'line-notice-staff')
        cls.member = new_test_user(
            cls.env, context=NO_MAIL, login='notice-member', groups='base.group_portal',
            name='Notice Member', email='member.old@example.com')

    def _mails_to(self, address):
        return self.env['mail.mail'].sudo().search([('email_to', 'ilike', address)])

    def test_contact_form_email_change_notifies_old_address(self):
        # 後台「聯絡人」表單改 Email（不經過 res.users）原本只留 chatter 追蹤
        self.staff.partner_id.write({'email': 'notice.new@example.com'})
        mails = self._mails_to('notice.old@example.com')
        self.assertEqual(len(mails), 1)
        self.assertEqual(mails.subject, NOTICE_SUBJECT)
        self.assertIn('notice.new@example.com', mails.body_html)
        self.assertFalse(self._mails_to('notice.new@example.com'))

    def test_user_form_email_change_notifies_once(self):
        # 改 res.users 的 Email：mail 模組已寄「Email Changed」通知，這裡不能再寄一封
        self.staff.write({'email': 'notice.new@example.com'})
        self.assertEqual(len(self._mails_to('notice.old@example.com')), 1)

    def test_member_email_change_sends_no_extra_notice(self):
        self.member.partner_id.write({'email': 'member.new@example.com'})
        self.assertFalse(self._mails_to('member.old@example.com'))

    def test_same_email_different_case_sends_no_notice(self):
        self.staff.partner_id.write({'email': 'Notice.Old@Example.com'})
        self.assertFalse(self._mails_to('notice.old@example.com'))


@tagged('post_install', '-at_install', 'line_ci', 'line_staff_guard')
class TestStaffContactPasswordReset(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # 登入名刻意讓 LINE 入口帳號排在前面（'line-…' < 'tina-…'），
        # 原生 auth_signup 取 partner.user_ids[0] 時就會挑到入口帳號
        cls.staff = new_test_user(
            cls.env, context=NO_MAIL, login='tina-staff', groups='base.group_user',
            name='Tina Staff', email='tina@example.com', password='Staff-pass-0001')
        cls.persona = _make_persona(cls.env, cls.staff, 'line-tina-staff', 'Persona-pass-0001')
        cls.partner = cls.staff.partner_id

    def _hashes(self, *users):
        self.env.flush_all()
        self.env.cr.execute('SELECT id, password FROM res_users WHERE id IN %s',
                            [tuple(u.id for u in users)])
        return dict(self.env.cr.fetchall())

    def _reset_mail_body(self, users):
        """寄出重設信，回傳信件內容。

        原生在 savepoint 裡建立並立刻寄出 mail.mail，離開時整段 rollback，
        所以要在 send() 當下把內容記下來（也就不會真的寄出）。
        """
        bodies = []

        def capture(mails, *args, **kwargs):
            bodies.extend(mails.mapped('body_html'))
            return True

        MailMail = type(self.env['mail.mail'])
        with patch.object(MailMail, 'send', autospec=True, side_effect=capture):
            users.action_reset_password()
        self.assertTrue(bodies)
        return bodies[-1]

    def _token(self):
        self.partner.sudo().signup_prepare(signup_type='reset')
        return self.partner.sudo()._generate_signup_token()

    def test_fixture_orders_persona_first(self):
        self.assertEqual(self.partner.user_ids[0], self.persona)

    def test_back_office_reset_mail_link_carries_its_login(self):
        body = self._reset_mail_body(self.staff)
        self.assertIn('/web/reset_password?', body)
        self.assertIn('login=tina-staff', body)

    def test_persona_reset_mail_link_carries_its_login(self):
        body = self._reset_mail_body(self.persona)
        self.assertIn('login=line-tina-staff', body)

    def test_single_account_reset_link_unchanged(self):
        solo = new_test_user(self.env, context=NO_MAIL, login='solo-staff', groups='base.group_user',
                             email='solo@example.com')
        body = self._reset_mail_body(solo)
        self.assertIn('/web/reset_password?', body)
        self.assertNotIn('login=', body)

    def test_reset_with_back_office_login_changes_back_office_password(self):
        token = self._token()
        before = self._hashes(self.staff, self.persona)
        login, _password = self.env['res.users'].sudo().signup(
            {'login': 'tina-staff', 'password': 'Brand-new-pass-0002'}, token)
        after = self._hashes(self.staff, self.persona)
        self.assertEqual(login, 'tina-staff')
        self.assertNotEqual(after[self.staff.id], before[self.staff.id], 'back-office password must change')
        self.assertEqual(after[self.persona.id], before[self.persona.id], 'LINE persona password must not change')

    def test_reset_with_persona_login_changes_persona_password(self):
        token = self._token()
        before = self._hashes(self.staff, self.persona)
        login, _password = self.env['res.users'].sudo().signup(
            {'login': 'line-tina-staff', 'password': 'Brand-new-pass-0003'}, token)
        after = self._hashes(self.staff, self.persona)
        self.assertEqual(login, 'line-tina-staff')
        self.assertEqual(after[self.staff.id], before[self.staff.id])
        self.assertNotEqual(after[self.persona.id], before[self.persona.id])

    def test_reset_with_login_of_other_partner_is_not_honoured(self):
        other = new_test_user(self.env, context=NO_MAIL, login='other-staff', groups='base.group_user',
                              email='other@example.com', password='Other-pass-0001')
        token = self._token()
        before = self._hashes(other)
        login, _password = self.env['res.users'].sudo().signup(
            {'login': other.login, 'password': 'Brand-new-pass-0004'}, token)
        self.assertIn(login, ('tina-staff', 'line-tina-staff'))
        self.assertEqual(self._hashes(other), before)

    def test_forgot_password_by_shared_email_targets_back_office_account(self):
        calls = []

        def record(users):
            calls.append(users.ids)
            return True

        Users = type(self.env['res.users'])
        with patch.object(Users, 'action_reset_password', autospec=True, side_effect=record):
            self.env['res.users'].sudo().reset_password('tina@example.com')
        self.assertEqual(calls, [[self.staff.id]])

    def test_forgot_password_still_rejects_two_people_with_one_email(self):
        new_test_user(self.env, context=NO_MAIL, login='twin-a', groups='base.group_portal', email='twin@example.com')
        new_test_user(self.env, context=NO_MAIL, login='twin-b', groups='base.group_portal', email='twin@example.com')
        with self.assertRaises(Exception):
            self.env['res.users'].sudo().reset_password('twin@example.com')


@tagged('post_install', '-at_install', 'line_ci', 'line_staff_guard')
class TestStaffContactResetPage(HttpCase):
    """走真的重設頁：連結帶登入名 → 頁面顯示它 → 送出後改的是那個帳號。"""

    def test_reset_page_changes_back_office_password(self):
        staff = new_test_user(
            self.env, context=NO_MAIL, login='page-staff', groups='base.group_user',
            name='Page Staff', email='page@example.com', password='Staff-pass-0005')
        persona = _make_persona(self.env, staff, 'line-page-staff', 'Persona-pass-0005')
        self.assertEqual(staff.partner_id.user_ids[0], persona)
        partner = staff.partner_id.sudo()
        partner.signup_prepare(signup_type='reset')
        url = partner.with_context(line_signup_login='page-staff', relative_url=True)._get_signup_url_for_action()[partner.id]
        self.assertIn('login=page-staff', url)
        page = self.url_open(url)
        self.assertEqual(page.status_code, 200)
        login_input = re.search(r'<input[^>]*name="login"[^>]*>', page.text)
        self.assertTrue(login_input, page.text[-3000:])
        self.assertIn('value="page-staff"', login_input.group(0))
        csrf = re.search(r'name="csrf_token" value="([^"]+)"', page.text).group(1)
        token = re.search(r'name="token" value="([^"]+)"', page.text).group(1)
        self.env.flush_all()
        self.env.cr.execute('SELECT id, password FROM res_users WHERE id IN %s', [(staff.id, persona.id)])
        before = dict(self.env.cr.fetchall())
        res = self.url_open('/web/reset_password', data={
            'csrf_token': csrf, 'token': token, 'login': 'page-staff',
            'password': 'Brand-new-pass-0005', 'confirm_password': 'Brand-new-pass-0005',
        }, allow_redirects=False)
        self.assertIn(res.status_code, (302, 303))
        self.env.invalidate_all()
        self.env.cr.execute('SELECT id, password FROM res_users WHERE id IN %s', [(staff.id, persona.id)])
        after = dict(self.env.cr.fetchall())
        self.assertNotEqual(after[staff.id], before[staff.id], 'back-office password must change')
        self.assertEqual(after[persona.id], before[persona.id], 'LINE persona password must not change')


@tagged('post_install', '-at_install', 'line_ci', 'line_staff_guard')
class TestStaffContactAccountForm(HttpCase):

    PERSONA_PASSWORD = 'Persona-pass-0004'
    MEMBER_PASSWORD = 'Member-pass-0004'

    def setUp(self):
        super().setUp()
        self.staff = new_test_user(
            self.env, context=NO_MAIL, login='form-staff', groups='base.group_user',
            name='Form Staff', email='form.staff@example.com')
        use_zh_tw(self.env)
        self.staff.partner_id.lang = 'zh_TW'
        self.persona = _make_persona(self.env, self.staff, 'line-form-staff', self.PERSONA_PASSWORD)
        self.member = new_test_user(
            self.env, context=NO_MAIL, login='form-member', groups='base.group_portal',
            name='Form Member', email='form.member@example.com', password=self.MEMBER_PASSWORD)
        self.member.partner_id.lang = 'zh_TW'

    def _post_account(self, login, password, **changes):
        self.authenticate(login, password)
        page = self.url_open('/my/account')
        self.assertEqual(page.status_code, 200)
        token = re.search(r'name="csrf_token" value="([^"]+)"', page.text).group(1)
        partner = self.env['res.users'].search([('login', '=', login)]).partner_id
        # 跟瀏覽器一樣把整張表單送出（原生驗證會讀 country_id）
        data = {
            'csrf_token': token,
            'name': partner.name,
            'email': partner.email,
            'phone': partner.phone or '',
            'company_name': partner.company_name or '',
            'vat': partner.vat or '',
            'street': partner.street or '',
            'city': partner.city or '',
            'zipcode': partner.zip or '',
            'country_id': str(partner.country_id.id) if partner.country_id else '',
            'state_id': str(partner.state_id.id) if partner.state_id else '',
        }
        data.update(changes)
        return self.url_open('/my/account', data=data, allow_redirects=False)

    def test_persona_form_shows_back_office_notice(self):
        self.authenticate('line-form-staff', self.PERSONA_PASSWORD)
        page = self.url_open('/my/account')
        self.assertIn('也是後台帳號', page.text)
        self.assertRegex(page.text, r'<input[^>]*name="email"[^>]*readonly')

    def test_persona_cannot_change_email_on_account_page(self):
        res = self._post_account('line-form-staff', self.PERSONA_PASSWORD, email='attacker@example.com')
        self.assertEqual(res.status_code, 200, 'form must be shown again with an error')
        self.assertIn('也是後台帳號', res.text)
        self.staff.invalidate_recordset()
        self.assertEqual(self.staff.email, 'form.staff@example.com')

    def test_persona_cannot_change_name_on_account_page(self):
        res = self._post_account('line-form-staff', self.PERSONA_PASSWORD, name='Someone Else')
        self.assertEqual(res.status_code, 200)
        self.staff.invalidate_recordset()
        self.assertEqual(self.staff.name, 'Form Staff')

    def test_persona_can_change_phone_on_account_page(self):
        res = self._post_account('line-form-staff', self.PERSONA_PASSWORD, phone='0912-000-111')
        self.assertIn(res.status_code, (302, 303))
        self.staff.partner_id.invalidate_recordset()
        self.assertEqual(self.staff.partner_id.phone, '0912-000-111')
        self.assertEqual(self.staff.email, 'form.staff@example.com')

    def test_member_can_change_email_on_account_page(self):
        res = self._post_account('form-member', self.MEMBER_PASSWORD, email='form.member.new@example.com')
        self.assertIn(res.status_code, (302, 303))
        self.member.partner_id.invalidate_recordset()
        self.assertEqual(self.member.partner_id.email, 'form.member.new@example.com')

    def test_member_form_has_no_notice(self):
        self.authenticate('form-member', self.MEMBER_PASSWORD)
        page = self.url_open('/my/account')
        self.assertNotIn('也是後台帳號', page.text)
