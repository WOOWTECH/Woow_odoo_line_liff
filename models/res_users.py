# -*- coding: utf-8 -*-
# woow_odoo_line_liff/models/res_users.py
# 同一個人的後台帳號與 LINE 入口帳號共用一個聯絡人時：重設密碼改對帳號、Email 變更通知不重寄
from odoo import api, models


class ResUsers(models.Model):
    _inherit = 'res.users'

    def write(self, vals):
        if 'email' in vals:
            # mail 模組改 res.users 的 Email 時已寄通知到舊信箱，聯絡人那一層不要再寄一次
            return super(ResUsers, self.with_context(line_skip_staff_email_notice=True)).write(vals)
        return super().write(vals)

    @api.model
    def reset_password(self, login):
        """「忘記密碼」輸入的是 Email，而同一個人的後台帳號與入口帳號共用聯絡人（也就共用
        Email）時，原生會因「找到兩個帳號」而失敗；這時改寄給後台帳號。
        不同聯絡人共用同一個 Email 仍照原生擋下。"""
        if not self.search(self._get_login_domain(login)):
            users = self.search(self._get_email_domain(login))
            if len(users) > 1 and len(users.partner_id) == 1:
                internal = users.filtered(lambda u: not u.share)
                if len(internal) == 1:
                    return internal.action_reset_password()
        return super().reset_password(login)

    def _action_reset_password(self, signup_type="reset"):
        """聯絡人掛著多個帳號時，逐一帶上要改的登入名寄信（見 res.partner._get_signup_url_for_action）。"""
        shared = self.filtered(lambda u: len(u.partner_id.sudo().user_ids) > 1)
        if not shared:
            return super()._action_reset_password(signup_type=signup_type)
        result = None
        if self - shared:
            result = super(ResUsers, self - shared)._action_reset_password(signup_type=signup_type)
        for user in shared:
            result = super(ResUsers, user.with_context(line_signup_login=user.login))._action_reset_password(
                signup_type=signup_type)
        return result

    @api.model
    def signup(self, values, token=None):
        """重設連結對到掛著多個帳號的聯絡人時，改表單送回的那個帳號（重設頁會顯示連結上的
        登入名）；原生一律改 partner.user_ids[0]。登入名不屬於這個聯絡人，或聯絡人只有一個
        帳號時，照原生處理。

        以下照 auth_signup.signup()「帳號已存在」那段處理，只換掉選帳號的方式。
        """
        if token and values.get('login'):
            partner = self.env['res.partner']._signup_retrieve_partner(
                token, check_validity=True, raise_exception=True)
            users = partner.sudo().user_ids
            target = users.filtered(lambda u: u.login == values['login'])[:1]
            if len(users) > 1 and target:
                partner.write({'signup_type': False})
                values = dict(values)
                if partner.country_id or partner.zip or partner.city:
                    values.pop('city', None)
                    values.pop('country_id', None)
                if partner.lang:
                    values.pop('lang', None)
                values.pop('login', None)
                values.pop('name', None)
                target.write(values)
                if not target.login_date and target._is_internal():
                    target._notify_inviter()
                return (target.login, values.get('password'))
        return super().signup(values, token)
