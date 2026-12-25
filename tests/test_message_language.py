# -*- coding: utf-8 -*-
"""The language of text that leaves Odoo for a LINE user.

Webhooks, crons and public LIFF pages run without a back-end user, so their
environment has no language (or English). The module's source text is English;
without an explicit language every LINE customer of a zh_TW site would start
receiving English. These tests run the outgoing paths in such an environment
and compare the result with the exact Chinese text sent by 18.0.3.5.7, the last
version with Chinese written in the source.
"""
import base64
import hashlib
import hmac
import json
from datetime import datetime
from unittest.mock import MagicMock, patch

from odoo.tests import HttpCase, TransactionCase, tagged

from .common import use_zh_tw

SECRET = 'language_test_secret'
MOCK_POST = 'odoo.addons.woow_line_base.models.line_api_service.http_requests.post'
MOCK_SEND = 'odoo.addons.mail.models.mail_mail.MailMail.send'


def _texts(node):
    """Every text a LINE user reads in a Flex message, in display order."""
    if isinstance(node, list):
        return [text for item in node for text in _texts(item)]
    if not isinstance(node, dict):
        return []
    found = [node[key] for key in ('text', 'label') if isinstance(node.get(key), str)]
    for key in ('header', 'body', 'footer', 'contents', 'action'):
        found += _texts(node.get(key))
    return found


class LanguageCase:

    def _setup_site(self):
        use_zh_tw(self.env)
        # The hard case: English is active next to zh_TW, and nobody ever
        # changed the language of the company contact.
        self.env['res.lang']._activate_lang('en_US')
        self.env.company.partner_id.lang = 'en_US'
        if 'website' in self.env:
            self.env['website'].search([]).default_lang_id = self.env.ref('base.lang_en')
        ICP = self.env['ir.config_parameter'].sudo()
        ICP.set_param('web.base.url', 'https://example.com')
        ICP.set_param('woow_line_base.messaging_channel_secret', SECRET)
        ICP.set_param('woow_line_base.messaging_access_token', 'test_token')
        ICP.set_param('woow_odoo_line_liff.liff_id_member', '')
        ICP.set_param('woow_odoo_line_liff.liff_id_news', '')
        ICP.set_param('woow_odoo_line_liff.shop_name', 'Mark Studio')
        self.no_user_env = self.env(context={})

    def _line_user(self, key, lang=None, **vals):
        partner = self.env['res.partner'].create({'name': f'Customer {key}', 'lang': lang}) if lang else None
        return self.env['line.user'].create({
            'line_user_id': 'U' + key * 32, 'display_name': f'Customer {key}',
            'partner_id': partner.id if partner else False, 'is_follower': True,
            'is_blocked': False, 'notification_enabled': True, **vals})


@tagged('post_install', '-at_install', 'line_ci', 'line_language')
class TestMessageLanguageRule(LanguageCase, TransactionCase):

    def setUp(self):
        super().setUp()
        self._setup_site()
        self.bridge = self.no_user_env['line.bridge']

    def test_contact_language_wins(self):
        self.assertEqual(self.bridge._get_message_lang(self._line_user('1', 'zh_TW')), 'zh_TW')
        english = self._line_user('2', 'en_US')
        self.assertEqual(self.bridge._get_message_lang(english), 'en_US')
        self.assertEqual(self.bridge._get_message_lang(english.partner_id), 'en_US')

    def test_inactive_contact_language_is_ignored(self):
        """A database created in zh_TW has no active English at all."""
        line_user = self._line_user('2', 'en_US')
        Lang = type(self.env['res.lang'])
        with patch.object(Lang, '_get_code', lambda lang, code: code if code == 'zh_TW' else False):
            for recipient in (line_user, line_user.partner_id, None):
                self.assertEqual(self.bridge._get_message_lang(recipient), 'zh_TW')

    def test_line_user_without_contact_uses_the_line_preference(self):
        self.assertEqual(self.bridge._get_message_lang(self._line_user('3')), 'zh_TW')
        self.assertEqual(self.bridge._get_message_lang(
            self._line_user('4', preferred_lang='en_US')), 'en_US')
        # Japanese is a possible preference, but not an active language here
        japanese = self.env['res.lang']._lang_get('ja_JP')
        if not japanese:
            self.assertEqual(self.bridge._get_message_lang(
                self._line_user('5', preferred_lang='ja_JP')), 'zh_TW')

    def test_contact_without_language_uses_the_site(self):
        line_user = self._line_user('6', 'zh_TW')
        line_user.partner_id.lang = False
        self.assertEqual(self.bridge._get_message_lang(line_user.partner_id), 'zh_TW')

    def test_no_recipient_never_falls_back_to_english_while_zh_tw_is_active(self):
        for nobody in (None, self.env['line.user'], self.env['res.partner']):
            self.assertEqual(self.bridge._get_message_lang(nobody), 'zh_TW')

    def test_english_only_site_gets_english(self):
        Lang = type(self.env['res.lang'])
        with patch.object(Lang, '_get_code', lambda lang, code: code if code == 'en_US' else False):
            self.assertEqual(self.bridge._get_message_lang(None), 'en_US')
            self.assertEqual(self.bridge._get_message_lang(self._line_user('7')), 'en_US')

    def test_recipient_beats_the_language_chosen_by_the_caller(self):
        chinese = self.bridge._with_message_lang(self.bridge, self._line_user('8', 'zh_TW'))
        self.assertEqual(chinese._with_message_lang(chinese).env.lang, 'zh_TW')
        english = self._line_user('9', 'en_US')
        self.assertEqual(chinese._with_message_lang(chinese, english).env.lang, 'en_US')
        in_english = self.bridge._with_message_lang(self.bridge, english)
        self.assertEqual(in_english._with_message_lang(in_english).env.lang, 'en_US',
                         'builders called without a recipient keep the chosen language')


@tagged('post_install', '-at_install', 'line_ci', 'line_language')
class TestOutgoingTextIsUnchanged(LanguageCase, TransactionCase):

    def setUp(self):
        super().setUp()
        self._setup_site()
        self.tmpl = self.no_user_env['line.flex.template']
        self.customer = self._line_user('a', 'zh_TW')

    def _booking(self):
        booking = MagicMock()
        booking.id = 7
        booking.name = 'APT00007'
        booking.write_date = datetime(2026, 11, 4, 8, 30)
        booking.start_datetime = datetime(2026, 6, 4, 6, 30)
        booking.appointment_type_id.name = 'Massage'
        booking.partner_id = self.customer.partner_id
        return booking

    def _pushed(self, post, uid):
        return [m for call in post.call_args_list if (call.kwargs.get('json') or {}).get('to') == uid
                for m in call.kwargs['json']['messages']]

    def test_welcome(self):
        self.assertEqual(_texts(self.tmpl.build_welcome('Amy')), [
            '歡迎來到Mark Studio', 'Amy 您好！',
            '感謝您加入我們的 LINE 好友！\n點擊下方按鈕開始使用服務。', '立即預約', '我的帳戶'])
        self.assertIn('您好！', _texts(self.tmpl.build_welcome()))

    def test_booking_cards(self):
        booking = self._booking()
        self.assertEqual(_texts(self.tmpl.build_booking_confirmed(booking)), [
            '預約確認', 'APT00007', '表單', 'Massage', '階段', '草稿 → 已確認',
            '時間', '2026/11/04 16:30', '查看詳情'])
        self.assertEqual(_texts(self.tmpl.build_booking_cancelled(booking, reason='x')), [
            '預約已取消', 'APT00007', '表單', 'Massage', '階段', '已確認 → 已取消',
            '時間', '2026/11/04 16:30', '原因', 'x', '查看詳情'])
        self.assertEqual(_texts(self.tmpl.build_booking_reminder(booking, hours_before=24)), [
            '預約提醒', '您的預約將在 24 小時後開始', '預約編號', 'APT00007', '服務', 'Massage',
            '時間', '2026/06/04 (四) 14:30', '地點', 'Mark Studio', '取消預約'])
        self.assertEqual(_texts(self.tmpl.build_booking_payment_required(booking, 'https://pay')), [
            '待付款通知', '您的預約需要完成付款', '預約編號', 'APT00007', '服務', 'Massage',
            '時間', '2026/06/04 (四) 14:30', '立即付款', '取消預約'])
        booking.start_datetime = None
        self.assertIn('(未指定) ', _texts(self.tmpl.build_booking_reminder(booking)))

    def test_booking_card_follows_the_contact(self):
        booking = self._booking()
        booking.partner_id = self._line_user('b', 'en_US').partner_id
        self.assertEqual(_texts(self.tmpl.build_booking_confirmed(booking)), [
            'Booking Confirmed', 'APT00007', 'Form', 'Massage', 'Stage', 'Draft → Confirmed',
            'Time', '2026/11/04 16:30', 'View Details'])

    def test_news_push_uses_the_site_language_not_the_operators(self):
        news = self.env['line.news'].create({'title': 'Summer sale', 'state': 'published'})
        with patch(MOCK_POST, return_value=MagicMock(status_code=200, text='{}')) as post:
            result = news.with_context(lang='en_US').action_push_to_line()
        message = post.call_args.kwargs['json']['messages'][0]
        self.assertEqual(message['altText'], '最新消息 - Summer sale')
        self.assertEqual(_texts(message['contents']),
                         ['最新消息', 'Summer sale', 'Mark Studio', '閱讀全文'])
        self.assertEqual(result['params']['message'],
                         'Pushed to all friends via Everyone (Broadcast) (push no. 1)')
        with patch(MOCK_POST, return_value=MagicMock(status_code=200, text='{}')):
            result = news.with_context(lang='zh_TW').action_push_to_line()
        self.assertEqual(result['params']['message'],
                         '已透過全員推播 (Broadcast)推播給所有好友（第 2 次）')

    def test_test_message_and_fallback_alt_text(self):
        english = self._line_user('c', 'en_US')
        partners = self.customer.partner_id + english.partner_id
        with patch(MOCK_POST, return_value=MagicMock(status_code=200, text='{}')) as post:
            for line_user in self.customer + english:
                line_user.with_context(lang='en_US').action_push_test()
            for partner in partners.with_env(self.no_user_env):
                self.no_user_env['line.bridge'].notify_partner(partner, {'type': 'bubble'})
                partner.push_to_line({'type': 'bubble'})
        self.assertEqual([m.get('text') or m['altText'] for m in self._pushed(post, self.customer.line_user_id)],
                         ['這是測試訊息', '通知', '通知'])
        self.assertEqual([m.get('text') or m['altText'] for m in self._pushed(post, english.line_user_id)],
                         ['This is a test message', 'Notification', 'Notification'])

    def test_notification_card_is_written_per_recipient(self):
        """One message to two contacts: each reads the card in their language."""
        self.env['ir.config_parameter'].sudo().set_param('woow_line_base.auto_line_notify', 'True')
        english = self._line_user('d', 'en_US')
        record = self.env['res.partner'].create({'name': 'ACME'})
        with patch(MOCK_POST, return_value=MagicMock(status_code=200, text='{}')) as post:
            record.with_context(lang=None).message_post(
                body='hello', partner_ids=(self.customer.partner_id + english.partner_id).ids)
        [card] = self._pushed(post, self.customer.line_user_id)
        texts = _texts(card['contents'])
        model_zh = self.env['ir.model'].with_context(lang='zh_TW')._get('res.partner').name
        self.assertEqual(card['altText'], f'您有一則新通知 - {model_zh} - ACME')
        self.assertEqual(texts[:3], [
            '您有一則新通知', f'{model_zh} - ACME', '您有一則新訊息，請點「查看詳情」查看內容'])
        self.assertEqual(texts[-1], '查看詳情')
        [card] = self._pushed(post, english.line_user_id)
        self.assertEqual(_texts(card['contents'])[2],
                         'You have a new message. Tap "View Details" to read it.')

    def test_calendar_card(self):
        if 'calendar.event' not in self.env:
            self.skipTest('calendar is not installed in this database')
        factory = self.no_user_env['line.bridge']._with_message_lang(self.no_user_env['line.flex.factory'])
        partner = self.customer.partner_id
        partner.tz = 'Asia/Taipei'
        event = self.env['calendar.event'].with_context(skip_line_notification=True).create({
            'name': 'Massage', 'start': '2099-09-15 08:00:00', 'stop': '2099-09-15 09:00:00',
            'event_tz': 'Asia/Taipei', 'location': 'Taipei', 'partner_ids': [(6, 0, partner.ids)]})
        self.assertEqual(factory._summarize_calendar_event(event, partner), (
            '活動邀請 9/15（二）16:00', 'Massage',
            [('時間', '9/15（二）16:00–17:00'), ('地點', 'Taipei')], 'info'))
        event.with_context(skip_line_notification=True).write({
            'allday': True, 'start_date': '2099-09-15', 'stop_date': '2099-09-15'})
        self.assertEqual(factory._summarize_calendar_event(event, partner)[2][0],
                         ('時間', '9/15（二） 全天'))

    def test_bind_confirmation_mail(self):
        contact = self.env['res.partner'].create(
            {'name': 'Amy Chen', 'email': 'amy.chen@example.com', 'lang': 'zh_TW'})
        line_user = self._line_user('e')
        with patch(MOCK_SEND, autospec=True, return_value=True):
            self.assertTrue(line_user.with_env(self.no_user_env)._request_bind_confirmation(contact)[0])
        mail = self.env['mail.mail'].search([('email_to', '=', 'amy.chen@example.com')])
        self.assertEqual(mail.subject, '確認綁定 LINE 帳號')
        body = ' '.join(mail.body_html.split())
        for text in ('Amy Chen 您好：', 'LINE 使用者「Customer e」要求把 LINE 帳號綁定到您的會員資料。',
                     '若是您本人操作，請在 30 分鐘內點下面的連結，並在開啟的頁面按「確認綁定」。',
                     '確認綁定 LINE 帳號</a>', '若不是您本人操作，請忽略這封信，您的資料不會有任何變動。'):
            self.assertIn(text, body)

    def test_customer_facing_defaults_use_the_site_language(self):
        """An administrator with an English interface sets up a zh_TW site."""
        env = self.env(context={'lang': 'en_US'})
        self.assertEqual(env['line.richmenu'].new({}).chat_bar_text, '選單')
        self.assertEqual(env['line.liff.config'].new({}).richmenu_contact_text,
                         '歡迎直接傳訊息給我們，將由專人為您服務！')
        rules = env['line.auto.reply']
        self.assertEqual(rules._seed_text('booking'), '預約')
        self.assertEqual(rules._seed_text('phone_reply'), '{shop_name} 電話：{shop_phone}')


@tagged('post_install', '-at_install', 'line_ci', 'line_language')
class TestOutgoingTextOverHttp(LanguageCase, HttpCase):

    def setUp(self):
        super().setUp()
        self._setup_site()
        self.customer = self._line_user('f', 'zh_TW')
        self.english = self._line_user('9', 'en_US')

    def _deliver(self, *events):
        body = json.dumps({'events': [dict({'replyToken': 'token', 'timestamp': 0}, **event)
                                      for event in events]}).encode()
        signature = base64.b64encode(hmac.new(SECRET.encode(), body, hashlib.sha256).digest()).decode()
        sent = []
        Api = type(self.env['line.api.service'])
        with patch.object(Api, 'reply', lambda api, token, messages, *a, **k: sent.append(messages[0]) or True), \
                patch.object(Api, 'get_profile', return_value=None):
            response = self.url_open('/line/webhook', data=body, headers={
                'Content-Type': 'application/json', 'X-Line-Signature': signature})
        self.assertEqual(response.status_code, 200)
        return sent

    def _postback(self, line_user, data):
        return {'type': 'postback', 'postback': {'data': data},
                'source': {'type': 'user', 'userId': line_user.line_user_id}}

    def test_postback_replies(self):
        ICP = self.env['ir.config_parameter'].sudo()
        ICP.set_param('woow_odoo_line_liff.richmenu_contact_text', '')
        ICP.set_param('woow_odoo_line_liff.rebook_path', '/liff/redirect/book')
        ICP.set_param('woow_odoo_line_liff.shop_address', 'No. 1')
        ICP.set_param('woow_odoo_line_liff.shop_phone', '02-1')
        ICP.set_param('woow_odoo_line_liff.shop_opening_hours', '9-18')
        ICP.set_param('woow_odoo_line_liff.shop_latitude', '25.0330')
        ICP.set_param('woow_odoo_line_liff.shop_longitude', '121.5654')
        base = 'https://example.com'
        maps = 'https://www.google.com/maps/dir/?api=1&destination=25.033,121.5654'
        expected = {
            'action=richmenu&target=contact': '歡迎直接傳訊息給我們，將由專人為您服務！',
            'action=richmenu&target=book': f'請點擊連結前往立即預約：\n{base}/liff/redirect/book',
            'action=richmenu&target=my-bookings': f'請點擊連結前往我的預約：\n{base}/liff/redirect/my-bookings',
            'action=richmenu&target=news': f'請點擊連結前往最新消息：\n{base}/liff/news',
            'action=richmenu&target=locations': (
                f'店家位置：Mark Studio\n地址：No. 1\n電話：02-1\n營業時間：9-18\nGoogle 地圖導航：\n{maps}'),
            'action=rebook': f'請點擊連結重新預約：\n{base}/liff/redirect/book',
            'action=navigate': f'Google 地圖導航：\n{maps}',
        }
        sent = self._deliver(*(self._postback(self.customer, data) for data in expected))
        self.assertEqual([message['text'] for message in sent], list(expected.values()))

    def test_each_event_of_a_delivery_uses_its_own_sender(self):
        data = 'action=richmenu&target=news'
        sent = self._deliver(self._postback(self.english, data), self._postback(self.customer, data),
                             self._postback(self.english, data))
        self.assertEqual([message['text'].splitlines()[0] for message in sent], [
            'Tap the link to open Latest News:', '請點擊連結前往最新消息：', 'Tap the link to open Latest News:'])

    def test_welcome_of_a_new_friend(self):
        [message] = self._deliver({'type': 'follow', 'source': {'type': 'user', 'userId': 'U' + '7' * 32}})
        self.assertEqual(message['altText'], '歡迎來到Mark Studio')
        self.assertEqual(_texts(message['contents'])[0], '歡迎來到Mark Studio')
        self.assertEqual(_texts(message['contents'])[-2:], ['立即預約', '我的帳戶'])

    def _page(self, url, **kwargs):
        return self.url_open(url, **kwargs).content.decode()  # /liff/news sends no charset

    def test_public_liff_pages(self):
        self.env['line.news'].search([]).unlink()
        for headers in ({}, {'Accept-Language': 'en-US'}):
            page = self._page('/liff/news', headers=headers)
            self.assertIn('<title>最新消息 | Mark Studio</title>', page)
            self.assertIn('Mark Studio — 最新消息</div>', page)
            self.assertIn('目前沒有最新消息', page)
            page = self._page('/liff/redirect/home', headers=headers)
            self.assertIn('>正在登入中...</p>', page)
            shown = json.dumps('登入失敗'), json.dumps('LIFF ID 未設定'), json.dumps('正在驗證身份...')
            for text in shown:
                self.assertIn(text, page)
        news = self.env['line.news'].create({'title': 'Summer sale', 'state': 'published'})
        self.assertIn('&larr; 返回列表</a>', self._page(f'/liff/news?article_id={news.id}'))
        expired = self._page('/liff/redirect/home', data={'id_token': 'x', 'login_state': 'y'})
        self.assertEqual(expired, '登入驗證已過期，請關閉此頁後重新點選 LINE 選單。')
        self.assertEqual(self.url_open('/api/line/me', data='{}').json()['message'], '缺少 ID Token')
