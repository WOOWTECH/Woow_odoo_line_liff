# -*- coding: utf-8 -*-
# woow_odoo_line_liff/models/line_push_log.py
# LINE 推播記錄
# 記錄每次推播的內容、狀態碼與回應，用於追蹤與除錯
import logging

from odoo import fields, models

_logger = logging.getLogger(__name__)


class LinePushLog(models.Model):
    """LINE 推播記錄

    記錄每次透過 LINE Messaging API 推播的結果，
    包含訊息內容、HTTP 狀態碼、回應內容等。
    """
    _name = 'line.push.log'
    _description = 'LINE Push Log'
    _order = 'create_date desc'

    # ------------------------------------------------------------------
    # 關聯欄位
    # ------------------------------------------------------------------
    config_id = fields.Many2one(
        'line.liff.config', string='LINE Configuration',
        ondelete='set null', index=True)
    line_user_id = fields.Many2one(
        'line.user',
        string='LINE User',
        ondelete='set null',
        index=True,
        help='Target LINE user of the push (may be empty for multicast/broadcast)',
    )

    # ------------------------------------------------------------------
    # 推播內容
    # ------------------------------------------------------------------
    messages = fields.Text(
        string='Message Summary',
        help='New push logs only keep the number and types of messages, not the full content.',
    )

    operation_source = fields.Selection([
        ('push', 'High-level Push'),
        ('push_message', 'Low-level Push Message'),
    ], string='Source', index=True,
       help='Sending entry point recorded by line.api.service; may be empty on older logs.')

    result_state = fields.Selection([
        ('accepted', 'Accepted by LINE'),
        ('failed', 'Rejected by LINE'),
        ('unknown', 'Result Unknown'),
        ('not_attempted', 'Not Sent'),
    ], string='Result', index=True,
       help='An HTTP timeout or network error means the result is unknown; it does not mean LINE did not deliver the message.')

    # ------------------------------------------------------------------
    # 回應結果
    # ------------------------------------------------------------------
    status_code = fields.Integer(
        string='HTTP Status Code',
        help='HTTP status code returned by the LINE API',
    )
    response_body = fields.Text(
        string='Response Body',
        help='Response body returned by the LINE API',
    )
    success = fields.Boolean(
        string='Success',
        default=False,
        index=True,
        help='Whether this push succeeded (HTTP 200)',
    )

    # ------------------------------------------------------------------
    # 時間（自動由 ORM 管理）
    # ------------------------------------------------------------------
    create_date = fields.Datetime(
        string='Created At',
        readonly=True,
    )
