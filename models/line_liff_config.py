# -*- coding: utf-8 -*-
# woow_odoo_line_liff/models/line_liff_config.py
# LINE LIFF 設定檔 — 多實體架構（類似 POS config）
import logging
import math

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

_logger = logging.getLogger(__name__)



def parse_shop_coordinates(latitude, longitude):
    """店家座標：合法的有限數值且在經緯度範圍內才回傳 (lat, lng)，否則 None。

    座標會被放進公開頁的 inline script、Flex 訊息的 URI 與導航連結；
    所有讀取端都要經過這裡，不直接拼接設定值。
    """
    try:
        lat, lng = float(latitude), float(longitude)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(lat) and math.isfinite(lng)
            and -90 <= lat <= 90 and -180 <= lng <= 180):
        return None
    return lat, lng

class LineLiffConfig(models.Model):
    """LINE LIFF 設定檔

    每筆記錄代表一個 LINE 官方帳號的完整設定，
    包含 Messaging API 憑證、LIFF IDs、店家資訊、行為設定。
    類似 POS 的 pos.config 多門市架構。
    """
    _name = 'line.liff.config'
    _description = 'LINE LIFF Configuration'
    _order = 'sequence, id'

    # ── 基本 ──
    name = fields.Char('Name', required=True, help='e.g. "Mark Studio LINE"')
    sequence = fields.Integer('Sequence', default=10)
    active = fields.Boolean('Active', default=True)
    company_id = fields.Many2one(
        'res.company', string='Company',
        default=lambda self: self.env.company, required=True)

    # ── LINE Messaging API 憑證 ──
    messaging_channel_id = fields.Char('Messaging Channel ID')
    messaging_channel_secret = fields.Char('Messaging Channel Secret', groups='base.group_system')
    messaging_access_token = fields.Char('Messaging Access Token', groups='base.group_system')

    # ── LINE Login 憑證（LIFF token 驗證） ──
    login_channel_id = fields.Char('Login Channel ID')
    login_channel_secret = fields.Char('Login Channel Secret', groups='base.group_system')

    # ── LIFF IDs ──
    liff_id_member = fields.Char('LIFF ID - Member Center',
        help='LIFF app ID used for the portal login redirect')
    liff_id_news = fields.Char('LIFF ID - Latest News')

    # ── 店家資訊 ──
    shop_name = fields.Char('Store Name')
    shop_address = fields.Char('Store Address')
    shop_phone = fields.Char('Store Phone')
    shop_latitude = fields.Char('Latitude')
    shop_longitude = fields.Char('Longitude')
    shop_opening_hours = fields.Char('Opening Hours')

    @api.constrains('shop_latitude', 'shop_longitude')
    def _check_shop_coordinates(self):
        for config in self:
            if (config.shop_latitude or config.shop_longitude) and not parse_shop_coordinates(
                    config.shop_latitude, config.shop_longitude):
                raise ValidationError(self.env._(
                    'The store latitude / longitude must be numbers (latitude -90 to 90, '
                    'longitude -180 to 180), and both must be filled in.'))

    @api.model
    def _default_contact_text(self):
        """Reply to the rich menu's "contact us" button, in the site language.

        Customers read this text, so a new configuration does not take the
        language of the administrator who creates it.
        """
        return self.env['line.bridge']._with_message_lang(self).env._(
            'Feel free to send us a message, our staff will be happy to help you!')

    # ── 行為設定 ──
    auto_line_notify = fields.Boolean('Automatic LINE Push', default=False,
        help='Automatically push a LINE notification when a tracked field changes')
    admin_line_user_id = fields.Char('Administrator LINE User ID',
        help='Used for the Rich Menu preview')
    rebook_path = fields.Char('Rebooking Path', default='/liff/redirect/book')
    richmenu_contact_text = fields.Text('Contact Reply Text',
        default=lambda self: self._default_contact_text())

    # ── 好友統計（LINE Insight API 同步） ──
    follower_count = fields.Integer('Friend Count', readonly=True)
    target_reach = fields.Integer('Reachable Users', readonly=True)
    blocked_count = fields.Integer('Block Count', readonly=True)
    follower_updated_at = fields.Datetime('Statistics Updated At', readonly=True)

    # ── 計算欄位（URL） ──
    webhook_url = fields.Char('Webhook URL', compute='_compute_urls')
    liff_endpoint_news = fields.Char('Latest News Endpoint', compute='_compute_urls')

    def _compute_urls(self):
        base_url = self.env['ir.config_parameter'].sudo().get_param(
            'web.base.url', '')
        for rec in self:
            rec.webhook_url = f'{base_url}/line/webhook/{rec.id}' if base_url and rec.id else ''
            rec.liff_endpoint_news = f'{base_url}/liff/news' if base_url else ''

    # ── 自動同步到 ir.config_parameter ──

    # line.liff.config 欄位 → ir.config_parameter key 對照表
    _SYNC_FIELDS = {
        'messaging_channel_id': 'woow_line_base.messaging_channel_id',
        'messaging_channel_secret': 'woow_line_base.messaging_channel_secret',
        'messaging_access_token': 'woow_line_base.messaging_access_token',
        'login_channel_id': 'woow_line_base.login_channel_id',
        'login_channel_secret': 'woow_line_base.login_channel_secret',
        'liff_id_member': 'woow_odoo_line_liff.liff_id_member',
        'liff_id_news': 'woow_odoo_line_liff.liff_id_news',
        'shop_name': 'woow_odoo_line_liff.shop_name',
        'shop_address': 'woow_odoo_line_liff.shop_address',
        'shop_phone': 'woow_odoo_line_liff.shop_phone',
        'shop_latitude': 'woow_odoo_line_liff.shop_latitude',
        'shop_longitude': 'woow_odoo_line_liff.shop_longitude',
        'shop_opening_hours': 'woow_odoo_line_liff.shop_opening_hours',
        'rebook_path': 'woow_odoo_line_liff.rebook_path',
        'richmenu_contact_text': 'woow_odoo_line_liff.richmenu_contact_text',
        # H-18: 這兩個 key 讀取端（mail_notification_line.py / line_richmenu.py）
        # 用的是 woow_line_base 前綴，不是 woow_odoo_line_liff — 對齊既有消費端，不要改成
        # 看起來「比較一致」但實際讀不到的 woow_odoo_line_liff.* key。
        'admin_line_user_id': 'woow_line_base.admin_line_user_id',
        'auto_line_notify': 'woow_line_base.auto_line_notify',
    }

    # B-4: falsy 值一律 skip 的規則，對 Boolean 欄位不適用 —
    # 這裡列出的欄位在同步時永遠寫入（包含 False），見 _sync_to_system_params。
    _SYNC_BOOLEAN_FIELDS = {'auto_line_notify'}

    @api.constrains('active')
    def _check_single_active_config(self):
        """B-5：送訊層目前完全走全域參數（非 per-config），同時存在兩筆啟用中的
        設定檔會讓其中一個 LINE 官方帳號的憑證被另一個靜默覆寫。多門市/多帳號架構
        是設計層工作，這裡先加護欄擋住最危險的情況。"""
        for rec in self:
            if not rec.active:
                continue
            if self.search_count([('active', '=', True), ('id', '!=', rec.id)]):
                raise UserError(self.env._(
                    'This version supports a single LINE Official Account only: another active '
                    'LINE configuration already exists. Please deactivate/delete the old '
                    'configuration first, then activate this one.'))

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        for vals, rec in zip(vals_list, records):
            fields_to_sync = [f for f in self._SYNC_FIELDS if f in vals]
            if fields_to_sync:
                rec._sync_to_system_params(fields_to_sync)
        return records

    def write(self, vals):
        res = super().write(vals)
        fields_to_sync = [f for f in self._SYNC_FIELDS if f in vals]
        if fields_to_sync:
            for rec in self:
                rec._sync_to_system_params(fields_to_sync)
        return res

    def _sync_to_system_params(self, fields_to_sync=None):
        """將 config 欄位同步到 ir.config_parameter（line.api.service 讀取來源）

        B-4：只同步這次 create/write 實際帶到的欄位（`fields_to_sync`），而且
        falsy 值一律 skip 不寫入 —— 分頁式漸進存檔（res.config.settings 的
        related 欄位）一次只會帶到使用者正在看的那個分頁，若對全部 16 個 key
        做無條件回寫，沒被觸碰的其他分頁欄位會被空字串覆蓋掉既有憑證/設定。
        要清空某個值，請用明確的清除動作，不要依賴存檔的副作用。

        H-18：`_SYNC_BOOLEAN_FIELDS` 裡的欄位（目前只有 auto_line_notify）不吃
        上面「falsy 就 skip」這條規則 —— Boolean 只有兩態，没有「空字串 vs 未填」
        的模糊地帶，如果連 False 也 skip，這個開關就永遠關不掉（等於把「欄位沒
        同步」的死開關換成「關不掉」的死開關，換湯不換藥）。所以只要這次
        create/write 有帶到這個欄位，就無條件把目前值（True 或 False）寫進去。
        """
        self.ensure_one()
        ICP = self.env['ir.config_parameter'].sudo()
        field_names = fields_to_sync if fields_to_sync is not None else list(self._SYNC_FIELDS)
        synced = 0
        for field_name in field_names:
            if field_name not in self._SYNC_FIELDS:
                continue
            param_key = self._SYNC_FIELDS[field_name]
            value = getattr(self, field_name, False)
            if field_name in self._SYNC_BOOLEAN_FIELDS:
                ICP.set_param(param_key, str(bool(value)))
                synced += 1
                continue
            if not value:
                continue
            ICP.set_param(param_key, value)
            synced += 1
        if synced:
            _logger.info('LINE config %s: synced %d parameters to ir.config_parameter',
                         self.name, synced)

    # ── Helper 方法 ──

    def _get_api_credentials(self):
        """回傳 (channel_id, channel_secret, access_token) 供 line.api.service 使用"""
        self.ensure_one()
        return (
            self.messaging_channel_id or '',
            self.messaging_channel_secret or '',
            self.messaging_access_token or '',
        )

    @api.model
    def _get_default_config(self):
        """取得第一筆 active config（向下相容單實體模式）"""
        return self.sudo().search([('active', '=', True)], limit=1)

    @api.model
    def _get_config_by_liff_id(self, liff_id):
        """從 LIFF ID 反查 config 記錄"""
        if not liff_id:
            return self.browse()
        return self.sudo().search([
            '|',
            ('liff_id_member', '=', liff_id),
            ('liff_id_news', '=', liff_id),
        ], limit=1)
