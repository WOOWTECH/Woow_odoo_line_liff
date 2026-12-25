# -*- coding: utf-8 -*-
# woow_odoo_line_liff/models/line_news.py
# 最新消息 Model — 供 LIFF 頁面和 LINE 推播使用
import json
import logging

from odoo import api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


class LineNews(models.Model):
    """最新消息

    在後台撰寫文章，確認後可在 LIFF 新聞頁顯示，
    也可推播 Flex Message 給 LINE 好友。
    支援三種推播方式：Broadcast（全員）、Multicast（批量指定）、Push（逐一）。
    """
    _name = 'line.news'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _description = 'Latest News'
    _order = 'published_date desc, create_date desc'
    _rec_name = 'title'

    config_id = fields.Many2one(
        'line.liff.config', string='LINE Configuration',
        default=lambda self: self.env['line.liff.config']._get_default_config())
    title = fields.Char(string='Title', required=True)
    summary = fields.Text(string='Summary', help='Short summary shown on the list page')
    body = fields.Html(string='Content', sanitize=True)
    image = fields.Binary(string='Cover Image', attachment=True)
    card_url = fields.Char(
        string='Read More URL',
        help='Link of the "Read More" button on the LINE Flex card (filled in on creation, can be changed)',
    )
    published_date = fields.Date(string='Published Date', default=fields.Date.today)
    author_id = fields.Many2one(
        'res.users', string='Author',
        default=lambda self: self.env.user,
    )
    state = fields.Selection([
        ('draft', 'Draft'),
        ('published', 'Published'),
    ], string='Status', default='draft', required=True, tracking=True, index=True)
    is_published = fields.Boolean(
        string='Published', compute='_compute_is_published', store=True, index=True,
    )

    # ── 推播設定 ──
    push_method = fields.Selection([
        ('broadcast', 'Everyone (Broadcast)'),
        ('multicast', 'Selected Users (Multicast)'),
        ('push', 'One by One (Push)'),
        ('narrowcast', 'Targeted (Narrowcast)'),
    ], string='Push Method', default='broadcast',
        help='Broadcast: send to all friends (60 times/hour)\n'
             'Multicast: send to selected users in batches (200 times/second, 500 users each)\n'
             'Push: send to selected users one by one (200 times/second)\n'
             'Narrowcast: targeted push by audience tag (60 times/hour)')
    push_target_ids = fields.Many2many(
        'line.user', string='Push Recipients',
        domain=[('is_follower', '=', True), ('is_blocked', '=', False)],
        help='Recipients in Multicast / Push mode. Leave empty to send to all current followers.')
    push_audience_tag_ids = fields.Many2many(
        'line.audience.tag', string='Audience Tags',
        help='Target audience groups in Narrowcast mode')

    line_push_count = fields.Integer(string='LINE Push Count', default=0)
    line_last_push = fields.Datetime(string='Last Push Time', readonly=True)
    line_last_push_method = fields.Char(string='Last Push Method', readonly=True)
    line_last_push_sent = fields.Integer(string='Last Push Recipients', readonly=True)
    quota_display = fields.Char(
        string='Quota Usage', compute='_compute_quota_display')

    def _compute_quota_display(self):
        """即時查詢 LINE 配額"""
        api = self.env['line.api.service']
        cache = {}
        for rec in self:
            config = rec.config_id
            if not config:
                rec.quota_display = ''
                continue
            key = config.id
            if key not in cache:
                quota = api.get_quota() or {}
                consumption = api.get_quota_consumption() or {}
                total = quota.get('value', 0)
                used = consumption.get('totalUsage', 0)
                if total:
                    cache[key] = self.env._(
                        '%(used)s / %(total)s messages (%(left)s left)',
                        used=used, total=total, left=total - used)
                else:
                    cache[key] = self.env._('%(used)s messages used (no limit)', used=used)
            rec.quota_display = cache[key]

    @api.depends('state')
    def _compute_is_published(self):
        for rec in self:
            rec.is_published = rec.state == 'published'

    @api.constrains('push_method', 'push_audience_tag_ids')
    def _check_narrowcast_requires_tags(self):
        """B-6：narrowcast 沒有指定分眾標籤時，LINE 規格是 recipient 與 filter
        皆省略 = 發給該帳號全部好友，等同變相 broadcast。存檔階段就擋掉，
        不要等到按下推播才發現。"""
        for rec in self:
            if rec.push_method == 'narrowcast' and not rec.push_audience_tag_ids:
                raise UserError(self.env._(
                    'A targeted push (Narrowcast) needs at least one audience tag.'))

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        base_url = self.env['ir.config_parameter'].sudo().get_param(
            'web.base.url', '')
        for rec in records:
            if not rec.card_url:
                rec.card_url = f'{base_url}/liff/news?article_id={rec.id}'
        return records

    def action_publish(self):
        """確認發佈文章"""
        self.write({'state': 'published', 'published_date': fields.Date.today()})

    def action_draft(self):
        """退回草稿"""
        self.write({'state': 'draft'})

    # ------------------------------------------------------------------
    # 推播
    # ------------------------------------------------------------------

    def action_push_to_line(self):
        """推播文章到 LINE 好友"""
        self.ensure_one()
        if self.state != 'published':
            return self._push_notification(
                self.env._('Please publish the article before pushing it'), 'warning')

        try:
            # One card for every recipient: site language, not the operator's
            template = self.env['line.bridge']._with_message_lang(self.env['line.flex.template'])
            flex = template.build_news_card(self)
            messages = [{
                'type': 'flex',
                'altText': template.env._('Latest News - %(title)s', title=self.title),
                'contents': flex,
            }]

            method = self.push_method or 'broadcast'
            success, sent_count, actual_method, error_detail = self._execute_push(messages, method)

            if not success:
                if error_detail:
                    msg = self.env._('Push failed: %(error)s', error=error_detail)
                else:
                    msg = self.env._(
                        'Push failed: the LINE API returned an error. Please check the access '
                        'token or use Multicast instead')
                return self._push_notification(msg, 'danger')

            self.write({
                'line_push_count': self.line_push_count + 1,
                'line_last_push': fields.Datetime.now(),
                'line_last_push_method': actual_method,
                'line_last_push_sent': sent_count,
            })

            method_label = dict(self._fields['push_method']._description_selection(self.env)).get(
                actual_method, actual_method)
            if actual_method == 'narrowcast':
                # 精準推播只送給分眾名單（_execute_push 用第一個已同步的標籤），
                # 不能沿用全員推播的「推播給所有好友」
                audience = self.push_audience_tag_ids.filtered('line_audience_group_id')[:1]
                msg = self.env._(
                    'Sent as a targeted push (audience: %(audience)s, push no. %(count)s)',
                    audience=audience.name, count=self.line_push_count)
            elif sent_count:
                msg = self.env._(
                    'Pushed to %(sent)s friends via %(method)s (push no. %(count)s)',
                    sent=sent_count, method=method_label, count=self.line_push_count)
            else:
                msg = self.env._(
                    'Pushed to all friends via %(method)s (push no. %(count)s)',
                    method=method_label, count=self.line_push_count)

            return self._push_notification(msg, 'success')

        except Exception:
            _logger.exception('LINE news push failed: %s', self.title)
            return self._push_notification(
                self.env._('Push failed, please check the system log'), 'danger')

    def _execute_push(self, messages, method):
        """執行推播，回傳 (success, sent_count, actual_method, error_detail)

        H-2：只有 429（配額受限）才降級到 Multicast。逾時（LINE 可能已受理）
        或其他 4xx/5xx 一律視為不確定/失敗狀態，直接回報，絕不自動降級——
        降級等於用 Multicast 把同一則訊息再送一次，讓好友收到兩次。
        error_detail 只在失敗時有值，供 UI 顯示原因。
        """
        api = self.env['line.api.service']
        PushLog = self.env['line.push.log'].sudo()

        # ── Broadcast ──
        if method == 'broadcast':
            ok, status_code, body = api.broadcast_ex(messages)
            self._log_push(PushLog, 'broadcast', messages, status_code, body, ok)
            if ok:
                return True, 0, 'broadcast', None
            if status_code != 429:
                _logger.warning(
                    'Broadcast failed (%s), no automatic fallback to avoid duplicate delivery: %s — %s',
                    status_code, self.title, body)
                return False, 0, 'broadcast', self._line_response_text(status_code, body)
            # 降級到 multicast
            _logger.info('Broadcast limited (429), falling back to Multicast: %s', self.title)
            method = 'multicast'

        # 取得推播目標
        targets = self._get_push_targets()
        if not targets:
            _logger.warning('Push without target users: %s', self.title)
            return False, 0, method, self.env._('No matching push recipients')

        # ── Multicast ──
        if method == 'multicast':
            uids = [lu.line_user_id for lu in targets]
            ok, status_code, body = api.multicast_ex(uids, messages)
            self._log_push(PushLog, 'multicast', messages, status_code, body, ok)
            if ok:
                return True, len(uids), 'multicast', None
            return False, 0, 'multicast', self._line_response_text(status_code, body)

        # ── Narrowcast（精準推播）──
        if method == 'narrowcast':
            recipient = None
            if self.push_audience_tag_ids:
                # 確保所有 tag 都已同步到 LINE
                for tag in self.push_audience_tag_ids:
                    if not tag.line_audience_group_id:
                        tag.action_sync_to_line()
                # 用第一個 tag 的 audience group（LINE narrowcast 一次只能指定一個）
                synced = self.push_audience_tag_ids.filtered('line_audience_group_id')
                if synced:
                    recipient = {
                        'type': 'audience',
                        'audienceGroupId': int(synced[0].line_audience_group_id),
                    }
            if recipient is None:
                # B-6: LINE 規格中 recipient（與 filter）皆省略 = 發給該帳號全部好友。
                # 標籤沒同步成功（action_sync_to_line 失敗，或本來就沒指定）時
                # 絕不可以送出，否則會在「精準推播」的外衣下變成全員群發。
                _logger.warning(
                    'Narrowcast without a valid recipient (audience tag not synced or not set), '
                    'push aborted to avoid sending to everyone: %s', self.title)
                return False, 0, 'narrowcast', self.env._('Audience tag not synced or not set')
            request_id = api.narrowcast(messages, recipient=recipient)
            if request_id:
                self._log_push(PushLog, 'narrowcast', messages, 200, request_id, True)
                return True, 0, 'narrowcast', None
            return False, 0, 'narrowcast', self.env._('The LINE narrowcast call failed')

        # ── Push（逐一）──
        sent_ids = api.push(targets, messages)
        if sent_ids:
            return True, len(sent_ids), 'push', None
        return False, 0, 'push', self.env._('All individual pushes failed')

    def _line_response_text(self, status_code, body):
        return self.env._('LINE responded %(status)s: %(message)s', status=status_code, message=body)

    def _get_push_targets(self):
        """取得推播目標 line.user recordset"""
        if self.push_target_ids:
            return self.push_target_ids.filtered(
                lambda lu: lu.is_follower and not lu.is_blocked and lu.notification_enabled)
        return self.env['line.user'].sudo().search([
            ('is_follower', '=', True),
            ('is_blocked', '=', False),
            ('notification_enabled', '=', True),
        ])

    def _log_push(self, PushLog, method, messages, status_code, body, success):
        """記錄一次推播嘗試（broadcast/multicast/narrowcast 各自呼叫一次）

        H-2：以前 broadcast 失敗一律硬編 429、成功一律硬編 200（因為
        broadcast()/multicast() 只回傳 bool），且失敗的 broadcast 從不寫入
        記錄。現在改用 *_ex()，狀態碼與 body 都是 LINE 的真實回應。
        """
        PushLog.create({
            'config_id': self.config_id.id if self.config_id else False,
            'messages': json.dumps(messages, ensure_ascii=False),
            'status_code': status_code,
            'response_body': f'[{method}] {body}' if body else f'[{method}]',
            'success': success,
        })

    def _push_notification(self, message, ntype):
        """回傳 display_notification client action"""
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': self.env._('LINE Push'),
                'message': message,
                'type': ntype,
                'sticky': ntype == 'danger',
            },
        }
