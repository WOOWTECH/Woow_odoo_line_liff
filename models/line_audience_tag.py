# -*- coding: utf-8 -*-
# woow_odoo_line_liff/models/line_audience_tag.py
# LINE Audience 分眾標籤 — Odoo tag + LINE Audience API 同步
import json
import logging

from odoo import api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


class LineAudienceTag(models.Model):
    """LINE 分眾標籤

    管理用戶分群（VIP、新客、員工等），
    可同步到 LINE Audience API 用於 narrowcast 精準推播。
    """
    _name = 'line.audience.tag'
    _description = 'LINE Audience Tag'
    _order = 'sequence, name'

    name = fields.Char('Tag Name', required=True)
    color = fields.Integer('Color', default=0)
    sequence = fields.Integer('Sequence', default=10)
    config_id = fields.Many2one(
        'line.liff.config', string='LINE Configuration',
        default=lambda self: self.env['line.liff.config']._get_default_config(),
    )
    line_audience_group_id = fields.Char(
        'LINE Audience Group ID', readonly=True,
        help='Audience group ID on the LINE platform, filled in automatically when syncing')
    user_ids = fields.Many2many(
        'line.user', 'line_audience_tag_user_rel',
        'tag_id', 'user_id', string='LINE User')
    user_count = fields.Integer(
        'User Count', compute='_compute_user_count', store=True)
    active = fields.Boolean('Active', default=True)
    description = fields.Text('Description')

    @api.depends('user_ids')
    def _compute_user_count(self):
        for rec in self:
            rec.user_count = len(rec.user_ids)

    def action_sync_to_line(self):
        """同步標籤內的用戶到 LINE Audience Group"""
        self.ensure_one()
        api = self.env['line.api.service']
        user_ids = self.user_ids.filtered(
            lambda u: u.is_follower and not u.is_blocked
            and u.notification_enabled and u.line_user_id
        ).mapped('line_user_id')
        if not user_ids:
            return self._notification(self.env._('No users to sync'), 'warning')

        old_group_id = self.line_audience_group_id
        group_id = api.audience_create(
            description=f'Odoo: {self.name}',
            user_ids=user_ids,
        )
        if group_id:
            # 新的建立成功後才刪除舊的（LINE 不支援替換全部用戶）；
            # 若先刪除，create 失敗會讓 tag 指向一個已不存在的 audience。
            leftover = None
            if old_group_id:
                ok, status_code, body = api.audience_delete_ex(int(old_group_id))
                if not ok and not self._audience_gone(status_code, body):
                    leftover = (old_group_id, self._line_error_text(status_code, body))
                    _logger.warning('Audience sync: old audience %s could not be deleted from LINE (%s)',
                                    old_group_id, leftover[1])
            self.write({'line_audience_group_id': str(group_id)})
            _logger.info('Audience synced: %s → %s (%d users)',
                         self.name, group_id, len(user_ids))
            if leftover:
                # 新名單已生效；舊名單還在 LINE 上，必須讓操作者知道編號才清得掉
                return self._notification(
                    self.env._(
                        '%(count)s users were synced to the LINE audience, but the old audience '
                        '%(audience)s could not be deleted from LINE (%(error)s). '
                        'Please delete it later in the LINE back office.',
                        count=len(user_ids), audience=leftover[0], error=leftover[1]), 'warning')
            return self._notification(
                self.env._('%(count)s users were synced to the LINE audience', count=len(user_ids)),
                'success')

        return self._notification(
            self.env._('Sync failed, please check the access token'), 'danger')

    def action_delete_from_line(self):
        """從 LINE 刪除 Audience Group

        只有 LINE 真的刪掉才清 group id：失敗時照樣清掉的話，audience 留在 LINE
        上、Odoo 卻再也指不到它（跟 H-8 的圖文選單孤兒同一類）。
        """
        self.ensure_one()
        message = self.env._('Deleted from LINE')
        if self.line_audience_group_id:
            ok, status_code, body = self.env['line.api.service'].audience_delete_ex(
                int(self.line_audience_group_id))
            if self._audience_gone(status_code, body):
                # LINE 上本來就沒有了：舊連結留著只會誤導，清掉即可
                message = self.env._(
                    'This audience no longer exists on LINE; the link in Odoo has been cleared')
            elif not ok:
                raise UserError(self.env._(
                    'Deleting the audience from LINE failed: %(error)s. The audience is still on '
                    'LINE and Odoo keeps its ID, so you can try again later.',
                    error=self._line_error_text(status_code, body)))
            self.write({'line_audience_group_id': False})
        return self._notification(message, 'success')

    @staticmethod
    def _audience_gone(status_code, body):
        """LINE 上已經沒有這份 audience 了嗎？

        LINE 對已不存在的 audience 回 400 {"message": "audience group not found"}
        （2026-09-12 komibright 實測），不是 404；其他 400（例如編號格式錯）
        仍然是真的失敗，不能當成已刪除。404 也一併視為不存在。
        """
        if status_code == 404:
            return True
        if status_code != 400 or not body:
            return False
        try:
            message = json.loads(body).get('message', '')
        except (ValueError, AttributeError, TypeError):
            message = body
        return 'not found' in str(message).lower()

    def _line_error_text(self, status_code, body):
        """把 LINE 的錯誤回應（通常是 {"message": "..."}）轉成一句話"""
        message = ''
        if body:
            try:
                message = json.loads(body).get('message', '')
            except (ValueError, AttributeError, TypeError):
                message = body
        if not status_code:
            return self.env._('Could not connect to LINE (%(error)s)',
                              error=message or self.env._('network error'))
        if message:
            return self.env._('LINE responded %(status)s: %(message)s',
                              status=status_code, message=message)
        return self.env._('LINE responded %(status)s', status=status_code)

    def _notification(self, message, ntype):
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {'title': 'LINE Audience', 'message': message,
                       'type': ntype, 'sticky': False},
        }
