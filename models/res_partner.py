# -*- coding: utf-8 -*-
# woow_odoo_line_liff/models/res_partner.py
# Bridge 擴充 res.partner：has_line_bound 計算欄位 + push_to_line 快捷方法
# + 員工聯絡人 Email 變更通知、重設密碼連結帶上要改的帳號
import logging
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from odoo import api, fields, models

_logger = logging.getLogger(__name__)


class ResPartner(models.Model):
    _inherit = 'res.partner'

    # line_user_ids 已在 woow_line_base 定義，不重複宣告

    has_line_bound = fields.Boolean(
        string='LINE Linked',
        compute='_compute_has_line_bound',
        store=True,
        help='Whether at least one following LINE account is linked',
    )

    @api.depends('line_user_ids', 'line_user_ids.is_follower')
    def _compute_has_line_bound(self):
        # 也檢查 mail.guest 的 line_partner_id（livechat 綁定）
        has_guest_model = (
            'mail.guest' in self.env
            and hasattr(self.env['mail.guest'], 'line_partner_id')
        )
        guest_partner_ids = set()
        if has_guest_model and self.ids:
            guests = self.env['mail.guest'].sudo().search([
                ('line_partner_id', 'in', self.ids),
                ('line_user_id', '!=', False),
            ])
            guest_partner_ids = set(guests.mapped('line_partner_id').ids)

        for partner in self:
            via_line_user = bool(
                partner.line_user_ids.filtered(lambda lu: lu.is_follower)
            )
            via_guest = partner.id in guest_partner_ids
            partner.has_line_bound = via_line_user or via_guest

    # ------------------------------------------------------------------
    # 員工聯絡人（同時掛著後台帳號與 LINE 入口帳號）
    # ------------------------------------------------------------------

    def write(self, vals):
        notices = []
        if 'email' in vals and not self.env.context.get('line_skip_staff_email_notice'):
            for partner in self:
                if (partner.email and partner._line_staff_identity_changes({'email': vals['email']})
                        and partner._line_is_staff_partner()):
                    notices.append((partner, partner.email))
        res = super().write(vals)
        for partner, old_email in notices:
            partner._line_notify_staff_email_change(old_email)
        return res

    def _line_notify_staff_email_change(self, old_email):
        """員工聯絡人的 Email 被改掉：寄安全通知到舊信箱。

        改 res.users 的 Email 時 mail 模組本來就會寄（res.users.write 會帶
        line_skip_staff_email_notice，這裡不重寄）；直接改聯絡人原本只留 chatter 追蹤，
        後台帳號的主人不會知道重設密碼的信箱已經換掉。寄不出去不影響存檔。
        """
        self.ensure_one()
        user = self.sudo().with_context(active_test=False).user_ids.filtered(
            lambda u: not u.share)[:1]
        if not user:
            return
        try:
            with self.env.cr.savepoint():
                user = self.env['line.bridge']._with_message_lang(user, self)
                user._notify_security_setting_update(
                    user.env._('Account security notice: email changed'),
                    user.env._('The email of your account was changed from %(old)s to %(new)s. '
                               'If you did not do this, please contact the administrator immediately.',
                               old=old_email, new=self.email or user.env._('(empty)')),
                    mail_values={'email_to': old_email},
                    suggest_password_reset=False,
                )
        except Exception:
            _logger.exception('LINE: email change notice for staff contact id=%s was not sent (the record was saved)', self.id)

    def _get_signup_url_for_action(self, url=None, action=None, view_type=None, menu_id=None,
                                   res_id=None, model=None):
        """聯絡人掛著多個帳號時，在重設／邀請連結加上要改的那個帳號的登入名。

        原生重設連結只認聯絡人，送出後改的是 partner.user_ids[0]；同一個人的後台帳號和
        LINE 入口帳號共用聯絡人時，那可能不是申請重設的帳號。res.users._action_reset_password
        會帶 line_signup_login，這裡把它放進連結，重設頁就會顯示並送回這個登入名，
        res.users.signup 再依它改對帳號。只有一個帳號的聯絡人連結不變。
        """
        res = super()._get_signup_url_for_action(
            url=url, action=action, view_type=view_type, menu_id=menu_id, res_id=res_id, model=model)
        login = self.env.context.get('line_signup_login')
        if not login:
            return res
        for partner in self:
            users = partner.sudo().user_ids
            if res.get(partner.id) and len(users) > 1 and login in users.mapped('login'):
                parts = urlsplit(res[partner.id])
                query = parse_qsl(parts.query, keep_blank_values=True)
                query = [(key, value) for key, value in query if key != 'login'] + [('login', login)]
                res[partner.id] = urlunsplit(parts._replace(query=urlencode(query)))
        return res

    def action_open_line_user(self):
        """Smart button：開啟此聯絡人的 LINE 用戶表單"""
        self.ensure_one()
        line_user = self.line_user_ids[:1]
        if line_user:
            return {
                'type': 'ir.actions.act_window',
                'res_model': 'line.user',
                'view_mode': 'form',
                'res_id': line_user.id,
                'target': 'current',
            }
        # 沒有 LINE 用戶：開 LINE 用戶列表（過濾此聯絡人）
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'line.user',
            'view_mode': 'list,form',
            'domain': [('partner_id', '=', self.id)],
            'target': 'current',
        }

    @api.private
    def push_to_line(self, msg_or_flex):
        """快捷方法：推播 LINE 通知給此聯絡人

        :param msg_or_flex: 字串（純文字）、dict（Flex Message）或 list（messages）
        :return: True/False
        """
        self.ensure_one()
        line_users = self.line_user_ids.filtered(
            lambda lu: lu.is_follower and not lu.is_blocked and lu.notification_enabled
        )
        if not line_users:
            return False

        if isinstance(msg_or_flex, str):
            messages = [{'type': 'text', 'text': msg_or_flex}]
        elif isinstance(msg_or_flex, dict):
            messages = [{
                'type': 'flex',
                'altText': msg_or_flex.get('altText') or self.env['line.bridge']._with_message_lang(
                    self, self).env._('Notification'),
                'contents': msg_or_flex.get('contents', msg_or_flex),
            }]
        else:
            messages = msg_or_flex if isinstance(msg_or_flex, list) else []

        return bool(self.env['line.api.service'].push(line_users, messages))
