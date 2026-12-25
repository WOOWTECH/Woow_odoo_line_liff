# -*- coding: utf-8 -*-
# woow_odoo_line_liff/models/line_bridge.py
# 業務事件 hook 中樞（AbstractModel）
# 業務模組統一透過 bridge 推 LINE，不直接呼叫 push
import logging

from odoo import api, models

_logger = logging.getLogger(__name__)

# Context key: the language of the LINE text being composed is already decided,
# builders called without a recipient must keep it (see _with_message_lang).
MESSAGE_LANG_KEY = 'line_message_lang'


class LineBridge(models.AbstractModel):
    """LINE Bridge - 業務事件 hook 中樞

    所有業務模組要推 LINE 通知，都透過這裡的語意化方法，
    不直接呼叫 line.api.service.push()。
    這樣可以集中管理推播邏輯、模板選擇、錯誤處理。
    """
    _name = 'line.bridge'
    _description = 'LINE Business Event Hook Hub'

    # ------------------------------------------------------------------
    # Language of text that goes out to LINE users
    # ------------------------------------------------------------------
    # Webhooks, crons and public LIFF pages run without a back-end user, so
    # env.lang is empty (or English) there. Every text written to a LINE user
    # must go through these helpers; never rely on the environment's language.

    @api.model
    def _get_message_lang(self, recipient=None):
        """The language to write to this LINE user in. Always an active language.

        1. the language of the recipient's contact (res.partner.lang);
        2. a LINE user without a contact: their LINE preferred language, which
           is what woow_line_base gives to the contacts it creates;
        3. no known recipient (broadcast, public LIFF page) or nothing usable
           above: the site language, see _get_site_message_lang.

        :param recipient: line.user or res.partner record, or None
        """
        active = self.env['res.lang'].sudo()._get_code
        if isinstance(recipient, models.BaseModel) and recipient:
            recipient = recipient.sudo()[:1]
            candidates = []
            if recipient._name == 'line.user':
                candidates = [recipient.partner_id.lang, recipient.preferred_lang]
            elif recipient._name == 'res.partner':
                candidates = [recipient.lang]
            for code in candidates:
                if code and active(code):
                    return code
        return self._get_site_message_lang()

    @api.model
    def _get_site_message_lang(self):
        """The language of texts without a known recipient.

        Company contact, then website default language, but English only counts
        when Traditional Chinese is not active: a site that uses zh_TW often
        still has en_US on its company contact, and its LINE customers must
        not silently start receiving English.
        """
        active = self.env['res.lang'].sudo()._get_code
        company = self.env.company.sudo() or self.env['res.company'].sudo().search([], limit=1, order='id')
        candidates = [company.partner_id.lang]
        if 'website' in self.env:
            website = self.env['website'].sudo().search([('company_id', '=', company.id)], limit=1)
            candidates.append(website.default_lang_id.code)
        candidates = [code for code in candidates if code and active(code)]
        local = [code for code in candidates if not code.startswith('en_')]
        if local:
            return local[0]
        if active('zh_TW'):
            return 'zh_TW'
        return candidates[0] if candidates else 'en_US'

    @api.model
    def _with_message_lang(self, records, recipient=None):
        """``records`` in the language of ``recipient``, ready for ``env._()``.

        A given recipient always wins. Without one, a language already chosen
        by the caller (this method, further up) is kept; otherwise the site
        language is used.
        """
        known = isinstance(recipient, models.BaseModel) and bool(recipient)
        lang = None if known else records.env.context.get(MESSAGE_LANG_KEY)
        lang = lang or self._get_message_lang(recipient)
        return records.with_context(**{'lang': lang, MESSAGE_LANG_KEY: lang})

    # ------------------------------------------------------------------
    # 輔助方法
    # ------------------------------------------------------------------

    def _get_line_users_for_partner(self, partner):
        """取得 partner 綁定的 LINE 用戶

        :param partner: res.partner record
        :return: line.user recordset
        """
        if not partner:
            return self.env['line.user']
        return self.env['line.user'].sudo().search([
            ('partner_id', '=', partner.id),
            ('is_follower', '=', True),
            ('is_blocked', '=', False),
        ])

    # ------------------------------------------------------------------
    # 預約通知由 mail_notification_line.py (通用追蹤) +
    # Automated Actions (客製詳情) 雙卡架構處理，不需要專用 hook。
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # 通用入口
    # ------------------------------------------------------------------

    @api.private
    def notify_partner(self, partner, msg_or_flex):
        """推播通知給指定 partner

        :param partner: res.partner record
        :param msg_or_flex: 字串（純文字）或 dict（Flex Message contents）
        """
        line_users = self._get_line_users_for_partner(partner)
        if not line_users:
            _logger.debug('notify_partner: partner %s has no linked LINE user', partner.id)
            return False

        if isinstance(msg_or_flex, str):
            messages = [{'type': 'text', 'text': msg_or_flex}]
        elif isinstance(msg_or_flex, dict):
            messages = [{
                'type': 'flex',
                'altText': msg_or_flex.get('altText') or self._with_message_lang(
                    self, partner).env._('Notification'),
                'contents': msg_or_flex.get('contents', msg_or_flex),
            }]
        else:
            messages = msg_or_flex if isinstance(msg_or_flex, list) else []

        if not messages:
            return False

        try:
            sent = self.env['line.api.service'].push(line_users, messages)
            return bool(sent)
        except Exception:
            _logger.exception('notify_partner push failed: partner %s', partner.id)
            return False

    @api.private
    def notify_group(self, xml_id, msg_or_flex):
        """推播通知給指定群組（用 XML ID 識別的 partner 群組）

        :param xml_id: 群組的 XML ID（例如 base.group_user）
        :param msg_or_flex: 字串或 Flex dict
        """
        try:
            group = self.env.ref(xml_id, raise_if_not_found=False)
            if not group:
                _logger.warning('notify_group: group %s not found', xml_id)
                return False

            partners = group.users.mapped('partner_id') if hasattr(group, 'users') else self.env['res.partner']
            result = True
            for partner in partners:
                if not self.notify_partner(partner, msg_or_flex):
                    result = False
            return result
        except Exception:
            _logger.exception('notify_group push failed: xml_id=%s', xml_id)
            return False
